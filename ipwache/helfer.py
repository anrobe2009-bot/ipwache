"""Root-Helfer mit fest begrenzten Befehlen. Ausgabe: eine Zeile JSON."""

import fcntl
import ipaddress
import json
import logging
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import regeln, schutz

log = logging.getLogger(__name__)

ZUSTAND_ORDNER = "/var/lib/ipwache"
NFT = "/usr/sbin/nft"
PROBE = 60
GROESSTE_EINGABE = 8 * 1024 * 1024
MEISTE_NETZE = 200_000
MEISTE_FREIGABEN = 500
BREITESTE_FREIGABE = {4: 32, 6: 128}


class HelferFehler(Exception):
    pass


def nft_aufruf(argumente, eingabe=None):
    return subprocess.run([NFT, *argumente], input=eingabe, text=True,
                          capture_output=True, timeout=60)


def betriebszeit():
    # Unabhängig von Änderungen der Uhrzeit, zählt auch im Ruhezustand weiter.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def freigabe_pruefen(text, entfernen=False):
    try:
        if not isinstance(text, str) or "%" in text:
            raise ValueError
        netz = ipaddress.ip_network(text, strict=True)
    except ValueError as fehler:
        raise HelferFehler("Das ist keine gültige Adresse.") from fehler
    if not entfernen and netz.prefixlen < BREITESTE_FREIGABE[netz.version]:
        raise HelferFehler("Bitte nur eine einzelne IP-Adresse freigeben.")
    return str(netz)


class Helfer:
    def __init__(self, ordner=ZUSTAND_ORDNER, nft=nft_aufruf, uhr=betriebszeit,
                 system=schutz.system_adressen):
        self.ordner = Path(ordner)
        self.nft, self.uhr, self.system = nft, uhr, system

    @contextmanager
    def gesperrt(self):
        self.ordner.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(self.ordner / "sperre", "w") as datei:
            fcntl.flock(datei, fcntl.LOCK_EX)
            yield

    def laden(self):
        zustand = {"netze": [], "frei": [], "system": [], "bestaetigt": False, "probe_bis": 0}
        try:
            zustand.update(json.loads((self.ordner / "zustand.json").read_text("utf-8")))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as fehler:
            log.error("Zustand unlesbar, gilt als aus: %s", fehler)
        return zustand

    def speichern(self, zustand):
        neu = self.ordner / "zustand.neu"
        neu.write_text(json.dumps(zustand), encoding="utf-8")
        neu.replace(self.ordner / "zustand.json")

    def _nft_setzen(self, skript):
        ergebnis = self.nft(["-f", "-"], skript)
        if ergebnis.returncode:
            log.error("nft: %s", ergebnis.stderr.strip())
            raise HelferFehler("nftables hat die Regeln abgelehnt.")

    def _anwenden(self, zustand, dauer=None):
        # Frühere Werte bleiben geschützt: beim Start ist das Netz noch nicht da.
        zustand["system"] = sorted(set(self.system()) | set(zustand["system"]))[-50:]
        sperr4, sperr6 = schutz.bereinigen(zustand["netze"], zustand["system"])
        if not sperr4 and not sperr6:
            raise HelferFehler("Keine Sperreinträge vorhanden.")
        self._nft_setzen(regeln.erzeugen(sperr4, sperr6, zustand["frei"], dauer))

    def _tabelle(self):
        """Zahl der gesperrten Pakete, oder None wenn die Tabelle fehlt."""
        ergebnis = self.nft(["-j", "list", "table", "inet", "ipwache"])
        if ergebnis.returncode:
            return None
        for teil in json.loads(ergebnis.stdout).get("nftables", []):
            if "counter" in teil:
                return teil["counter"].get("packets", 0)
        return 0

    def _lage(self, zustand):
        zaehler = self._tabelle()
        rest = max(0, zustand["probe_bis"] - self.uhr())
        if zaehler is None:
            return "aus", 0, 0
        if zustand["bestaetigt"]:
            return "ein", 0, zaehler
        if 0 < rest <= PROBE:
            return "probe", int(rest), zaehler
        return "aus", 0, 0

    def status(self):
        zustand = self.laden()
        lage, rest, zaehler = self._lage(zustand)
        return {"ok": True, "zustand": lage, "rest": rest, "gesperrt": zaehler,
                "netze": len(zustand["netze"]), "frei": zustand["frei"]}

    def _netze_uebernehmen(self, zustand, eingabe):
        try:
            daten = json.loads(eingabe)
            if not isinstance(daten, dict) or set(daten) != {"netze"}:
                raise ValueError
            netze = daten["netze"]
            if not isinstance(netze, list) or len(netze) > MEISTE_NETZE:
                raise ValueError("falsche Form oder zu viele Einträge")
            if not all(isinstance(n, str) and "%" not in n for n in netze):
                raise ValueError("Eintrag ist kein Text")
            netze = [str(ipaddress.ip_network(n, strict=False)) for n in netze]
        except (ValueError, KeyError, TypeError) as fehler:
            log.error("Eingabe abgelehnt: %s", fehler)
            raise HelferFehler("Die übergebene Liste ist fehlerhaft.") from fehler
        if not any(schutz.bereinigen(netze)):
            raise HelferFehler("Keine Sperreinträge vorhanden.")
        zustand["netze"] = netze

    def ein(self, eingabe):
        zustand = self.laden()
        lage = self._lage(zustand)[0]
        self._netze_uebernehmen(zustand, eingabe)
        if lage == "ein":
            self._anwenden(zustand)
        else:
            zustand.update(bestaetigt=False, probe_bis=self.uhr() + PROBE)
            self._anwenden(zustand, PROBE)
        self.speichern(zustand)

    def anwenden(self, eingabe):
        zustand = self.laden()
        lage, rest, _ = self._lage(zustand)
        self._netze_uebernehmen(zustand, eingabe)
        self._neu_setzen(zustand, lage, rest)
        self.speichern(zustand)

    def _neu_setzen(self, zustand, lage, rest):
        if lage == "ein":
            self._anwenden(zustand)
        elif lage == "probe":
            self._anwenden(zustand, max(1, rest))

    def bestaetigen(self):
        zustand = self.laden()
        if self._lage(zustand)[0] != "probe":
            raise HelferFehler("Die Probezeit ist vorbei. Bitte erneut einschalten.")
        zustand.update(bestaetigt=True, probe_bis=0)
        self._anwenden(zustand)
        self.speichern(zustand)

    def aus(self):
        zustand = self.laden()
        zustand.update(bestaetigt=False, probe_bis=0)
        # Zuerst merken: selbst wenn nft scheitert, bleibt es nach dem Neustart aus.
        self.speichern(zustand)
        self._nft_setzen(regeln.ENTFERNEN)

    def freigeben(self, adresse, entfernen=False):
        netz = freigabe_pruefen(adresse, entfernen)
        zustand = self.laden()
        lage, rest, _ = self._lage(zustand)
        frei = set(zustand["frei"])
        frei.discard(netz)
        if not entfernen:
            frei.add(netz)
        if len(frei) > MEISTE_FREIGABEN:
            raise HelferFehler("Zu viele Freigaben.")
        zustand["frei"] = sorted(frei)
        self._neu_setzen(zustand, lage, rest)
        self.speichern(zustand)

    def boot(self):
        zustand = self.laden()
        if zustand["bestaetigt"]:
            self._anwenden(zustand)
            self.speichern(zustand)

    def ausfuehren(self, argumente, lese_eingabe):
        befehl, rest = (argumente[0], argumente[1:]) if argumente else ("", [])
        mit_eingabe = {"ein": self.ein, "anwenden": self.anwenden}
        ohne = {"status": None, "bestaetigen": self.bestaetigen, "aus": self.aus,
                "boot": self.boot}
        with self.gesperrt():
            if befehl in mit_eingabe and not rest:
                mit_eingabe[befehl](lese_eingabe())
            elif befehl in ohne and not rest:
                if ohne[befehl]:
                    ohne[befehl]()
            elif befehl in ("freigeben", "entziehen") and len(rest) == 1:
                self.freigeben(rest[0], entfernen=befehl == "entziehen")
            else:
                raise HelferFehler("Unbekannter Befehl.")
            return self.status()


def haupt(argumente=None):
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                        format="ipwache-helfer %(levelname)s: %(message)s")
    try:
        antwort = Helfer().ausfuehren(
            sys.argv[1:] if argumente is None else argumente,
            lambda: sys.stdin.read(GROESSTE_EINGABE))
    except HelferFehler as fehler:
        antwort = {"ok": False, "fehler": str(fehler)}
    except Exception:
        log.exception("Unerwarteter Fehler")
        antwort = {"ok": False, "fehler": "Unerwarteter Fehler im Helfer."}
    print(json.dumps(antwort))
    return 0 if antwort["ok"] else 1
