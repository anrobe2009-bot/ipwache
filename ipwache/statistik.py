"""Lokale Tageszahlen für die vom Lesekanal gemeldeten Sperren."""
from datetime import date
import json

from .listen import schreiben


class Tagesstatistik:
    def __init__(self, pfad, heute=date.today):
        self.pfad = pfad
        self.heute = heute
        self.tag = None
        try:
            self.tageswechsel()
        except OSError:
            self.ladefehler = True
        else:
            self.ladefehler = False

    def tageswechsel(self):
        tag = self.heute().isoformat()
        if self.tag == tag:
            return False
        self.tag = tag
        self.aussen, self.ausgehend = set(), set()
        self.gesamt = 0
        self.gesehen = {}
        try:
            daten = json.loads(self.pfad.read_text("utf-8"))
            if daten["tag"] == tag:
                aussen, ausgehend = set(daten["aussen"]), set(daten["ausgehend"])
                gesehen = dict.fromkeys(tuple(x) for x in daten["gesehen"])
                gesamt = int(daten["gesamt"])
                if all(isinstance(x, str) for x in aussen | ausgehend):
                    self.aussen, self.ausgehend = aussen, ausgehend
                    self.gesehen, self.gesamt = gesehen, gesamt
                    return True
        except FileNotFoundError:
            return True
        except (ValueError, KeyError, TypeError):
            pass
        self.speichern()
        return True

    def speichern(self):
        self.pfad.parent.mkdir(parents=True, exist_ok=True)
        schreiben(self.pfad, json.dumps(dict(
            tag=self.tag, aussen=sorted(self.aussen), ausgehend=sorted(self.ausgehend),
            gesamt=self.gesamt, gesehen=list(self.gesehen))))

    def buchen(self, zeit, richtung, adresse):
        self.tageswechsel()
        schluessel = zeit, richtung, adresse
        if (date.fromtimestamp(zeit // 1_000_000).isoformat() != self.tag
                or schluessel in self.gesehen):
            return
        # Der Lesekanal liefert beim Start maximal 500 Journalzeilen erneut.
        self.gesehen[schluessel] = None
        if len(self.gesehen) > 500:
            del self.gesehen[next(iter(self.gesehen))]
        # Weitergeleitete Pakete werden mit der gesperrten Zieladresse gemeldet.
        ziel = self.aussen if richtung == "Eingehend" else self.ausgehend
        ziel.add(adresse)
        self.gesamt += 1
        self.speichern()

    def zahlen(self):
        return len(self.aussen), len(self.ausgehend), self.gesamt
