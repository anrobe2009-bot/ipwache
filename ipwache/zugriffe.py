"""Dauerhafte Aufzeichnung der von außen blockierten Zugriffsversuche."""

import json
import logging
import subprocess
import time
from datetime import date, datetime

from .listen import schreiben
from .protokoll import KENNUNG, eintrag

log = logging.getLogger(__name__)

MEISTE_ZUGRIFFE = 20_000
EINGEHEND = "Eingehend"


def journal_lesen(seit=None):
    """Blockierte Zugriffe von außen aus allen noch vorhandenen Systemstarts."""
    befehl = ["/usr/bin/journalctl", "--dmesg", "--boot=all", "--no-pager", "--output=json",
              "--output-fields=MESSAGE", f"--grep=^{KENNUNG}E "]
    if seit:
        befehl.append(f"--since=@{seit // 1_000_000}")
    ergebnis = subprocess.run(befehl, capture_output=True, text=True, timeout=120)
    # journalctl meldet "keine Treffer" mit Code 1 ohne Fehlertext.
    if ergebnis.returncode and ergebnis.stderr.strip():
        raise OSError(ergebnis.stderr.strip())
    funde = (eintrag(zeile) for zeile in ergebnis.stdout.splitlines())
    return [(f[0], f[2]) for f in funde if f and f[1] == EINGEHEND]


def tag_von(zeit):
    return date.fromtimestamp(zeit / 1_000_000)


class Zugriffe:
    def __init__(self, pfad):
        self.pfad = pfad
        self.seit = None
        self.eingelesen_bis = None
        self.adressen = {}  # Adresse -> Zeit des letzten Versuchs
        self.versuche = set()  # (Zeit, Adresse)
        self.geaendert = False
        self.ladefehler = False
        try:
            daten = json.loads(pfad.read_text("utf-8"))
            self.seit, self.eingelesen_bis = daten["seit"], daten["eingelesen_bis"]
            self.adressen = {str(a): int(z) for a, z in daten["adressen"].items()}
            self.versuche = {(int(z), str(a)) for z, a in daten["zugriffe"]}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as fehler:
            log.error("Zugriffsaufzeichnung unlesbar: %s", fehler)
            self.ladefehler = True
            try:
                pfad.replace(pfad.with_name(pfad.name + ".defekt"))
            except OSError:
                log.exception("Defekte Datei nicht umbenannt")

    def buchen(self, zeit, adresse):
        if (zeit, adresse) in self.versuche:
            return False
        self.versuche.add((zeit, adresse))
        self.adressen[adresse] = max(zeit, self.adressen.get(adresse, 0))
        self.seit = zeit if self.seit is None else min(zeit, self.seit)
        if len(self.versuche) > MEISTE_ZUGRIFFE * 11 // 10:
            self.versuche = set(sorted(self.versuche)[-MEISTE_ZUGRIFFE:])
        self.geaendert = True
        return True

    def uebernehmen(self, funde, bis):
        for zeit, adresse in sorted(funde):
            self.buchen(zeit, adresse)
        self.eingelesen_bis = bis
        self.geaendert = True
        self.speichern()

    def speichern(self):
        if not self.geaendert:
            return
        self.pfad.parent.mkdir(parents=True, exist_ok=True)
        schreiben(self.pfad, json.dumps({
            "seit": self.seit, "eingelesen_bis": self.eingelesen_bis,
            "adressen": self.adressen, "zugriffe": sorted(self.versuche)}))
        self.geaendert = False

    def zahlen(self, heute=None):
        """(heute blockierte Adressen, insgesamt), jede Adresse einmal."""
        heute = heute or date.today()
        return sum(tag_von(z) == heute for z in self.adressen.values()), len(self.adressen)

    def seit_text(self):
        if self.seit is None:
            return "Noch kein Zugriff gezählt."
        return f"Gezählt ab {tag_von(self.seit):%d.%m.%Y}."


def einteilen(versuche, stunden=None, jetzt=None):
    """Zeitabschnitte [(Beginn, Anzahl)] für das Diagramm. stunden=None: alles."""
    jetzt = time.time() if jetzt is None else jetzt
    zeiten = [z / 1_000_000 for z, _ in versuche]
    if stunden is None:
        erste = datetime.fromtimestamp(min(zeiten, default=jetzt))
        tage = (datetime.fromtimestamp(jetzt).date() - erste.date()).days + 1
        stunden = 24 * max(1, tage)
    breite = 1 if stunden <= 24 else 6 if stunden <= 7 * 24 else 24 * -(-stunden // (24 * 30))
    # Abschnitte beginnen zur vollen Ortszeit.
    ende = datetime.fromtimestamp(jetzt).replace(minute=0, second=0, microsecond=0)
    if breite >= 24:
        ende = ende.replace(hour=0)
    elif breite > 1:
        ende = ende.replace(hour=ende.hour // breite * breite)
    anzahl = -(-stunden // breite)
    erster = ende.timestamp() - (anzahl - 1) * breite * 3600
    faecher = [0] * anzahl
    for zeit in zeiten:
        nummer = int((zeit - erster) // (breite * 3600))
        if 0 <= nummer < anzahl:
            faecher[nummer] += 1
        elif nummer == anzahl and zeit <= jetzt:
            faecher[-1] += 1  # Umstellung der Uhr
    return [(erster + i * breite * 3600, n) for i, n in enumerate(faecher)]
