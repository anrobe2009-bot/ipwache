"""Nachprüfung nach „Komplett beenden“ und „Neu starten“."""

import logging
import os
import socket
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEventLoop, QProcess, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QVBoxLayout

log = logging.getLogger(__name__)

PROJEKT = Path(__file__).resolve().parent.parent
PRUEFZIEL = ("www.spamhaus.org", 443)


def eigene_prozesse(wurzel="/proc", benutzer=None):
    """Nummern laufender IP-Wache-Prozesse: eigene Oberfläche und Protokollleser."""
    benutzer = os.getuid() if benutzer is None else benutzer
    funde = []
    for ordner in Path(wurzel).iterdir():
        if not ordner.name.isdigit() or int(ordner.name) == os.getpid():
            continue
        try:
            teile = (ordner / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
            besitzer = ordner.stat().st_uid
        except OSError:
            continue
        teile = [t for t in teile if t]
        oberflaeche = besitzer == benutzer and any(
            a == "-m" and b == "ipwache" for a, b in zip(teile, teile[1:]))
        leser = (len(teile) > 1 and teile[-1] == "protokoll"
                 and teile[-2].endswith("/ipwache-status"))
        if oberflaeche or leser:
            funde.append(int(ordner.name))
    return sorted(funde)


def warten_bis(bedingung, sekunden=10):
    ende = time.monotonic() + sekunden
    while not bedingung():
        if time.monotonic() >= ende:
            return False
        time.sleep(0.1)
    return True


def netz_geht(ziel=PRUEFZIEL):
    try:
        with socket.create_connection(ziel, timeout=5):
            return True
    except OSError as fehler:
        log.warning("Netzprüfung: %s", fehler)
        return False


def bericht(antwort, reste, netz, autostart):
    """Liefert (alles in Ordnung, Text) für das beendete Programm."""
    sperre_aus = antwort["ok"] and antwort["zustand"] == "aus"
    gut = sperre_aus and not reste and netz
    zeilen = ["IP-Wache ist komplett beendet." if gut else "Achtung: Bitte prüfen."]
    if sperre_aus:
        zeilen.append("Die Sperre ist aus, der Schutz ist aus.")
    elif antwort["ok"]:
        zeilen.append("Die Sperre ist noch aktiv.")
    else:
        zeilen.append(f"Die Sperre konnte nicht geprüft werden: {antwort['fehler']}")
    zeilen.append(f"Noch laufende Prozesse: {', '.join(map(str, reste))}." if reste
                  else "Es läuft kein Prozess der IP-Wache mehr.")
    zeilen.append("Das Netz geht normal." if netz else "Das Netz war nicht erreichbar.")
    zeilen.append(autostart)
    return gut, " ".join(zeilen)


def autostart_satz(datei=None):
    datei = Path(datei or Path.home() / ".config/autostart/ipwache.desktop")
    try:
        zeilen = datei.read_text("utf-8").splitlines()
    except FileNotFoundError:
        zeilen = None
    except OSError as fehler:
        log.warning("Autostart unlesbar: %s", fehler)
        return "Ob die IP-Wache nach dem nächsten Rechnerstart startet, ist unbekannt."
    if zeilen is None or "Hidden=true" in zeilen or "X-GNOME-Autostart-enabled=false" in zeilen:
        return "Nach dem nächsten Rechnerstart wird die IP-Wache nicht wieder gestartet."
    return ("Nach dem nächsten Rechnerstart startet die IP-Wache wieder unsichtbar, "
            "die Sperre bleibt aber aus.")


def programm_starten(*argumente):
    return QProcess.startDetached(sys.executable, ["-m", *argumente], str(PROJEKT))[0]


def status_holen():
    from .steuerung import Steuerung
    schleife, antworten = QEventLoop(), []

    def fertig(antwort):
        antworten.append(antwort)
        schleife.quit()

    # Gehört der Anwendung: früher freigegeben stürzt Qt später ab.
    steuerung = Steuerung(QApplication.instance())
    QTimer.singleShot(0, lambda: steuerung.ausfuehren("status", fertig))
    QTimer.singleShot(60_000, schleife.quit)
    schleife.exec()
    return antworten[0] if antworten else {"ok": False, "fehler": "Keine Antwort."}


def ergebnisfenster(satz, starten=programm_starten):
    from .oberflaeche import STIL, ansagen
    fenster = QDialog(objectName="einstellungsfenster")
    fenster.setWindowTitle("IP-Wache beendet")
    fenster.setStyleSheet(STIL.read_text("utf-8"))
    fenster.setAccessibleName(satz)
    spalte = QVBoxLayout(fenster)
    schild = QLabel(satz, objectName="meldung")
    schild.setWordWrap(True)
    schild.setAccessibleName(satz)
    spalte.addWidget(schild)
    wieder = QPushButton("&Wieder starten")
    wieder.setAccessibleName("Wieder starten")
    zu = QPushButton("&Schließen")
    zu.setAccessibleName("Schließen")

    def neu():
        if starten("ipwache"):
            fenster.accept()
        else:
            schild.setText("Der Start ist fehlgeschlagen.")
            ansagen(fenster, schild.text())

    wieder.clicked.connect(lambda _=False: neu())
    zu.clicked.connect(lambda _=False: fenster.reject())
    spalte.addWidget(wieder)
    spalte.addWidget(zu)
    zu.setDefault(True)
    zu.setFocus()
    em = fenster.fontMetrics().height()
    fenster.resize(em * 30, em * 16)
    QTimer.singleShot(300, fenster, lambda: ansagen(fenster, satz))
    return fenster


def haupt(argumente=None):
    from .__main__ import protokoll_einrichten
    protokoll_einrichten()
    alte = int((sys.argv[1:] if argumente is None else argumente)[0])
    anwendung = QApplication.instance() or QApplication(sys.argv)
    anwendung.setApplicationName("IP-Wache")
    anwendung.setDesktopFileName("ipwache")
    # Erst wenn das Programm weg ist, endet auch der Protokollleser.
    warten_bis(lambda: not Path(f"/proc/{alte}").exists())
    warten_bis(lambda: not eigene_prozesse())
    gut, satz = bericht(status_holen(), eigene_prozesse(), netz_geht(), autostart_satz())
    log.warning("Nachprüfung Beenden (%s): %s", "in Ordnung" if gut else "Fehler", satz)
    ergebnisfenster(satz).exec()
    return 0 if gut else 1


if __name__ == "__main__":
    sys.exit(haupt())
