"""Erzeugt das nftables-Skript. Es berührt ausschließlich die Tabelle inet ipwache."""

import ipaddress
import logging

from .protokoll import KENNUNG
from .schutz import GESCHUETZT

log = logging.getLogger(__name__)

TABELLE = "inet ipwache"
# "leer anlegen, dann löschen" klappt auch, wenn die Tabelle noch nicht existiert.
ENTFERNEN = f"table {TABELLE} {{}}\ndelete table {TABELLE}\n"


def _menge(name, version, netze, dauer=None):
    zeilen = [f"  set {name} {{", f"    type ipv{version}_addr",
              "    flags interval, timeout" if dauer else "    flags interval"]
    if netze:
        anhang = f" timeout {dauer}s" if dauer else ""
        zeilen.append("    elements = { " + ",\n      ".join(f"{n}{anhang}" for n in netze) + " }")
    return zeilen + ["  }"]


def _kette(name, haken, regeln):
    return [f"  chain {name} {{",
            f"    type filter hook {haken} priority -10; policy accept;",
            *(f"    {r}" for r in regeln), "  }"]


def erzeugen(sperr4, sperr6, frei=(), dauer=None):
    """dauer: Sekunden bis zum Verfall der Sperren (Probe). Den Verfall erledigt der Kern."""
    frei = [ipaddress.ip_network(n, strict=False) for n in frei]
    zeilen = [f"table {TABELLE} {{", "  counter gesperrt {}"]
    for version, sperr in ((4, sperr4), (6, sperr6)):
        eigene = list(ipaddress.collapse_addresses(n for n in frei if n.version == version))
        zeilen += _menge(f"sperr{version}", version, sperr, dauer)
        zeilen += _menge(f"frei{version}", version, eigene)

    ein, aus, weiter = ['iifname "lo" accept'], ['oifname "lo" accept'], []
    for version, ip in ((4, "ip"), (6, "ip6")):
        lokal = ", ".join(n for n in GESCHUETZT
                          if ipaddress.ip_network(n).version == version
                          and n != "::ffff:0:0/96")
        ein += [f"{ip} saddr {{ {lokal} }} accept", f"{ip} saddr @frei{version} accept"]
        aus += [f"{ip} daddr {{ {lokal} }} accept", f"{ip} daddr @frei{version} accept"]
        # Beim Weiterleiten (Container) ist die eigene Seite privat, daher keine Netz-Ausnahme.
        weiter += [f"{ip} saddr @frei{version} accept", f"{ip} daddr @frei{version} accept"]
    for version, ip in ((4, "ip"), (6, "ip6")):
        for kette, feld, art, entscheidung in (
                (ein, "saddr", "E", "drop"), (aus, "daddr", "A", "reject"),
                (weiter, "saddr", "E", "drop"), (weiter, "daddr", "W", "reject")):
            treffer = f"{ip} {feld} @sperr{version}"
            # Das Limit darf niemals die eigentliche Sperre überspringen.
            limit = "limit rate 5/second burst 10 packets"
            if art == "A":
                # Antworten und bereits bestehende Verbindungen nur protokollieren.
                kette.append(f'{treffer} ct state new ct direction original {limit} log prefix "{KENNUNG}A "')
                kette.append(f'{treffer} ct state != new {limit} log prefix "{KENNUNG}R "')
            else:
                kette.append(f'{treffer} {limit} log prefix "{KENNUNG}{art} "')
            kette.append(f"{treffer} counter name gesperrt {entscheidung}")
    zeilen += _kette("eingang", "input", ein)
    zeilen += _kette("ausgang", "output", aus)
    zeilen += _kette("weiter", "forward", weiter)
    return ENTFERNEN + "\n".join(zeilen + ["}"]) + "\n"
