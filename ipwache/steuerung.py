"""Ruft den Root-Helfer über pkexec auf, ohne die Oberfläche anzuhalten."""

import json
import logging
import os

from PySide6.QtCore import QObject, QProcess

log = logging.getLogger(__name__)

HELFER = "/usr/local/libexec/ipwache-helfer"


class Steuerung(QObject):
    def __init__(self, eltern=None, helfer=HELFER):
        super().__init__(eltern)
        self.helfer = helfer
        self._schlange = []
        self._prozess = None

    def beschaeftigt(self):
        return self._prozess is not None or bool(self._schlange)

    def ausfuehren(self, befehl, fertig, argument=None, eingabe=None):
        self._schlange.append((befehl, fertig, argument, eingabe))
        self._weiter()

    def _weiter(self):
        if self._prozess is not None or not self._schlange:
            return
        befehl, fertig, argument, eingabe = self._schlange.pop(0)
        if befehl == "status":
            programm = os.path.join(os.path.dirname(self.helfer), "ipwache-status")
            argumente = []
        else:
            programm = self.helfer
            argumente = [befehl] + ([argument] if argument else [])
        if not os.path.exists(programm):
            fertig({"ok": False, "fehler": "Der Helfer ist nicht installiert. Siehe README."})
            self._weiter()
            return
        prozess = self._prozess = QProcess(self)

        def ende(code, _art=None):
            if self._prozess is not prozess:
                return
            self._prozess = None
            prozess.deleteLater()
            fertig(antwort_lesen(code, bytes(prozess.readAllStandardOutput())))
            self._weiter()

        prozess.finished.connect(ende)
        prozess.errorOccurred.connect(
            lambda fehler: ende(-1) if fehler == QProcess.FailedToStart else None)
        prozess.start("pkexec", [programm, *argumente])
        if eingabe is not None:
            prozess.write(eingabe.encode("utf-8"))
        prozess.closeWriteChannel()


def antwort_lesen(code, ausgabe):
    if code in (126, 127):
        return {"ok": False, "fehler": "Die Anmeldung wurde abgebrochen oder abgelehnt."}
    try:
        antwort = json.loads(ausgabe.decode("utf-8").strip().splitlines()[-1])
        antwort["ok"]
        return antwort
    except (ValueError, IndexError, KeyError, TypeError) as fehler:
        log.error("Antwort des Helfers unlesbar (Code %s): %s", code, fehler)
        return {"ok": False, "fehler": "Der Helfer hat nicht verständlich geantwortet."}


class Protokoll(QObject):
    def __init__(self, eltern, empfangen, melden):
        super().__init__(eltern)
        self.empfangen = empfangen
        self.prozess = QProcess(self)
        self.prozess.readyReadStandardOutput.connect(self.lesen)
        self.prozess.finished.connect(lambda *_: melden("Protokollüberwachung beendet."))
        self.prozess.errorOccurred.connect(lambda *_: melden("Protokoll nicht verfügbar."))
        self.prozess.start("pkexec", ["/usr/local/libexec/ipwache-status", "protokoll"])

    def beenden(self):
        # Der Leser läuft als root und endet selbst, sobald dieser Prozess die Pipe schließt.
        self.prozess.blockSignals(True)

    def lesen(self):
        while self.prozess.canReadLine():
            self.empfangen(*json.loads(bytes(self.prozess.readLine())))
