"""Verfügbare Sperrlisten, Einlesen, Laden und Zwischenspeichern."""

import ipaddress
import json
import logging
import os
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import VERSION

log = logging.getLogger(__name__)

TAG = 24 * 60 * 60
NACH_FEHLER = 60 * 60
GROESSTE_DATEI = 5 * 1024 * 1024
# Größere Netze wären fast sicher ein Fehler und würden weite Teile des Internets sperren.
KLEINSTES_PRAEFIX = {4: 8, 6: 12}


class ListenFehler(Exception):
    pass


@dataclass(frozen=True)
class Liste:
    kennung: str
    name: str
    url: str
    form: str
    mindestens: int
    standard: bool


LISTEN = (
    Liste("drop_v4", "Spamhaus DROP IPv&4", "https://www.spamhaus.org/drop/drop_v4.json",
          "drop", 100, True),
    Liste("drop_v6", "Spamhaus DROP IPv&6", "https://www.spamhaus.org/drop/drop_v6.json",
          "drop", 10, True),
    Liste("firehol_level1", "FireHOL Level &1",
          "https://raw.githubusercontent.com/firehol/blocklist-ipsets/master/firehol_level1.netset",
          "netset", 100, False),
)


def einlesen(liste, text):
    """Liefert (netze, hinweis). Jede Unstimmigkeit verwirft die ganze Datei."""
    netze, angaben, anzahl = [], None, 0
    for nummer, zeile in enumerate(text.splitlines(), 1):
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#"):
            continue
        try:
            if liste.form == "drop":
                eintrag = json.loads(zeile)
                if eintrag.get("type") == "metadata":
                    angaben = eintrag
                    continue
                zeile = eintrag["cidr"]
            netz = ipaddress.ip_network(zeile, strict=False)
        except (ValueError, KeyError, TypeError, AttributeError) as fehler:
            raise ListenFehler(f"Zeile {nummer} ist unlesbar") from fehler
        anzahl += 1
        if netz.prefixlen >= KLEINSTES_PRAEFIX[netz.version]:
            netze.append(str(netz))
    hinweis = ""
    if liste.form == "drop":
        if angaben is None:
            raise ListenFehler("Schlusszeile fehlt, Datei unvollständig")
        if angaben.get("records") != anzahl:
            raise ListenFehler("Anzahl der Einträge passt nicht zur Schlusszeile")
        hinweis = f"{angaben.get('copyright', '')} {angaben.get('terms', '')}".strip()
    if len(netze) < liste.mindestens:
        raise ListenFehler(f"Nur {len(netze)} Einträge, erwartet mindestens {liste.mindestens}")
    return netze, hinweis


def holen(url):
    anfrage = urllib.request.Request(url, headers={"User-Agent": f"ipwache/{VERSION}"})
    with urllib.request.urlopen(anfrage, timeout=30) as antwort:
        if not antwort.geturl().startswith("https://"):
            raise ListenFehler("Unverschlüsselte Weiterleitung abgelehnt")
        daten = antwort.read(GROESSTE_DATEI + 1)
    if len(daten) > GROESSTE_DATEI:
        raise ListenFehler("Datei ist zu groß")
    return daten.decode("utf-8")


def schreiben(pfad, text):
    neu = pfad.with_name(pfad.name + ".neu")
    neu.write_text(text, encoding="utf-8")
    os.replace(neu, pfad)


class Speicher:
    def __init__(self, ordner, holen=holen, uhr=time.time):
        self.ordner = Path(ordner)
        self.holen = holen
        self.uhr = uhr

    def stand(self, liste):
        try:
            return json.loads((self.ordner / f"{liste.kennung}.stand.json").read_text("utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as fehler:
            log.error("Stand von %s unlesbar: %s", liste.kennung, fehler)
            return {}

    def netze(self, liste):
        try:
            text = (self.ordner / f"{liste.kennung}.txt").read_text("utf-8")
            return einlesen(liste, text)[0]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, ListenFehler) as fehler:
            log.error("Gespeicherte Liste %s unbrauchbar: %s", liste.kennung, fehler)
            return []

    @staticmethod
    def aktuell(name, netze, erfolg):
        zeit = time.strftime("%H:%M", time.localtime(erfolg))
        return f"{name}: Liste ist aktuell, {len(netze)} Einträge, Stand {zeit} Uhr."

    def aktualisieren(self, liste):
        """Lädt höchstens einmal täglich. Liefert einen Satz für die Anzeige."""
        name = liste.name.replace("&", "")
        self.ordner.mkdir(parents=True, exist_ok=True)
        jetzt, stand, alt = self.uhr(), self.stand(liste), self.netze(liste)
        for schluessel, sperre in (("erfolg", TAG), ("versuch", NACH_FEHLER)):
            if schluessel not in stand:
                continue
            seit = jetzt - stand[schluessel]
            if not 0 <= seit < sperre:
                continue
            if schluessel == "erfolg":
                if alt:
                    return self.aktuell(name, alt, stand["erfolg"])
                continue
            if stand.get("erfolg") == stand["versuch"]:
                continue  # Datei fehlt trotz früherem Erfolg.
            wann = time.strftime("%d.%m. %H:%M", time.localtime(stand["versuch"] + sperre))
            grund = stand.get("fehler", "Letzter Versuch nicht abgeschlossen")
            lage = "Bisherige Liste bleibt" if alt else "Liste nicht geladen"
            return f"{name}: {lage}. {grund}. Neuer Versuch ab {wann}."
        stand.pop("fehler", None)
        stand["versuch"] = jetzt
        stand_datei = self.ordner / f"{liste.kennung}.stand.json"
        schreiben(stand_datei, json.dumps(stand))
        try:
            text = self.holen(liste.url)
            netze, hinweis = einlesen(liste, text)
            if len(netze) < len(alt) // 2:
                raise ListenFehler("Weniger als halb so viele Einträge wie bisher")
            schreiben(self.ordner / f"{liste.kennung}.txt", text)
        except (OSError, ValueError, ListenFehler) as fehler:
            log.error("Laden von %s fehlgeschlagen: %s", liste.kennung, fehler)
            stand["fehler"] = str(fehler) or type(fehler).__name__
            schreiben(stand_datei, json.dumps(stand))
            lage = "die bisherige Liste bleibt" if alt else "Liste nicht geladen"
            return f"{name}: Laden fehlgeschlagen, {lage}. {stand['fehler']}"
        stand.update(erfolg=jetzt, hinweis=hinweis)
        schreiben(stand_datei, json.dumps(stand))
        return self.aktuell(name, netze, jetzt)
