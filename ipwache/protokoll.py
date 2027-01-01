"""Nur eigene Kernelmeldungen aus diesem Systemstart weitergeben."""
import ipaddress
import json
import re
import subprocess
import select
import sys

KENNUNG = "IPWACHE:"
RICHTUNG = {"E": "Eingehend", "A": "Ausgehend", "W": "Weitergeleitet",
             "R": "Ausgehendes Paket"}


def eintrag(zeile):
    try:
        daten = json.loads(zeile)
        meldung = daten["MESSAGE"]
        art, paket = meldung[len(KENNUNG):].split(" ", 1)
        if not meldung.startswith(KENNUNG) or art not in RICHTUNG:
            return None
        feld = "SRC" if art == "E" else "DST"
        treffer = re.search(r"\b" + feld + r"=([0-9a-fA-F.:]+)(?: |$)", paket)
        if not treffer:
            return None
        adresse = str(ipaddress.ip_address(treffer[1]))
        return [int(daten["__REALTIME_TIMESTAMP"]), RICHTUNG[art], adresse]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def folgen():
    with subprocess.Popen([
        "/usr/bin/journalctl", "--dmesg", "--boot=0", "--follow", "--lines=500",
        "--no-pager", "--output=json", "--output-fields=MESSAGE",
    ], stdout=subprocess.PIPE, bufsize=0) as journal:
        # Auch ohne neue Meldung enden, sobald die Oberfläche die Pipe schließt.
        poller = select.poll()
        poller.register(sys.stdout, 0)
        poller.register(journal.stdout, select.POLLIN)
        rest = b""
        try:
            while True:
                for fd, _ in poller.poll():
                    if fd == sys.stdout.fileno():
                        return
                    block = journal.stdout.read(65536)
                    if not block:
                        return
                    *zeilen, rest = (rest + block).split(b"\n")
                    for zeile in zeilen:
                        daten = eintrag(zeile)
                        if daten:
                            print(json.dumps(daten), flush=True)
        finally:
            journal.terminate()
