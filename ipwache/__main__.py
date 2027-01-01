"""Start der Oberfläche (ohne Root): python3 -m ipwache"""

import logging
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QLockFile, QStandardPaths
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from .abschluss import warten_bis
from .listen import Speicher
from .oberflaeche import Fenster
from .steuerung import Steuerung, Protokoll


log = logging.getLogger(__name__)


def ordner(variable, ersatz):
    return Path(os.environ.get(variable) or Path.home() / ersatz) / "ipwache"


# Testzugang für die laufende Instanz, nur für denselben Benutzer erreichbar.
BEFEHLE = ("neustart", "beenden", "einschalten", "bestaetigen", "status")


def protokoll_einrichten():
    protokoll = ordner("XDG_STATE_HOME", ".local/state")
    protokoll.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=protokoll / "ipwache.log", level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def haupt():
    protokoll_einrichten()
    anwendung = QApplication(sys.argv)
    anwendung.setApplicationName("IP-Wache")
    anwendung.setDesktopFileName("ipwache")
    still = "--hintergrund" in sys.argv
    anwendung.setQuitOnLastWindowClosed(False)
    befehl = next((a.removeprefix("--steuern=") for a in sys.argv if a.startswith("--steuern=")), None)
    if befehl is not None and befehl not in BEFEHLE:
        return 2
    neustart = "--nach-neustart" in sys.argv
    if neustart:
        alte = int(sys.argv[sys.argv.index("--nach-neustart") + 1])
        if not warten_bis(lambda: not Path(f"/proc/{alte}").exists()):
            log.error("Die alte Instanz läuft noch.")
    pfad = str(Path(QStandardPaths.writableLocation(QStandardPaths.RuntimeLocation))
               / "ipwache.sock")
    sperre = QLockFile(pfad + ".lock")
    sperre.setStaleLockTime(0)
    if not sperre.tryLock(0):
        if still:
            return 0
        client = QLocalSocket()
        for _ in range(30):
            client.connectToServer(pfad)
            if client.waitForConnected(100):
                if befehl:
                    client.write(befehl.encode("ascii") + b"\n")
                    client.waitForBytesWritten(1000)
                client.disconnectFromServer()
                return 0
            client.abort()
            time.sleep(0.1)
        return 1
    if befehl:
        return 1  # Es läuft keine Instanz, die den Befehl annehmen könnte.
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    QLocalServer.removeServer(pfad)
    if not server.listen(pfad):
        raise RuntimeError(server.errorString())
    fenster = Fenster(Steuerung(anwendung),
                      Speicher(ordner("XDG_DATA_HOME", ".local/share") / "listen"),
                      ordner("XDG_CONFIG_HOME", ".config") / "einstellungen.json")

    def verbunden():
        while server.hasPendingConnections():
            kanal = server.nextPendingConnection()
            kanal.waitForReadyRead(500)
            wunsch = bytes(kanal.readAll()).decode("ascii", "replace").strip()
            kanal.deleteLater()
            aktion = {"neustart": fenster.neu_starten, "beenden": fenster.komplett_beenden,
                      "einschalten": fenster.einschalten, "bestaetigen": fenster.bestaetigen,
                      "status": lambda: fenster.neustart_melden("")}.get(wunsch)
            if aktion:
                aktion()
            else:
                anzeigen()

    def anzeigen():
        ziel = anwendung.activeModalWidget() or fenster
        ziel.showNormal()
        ziel.raise_()
        ziel.activateWindow()

    server.newConnection.connect(verbunden)
    if not still:
        anzeigen()
    fenster.starten()
    fenster.zugriffe.einlesen()
    fenster.leser = Protokoll(fenster, fenster.eintrag, fenster.melden)
    if neustart:
        fenster.neustart_melden()
    code = anwendung.exec()
    if fenster.endet:
        # Qt wartete sonst 30 s auf den root-Leser; der endet erst, wenn die Pipe zu ist.
        server.close()
        sperre.unlock()
        os._exit(code)
    return code


if __name__ == "__main__":
    sys.exit(haupt())
