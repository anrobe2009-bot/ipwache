"""Fenster der IP-Wache im Stil des Haus-Menüs."""

import json
from datetime import date
import logging
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import (QAccessible, QAccessibleAnnouncementEvent, QKeySequence,
                           QShortcut, QColor, QPalette)
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QPushButton, QScrollArea,
                               QBoxLayout, QStyledItemDelegate, QTabWidget, QVBoxLayout, QWidget)

from .statistik import Tagesstatistik
from .zugriffsseite import Zugriffsseite
from . import VERSION
from . import abschluss, listen, schutz
from .helfer import HelferFehler, freigabe_pruefen

log = logging.getLogger(__name__)

STIL = Path(__file__).with_name("stil.qss")
ZUSTAENDE = {
    "aus": ("■ AUS", "Es wird nichts gesperrt."),
    "probe": ("▲ PROBE", "Bitte bestätigen, sonst geht die Sperre wieder aus."),
    "ein": ("● EIN", "Die Sperre ist bestätigt und aktiv."),
    "unbekannt": ("? UNBEKANNT", "Der Zustand konnte nicht gelesen werden."),
}
HILFE = """F1: diese Hilfe
F6: zwischen Reitern, Inhalt und Fußzeile wechseln
Strg+Tab: nächster Reiter
Alt und unterstrichener Buchstabe: Knopf oder Reiter wählen
Tab und Umschalt+Tab: vor und zurück
Leertaste: ankreuzen oder drücken
Escape: Fenster schließen
Strg+Q: komplett beenden, mit Rückfrage
Strg+Umschalt+N: neu starten, die Sperre bleibt dabei bestehen

Einschalten gilt zuerst 60 Sekunden auf Probe. Prüfe in dieser Zeit, ob das
Internet noch geht, und drücke dann Bestätigen. Schließen ändert nichts an der
Sperre. Die IP-Wache läuft im Hintergrund weiter.
Im Protokoll mit Pfeiltasten wählen und mit Alt+D durchlassen oder Alt+W
die Freigabe zurücknehmen. Escape lässt eine abgefragte Adresse gesperrt."""


def ansagen(widget, text):
    QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(widget, text))


def knopf(text, aktion, name=None):
    k = QPushButton(text)
    k.setAccessibleName(name or text.replace("&", ""))
    k.clicked.connect(lambda _=False: aktion())
    return k


def karte(titel, *inhalt):
    rahmen = QFrame(objectName="karte")
    spalte = QVBoxLayout(rahmen)
    spalte.addWidget(QLabel(titel, objectName="kartentitel"))
    for teil in inhalt:
        if isinstance(teil, (QHBoxLayout, QVBoxLayout)):
            spalte.addLayout(teil)
        else:
            spalte.addWidget(teil)
    return rahmen


def reihe(*teile):
    zeile = QHBoxLayout()
    for teil in teile:
        zeile.addWidget(teil)
    zeile.addStretch()
    return zeile


def seite(*karten):
    inhalt = QWidget()
    spalte = QVBoxLayout(inhalt)
    for k in karten:
        spalte.addWidget(k)
    spalte.addStretch()
    roll = QScrollArea(widgetResizable=True)
    roll.setFocusPolicy(Qt.NoFocus)
    roll.setWidget(inhalt)
    return roll


def text(inhalt="", name="hinweis"):
    schild = QLabel(inhalt, objectName=name)
    schild.setWordWrap(True)
    return schild


class Statusfarbe(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        farbe = index.data(Qt.ForegroundRole)
        if farbe is not None:
            option.palette.setBrush(QPalette.HighlightedText, farbe)


class Protokollseite(QScrollArea):
    def __init__(self, links, rechts):
        super().__init__(widgetResizable=True)
        self.setFocusPolicy(Qt.NoFocus)
        inhalt = QWidget()
        self.teile = QBoxLayout(QBoxLayout.TopToBottom, inhalt)
        self.teile.addWidget(links, 2)
        self.teile.addWidget(rechts, 1)
        self.setWidget(inhalt)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        breit = self.viewport().width() >= 36 * self.fontMetrics().height()
        self.teile.setDirection(QBoxLayout.LeftToRight if breit else QBoxLayout.TopToBottom)


class Sperrfrage(QDialog):
    laeuft = False

    def reject(self):
        if not self.laeuft:
            super().reject()


class Fenster(QDialog):
    geladen = Signal(list)

    def __init__(self, steuerung, speicher, einstellungen, im_hintergrund=True,
                 system=schutz.system_adressen):
        super().__init__(objectName="einstellungsfenster")
        self.steuerung, self.speicher, self.system = steuerung, speicher, system
        self.einstellungen = Path(einstellungen)
        self.im_hintergrund = im_hintergrund
        self.zustand, self.rest, self.laedt = "unbekannt", 0, False
        self.ein_nach_laden = False
        self.endet = False
        self.leser = None
        self.setWindowTitle(f"IP-Wache {VERSION}")
        self.setStyleSheet(STIL.read_text("utf-8"))
        self.beginn = time.time_ns() // 1000
        self.wartend = {}
        self.frage = None
        self.freie = set()
        self.merkdatei = self.einstellungen.with_name("gesperrt-lassen.json")
        try:
            self.abgelehnt = set(json.loads(self.merkdatei.read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            self.abgelehnt = set()
        self._bauen()
        self.geladen.connect(self._nach_laden)

        self.sekunde = QTimer(self, interval=1000)
        self.sekunde.timeout.connect(self._ticken)
        self.abfrage = QTimer(self, interval=10_000)
        self.abfrage.timeout.connect(self.status_holen)

        em = self.fontMetrics().height()
        frei = self.screen().availableGeometry()
        self.resize(min(em * 44, frei.width()), min(em * 34, max(1, frei.height() - 3 * em)))
        self._zeigen_zustand()

    def starten(self):
        """Abfragen und tägliches Laden beginnen (in Tests nicht nötig)."""
        self.abfrage.start()
        self.taeglich = QTimer(self, interval=60 * 60 * 1000)
        self.taeglich.timeout.connect(self._selbst_laden)
        self.taeglich.start()
        self.status_holen()
        self._selbst_laden(beim_start=True)

    def _bauen(self):
        rahmen = QVBoxLayout(self)
        self.roll = QScrollArea(widgetResizable=True)
        self.roll.setFocusPolicy(Qt.NoFocus)
        inhalt = QWidget()
        spalte = QVBoxLayout(inhalt)
        spalte.setContentsMargins(0, 0, 0, 0)
        self.roll.setWidget(inhalt)
        rahmen.addWidget(self.roll, 1)
        titel = QLabel(f"IP-Wache {VERSION}", objectName="fenstertitel")
        schrift = self.font()
        schrift.setPointSizeF(schrift.pointSizeF() * 1.5)
        schrift.setBold(True)
        titel.setFont(schrift)
        spalte.addWidget(titel)

        self.anzeige = text(name="zustand")
        self.anzeige.setAlignment(Qt.AlignCenter)
        self.anzeige.setFont(schrift)
        self.anzeige.setFocusPolicy(Qt.TabFocus)
        self.erklaerung = text()
        self.zaehler = text(name="feldname")
        self.zaehler.setFocusPolicy(Qt.TabFocus)
        self.ein_knopf = knopf("&Einschalten", self.einschalten)
        self.bestaetigen_knopf = knopf("&Bestätigen", self.bestaetigen)
        self.aus_knopf = knopf("&Ausschalten", self.ausschalten)
        self.laden_knopf = knopf("Jetzt a&ktualisieren", self.aktualisieren)
        self.meldung = text(name="meldung")
        self.meldung.setFocusPolicy(Qt.TabFocus)

        wahl = self._wahl_lesen()
        self.haken = {}
        for liste in listen.LISTEN:
            haken = QCheckBox(liste.name)
            haken.setAccessibleName(liste.name.replace("&", ""))
            haken.setChecked(liste.kennung in wahl)
            haken.toggled.connect(lambda _: self._wahl_speichern())
            self.haken[liste.kennung] = haken
        self.herkunft = text()
        self.herkunft.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)

        self.adresse = QLineEdit()
        self.adresse.setAccessibleName("Einzelne IP-Adresse freigeben")
        self.adresse.returnPressed.connect(self.freigeben)
        schild = QLabel("A&dresse:", objectName="feldname")
        schild.setBuddy(self.adresse)
        self.frei_liste = QListWidget(objectName="freigaben")
        self.frei_liste.setAccessibleName("Freigegebene Adressen")
        frei_knopf = knopf("F&reigeben", self.freigeben)
        frei_knopf.setAutoDefault(False)
        weg_knopf = knopf("Freigabe entfer&nen", self.entziehen)

        self.reiter = QTabWidget()
        self.reiter.tabBar().setAccessibleName("Bereiche")
        self.reiter.addTab(seite(
            karte("Zustand", self.anzeige, self.erklaerung, self.zaehler,
                  reihe(self.ein_knopf, self.bestaetigen_knopf, self.aus_knopf)),
            karte("Listen", reihe(self.laden_knopf))), "&Übersicht")
        self.reiter.addTab(seite(karte(
            "Sperrlisten wählen", *self.haken.values(),
            text("Eine geänderte Wahl gilt nach „Jetzt aktualisieren“."), self.herkunft)),
            "&Listen")
        zeile = QHBoxLayout()
        zeile.addWidget(schild)
        zeile.addWidget(self.adresse, 1)
        zeile.addWidget(frei_knopf)
        self.reiter.addTab(seite(karte(
            "Adresse freigeben", zeile, self.frei_liste, reihe(weg_knopf))), "&Freigaben")
        self.verlauf = QListWidget(objectName="verlauf")
        self.verlauf.setItemDelegate(Statusfarbe(self.verlauf))
        self.verlauf.setTextElideMode(Qt.ElideNone)
        self.verlauf.setResizeMode(QListWidget.Adjust)
        self.verlauf.setMinimumHeight(7 * self.fontMetrics().height())
        self.verlauf.setAccessibleName("Gesperrte Verbindungen mit Uhrzeit und Richtung")
        self.verlauf.setWordWrap(True)
        self.aktion = knopf("&Durchlassen", self.protokoll_aktion)
        self.verlauf.currentRowChanged.connect(self.aktion_zeigen)
        self.aktion_zeigen()
        links = karte("Gesperrte Verbindungen", self.verlauf, self.aktion)
        self.werte = {}
        felder = []
        for titel in ("Von außen gesperrt", "Ausgehend gesperrt", "Versuche gesamt (ungefähr)"):
            zahl = QLabel(objectName="tageszahl")
            zahl.setFocusPolicy(Qt.StrongFocus)
            self.werte[titel] = zahl
            felder.extend((text(titel), zahl))
        rechts = karte("Heute", *felder, text(
            "Je Richtung zählt jede Adresse einmal. Weiterleitungen zählen ausgehend. "
            "Das Protokoll erfasst nur einen Teil der Versuche."))
        self.reiter.addTab(Protokollseite(links, rechts), "&Protokoll")
        self.zugriffe = Zugriffsseite(self.speicher.ordner.parent, self.einstellungen.parent,
                                      self.melden_spaeter, self.im_hintergrund)
        self.reiter.addTab(self.zugriffe, "Z&ugriffe")
        self.statistik = Tagesstatistik(self.einstellungen.with_name("heute.json"))
        if self.statistik.ladefehler:
            self.melden("Tagesstatistik konnte nicht geladen werden.")
        self.zahlen_zeigen()
        self.tagesuhr = QTimer(self)
        self.tagesuhr.timeout.connect(self.tag_pruefen)
        self.tagesuhr.start(1000)
        self.reiter.setMinimumHeight(12 * self.fontMetrics().height())
        spalte.addWidget(self.reiter, 1)
        spalte.addWidget(self.meldung)

        self.hilfe_knopf = knopf("&Hilfe (F1)", self.hilfe, "Hilfe, F1")
        self.zu_knopf = knopf("&Schließen", self.close)
        self.neustart_knopf = knopf("Neu star&ten", self.neu_starten,
                                    "Neu starten, Strg Umschalt N")
        self.ende_knopf = knopf("Ko&mplett beenden", self.beenden_fragen,
                                "Komplett beenden, Strg Q")
        for k in (self.neustart_knopf, self.ende_knopf):
            k.setAutoDefault(False)
        rahmen.addLayout(reihe(self.hilfe_knopf, self.zu_knopf))
        rahmen.addLayout(reihe(self.neustart_knopf, self.ende_knopf))

        for taste, aktion in (("F1", self.hilfe), ("F6", self.naechster_bereich),
                              ("Ctrl+Q", self.beenden_fragen),
                              ("Ctrl+Shift+N", self.neu_starten),
                              ("Ctrl+Tab", lambda: self.blaettern(1)),
                              ("Ctrl+Shift+Tab", lambda: self.blaettern(-1))):
            QShortcut(QKeySequence(taste), self).activated.connect(aktion)
        self._herkunft_zeigen()

    # Tastatur

    def blaettern(self, schritt):
        self.reiter.setCurrentIndex((self.reiter.currentIndex() + schritt) % self.reiter.count())
        self.reiter.tabBar().setFocus(Qt.ShortcutFocusReason)

    def naechster_bereich(self):
        leiste, inhalt = self.reiter.tabBar(), self.reiter.currentWidget()
        jetzt = self.focusWidget()
        if jetzt is leiste:
            for w in inhalt.widget().findChildren(QWidget):
                if w.focusPolicy() & Qt.TabFocus and w.isEnabled():
                    w.setFocus(Qt.ShortcutFocusReason)
                    return
        ziel = self.hilfe_knopf if jetzt and inhalt.isAncestorOf(jetzt) else leiste
        ziel.setFocus(Qt.ShortcutFocusReason)

    def hilfe_fenster(self):
        fenster = QDialog(self, objectName="einstellungsfenster")
        fenster.setWindowTitle("Hilfe zur IP-Wache")
        spalte = QVBoxLayout(fenster)
        feld = QListWidget(objectName="hilfeliste")
        feld.setAccessibleName("Hilfe")
        feld.setWordWrap(True)
        feld.addItems([z for z in HILFE.splitlines() if z])
        feld.setCurrentRow(0)
        spalte.addWidget(feld)
        spalte.addWidget(knopf("&Schließen", fenster.close))
        em = self.fontMetrics().height()
        fenster.resize(em * 34, em * 22)
        return fenster

    def hilfe(self):
        self.hilfe_fenster().exec()

    # Listen und Einstellungen

    def _wahl_lesen(self):
        try:
            return set(json.loads(self.einstellungen.read_text("utf-8"))["listen"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as fehler:
            log.error("Einstellungen unlesbar: %s", fehler)
        return {liste.kennung for liste in listen.LISTEN if liste.standard}

    def gewaehlt(self):
        return [liste for liste in listen.LISTEN if self.haken[liste.kennung].isChecked()]

    def _wahl_speichern(self):
        try:
            self.einstellungen.parent.mkdir(parents=True, exist_ok=True)
            listen.schreiben(self.einstellungen,
                             json.dumps({"listen": [x.kennung for x in self.gewaehlt()]}))
        except OSError as fehler:
            log.error("Einstellungen nicht gespeichert: %s", fehler)
            self.melden("Die Wahl konnte nicht gespeichert werden.")

    def _herkunft_zeigen(self):
        hinweise = {self.speicher.stand(x).get("hinweis", "") for x in listen.LISTEN}
        self.herkunft.setText("\n".join(sorted(h for h in hinweise if h)))

    def aktualisieren(self):
        if self.laedt or self.endet:
            return
        auswahl = self.gewaehlt()
        if not auswahl:
            self.melden("Keine Liste gewählt.")
            return
        self.laedt = True
        self.ladewahl = auswahl
        self.laden_knopf.setText("Lädt …")

        def arbeit():
            saetze = []
            for liste in auswahl:
                try:
                    saetze.append(self.speicher.aktualisieren(liste))
                except Exception:
                    log.exception("Aktualisieren von %s", liste.kennung)
                    saetze.append(f"{liste.kennung}: unerwarteter Fehler.")
            self.geladen.emit(saetze)

        if self.im_hintergrund:
            threading.Thread(target=arbeit, daemon=True).start()
        else:
            arbeit()

    def _selbst_laden(self, beim_start=False):
        jetzt = self.speicher.uhr()
        saetze = []
        for liste in self.gewaehlt():
            erfolg = self.speicher.stand(liste).get("erfolg")
            if erfolg is None or jetzt - erfolg >= listen.TAG:
                self.aktualisieren()
                return
            if beim_start:
                netze = self.speicher.netze(liste)
                if not netze:
                    self.aktualisieren()
                    return
                saetze.append(self.speicher.aktuell(liste.name.replace("&", ""), netze, erfolg))
        if saetze:
            self.melden(" ".join(saetze))

    def _nach_laden(self, saetze):
        if self.endet:
            return
        self.laedt = False
        self.laden_knopf.setText("Jetzt a&ktualisieren")
        self._herkunft_zeigen()
        self.melden(" ".join(saetze))
        if self.ein_nach_laden:
            self.ein_nach_laden = False
            if self.ladewahl != self.gewaehlt():
                self.melden("Listenwahl geändert. Bitte erneut einschalten.")
                return
            if not all(self.speicher.netze(x) for x in self.ladewahl):
                self.melden(" ".join(saetze) + " Bitte später erneut aktualisieren.")
                return
            self._einschalten()
            return
        if self.zustand in ("ein", "probe"):
            eingabe = self._eingabe()
            if eingabe:
                self.steuerung.ausfuehren("anwenden", self._antwort, eingabe=eingabe)

    def _eingabe(self):
        netze = [n for liste in self.gewaehlt() for n in self.speicher.netze(liste)]
        sperr4, sperr6 = schutz.bereinigen(netze, self.system())
        if not sperr4 and not sperr6:
            return None
        return json.dumps({"netze": [str(n) for n in sperr4 + sperr6]})

    # Befehle an den Helfer

    def einschalten(self):
        wahl = self.gewaehlt()
        if not wahl:
            self.melden("Keine Liste gewählt.")
            return
        if self.laedt or not all(self.speicher.netze(x) for x in wahl):
            self.ein_nach_laden = True
            self.melden("Lade Sperrlisten zum Einschalten.")
            self.aktualisieren()
            return
        self._einschalten()

    def _einschalten(self):
        eingabe = self._eingabe()
        if not eingabe:
            self.melden("Keine verwendbaren Sperreinträge vorhanden.")
            return
        self.steuerung.ausfuehren("ein", self._antwort, eingabe=eingabe)

    def bestaetigen(self):
        self.steuerung.ausfuehren("bestaetigen", self._antwort)

    def ausschalten(self):
        self.ein_nach_laden = False
        self.steuerung.ausfuehren("aus", self._antwort)

    def freigeben(self):
        adresse = self.adresse.text().strip()
        try:
            adresse = freigabe_pruefen(adresse)
        except HelferFehler as fehler:
            self.melden(str(fehler))
            return

        def fertig(antwort):
            self._antwort(antwort)
            if antwort["ok"]:
                self.merken(adresse.split("/")[0], False)
                self.adresse.clear()
                self.melden(f"{adresse} ist freigegeben.")

        self.steuerung.ausfuehren("freigeben", fertig, argument=adresse)

    def entziehen(self):
        eintrag = self.frei_liste.currentItem()
        if eintrag is None:
            self.melden("Bitte zuerst eine freigegebene Adresse auswählen.")
            return
        adresse = eintrag.text()

        def fertig(antwort):
            self._antwort(antwort)
            if antwort["ok"]:
                self.merken(adresse.split("/")[0], True)

        self.steuerung.ausfuehren("entziehen", fertig, argument=adresse)

    def status_holen(self):
        if not self.steuerung.beschaeftigt():
            self.steuerung.ausfuehren("status", self._status_antwort)

    def _status_antwort(self, antwort):
        # Die regelmäßige Abfrage wiederholt denselben Fehler nicht laut.
        if antwort["ok"] or antwort["fehler"] != self.meldung.text():
            self._antwort(antwort)

    def _antwort(self, antwort):
        if not antwort["ok"]:
            self.melden(antwort["fehler"])
            return
        vorher = self.zustand
        self.zustand, self.rest = antwort["zustand"], antwort["rest"]
        self.zaehler.setText(f"Gesperrte Verbindungsversuche (Pakete): {antwort['gesperrt']}")
        if [self.frei_liste.item(i).text() for i in range(self.frei_liste.count())] != antwort["frei"]:
            self.frei_liste.clear()
            self.frei_liste.addItems(antwort["frei"])
        freie = {n.split("/")[0] for n in antwort["frei"]}
        if freie != self.freie:
            self.freie = freie
            for i in range(self.verlauf.count()):
                self.status_faerben(self.verlauf.item(i))
        self.aktion_zeigen()
        if self.zustand == "aus":
            self.wartend.clear()
        self._zeigen_zustand()
        if vorher != self.zustand:
            kurz, lang = ZUSTAENDE[self.zustand]
            ansagen(self, f"{kurz[2:]}. {lang}")
            if self.zustand == "probe":
                self.reiter.setCurrentIndex(0)
                self.bestaetigen_knopf.setFocus()

    def _zeigen_zustand(self):
        kurz, lang = ZUSTAENDE[self.zustand]
        if self.zustand == "probe":
            kurz = f"{kurz}, noch {self.rest} Sekunden"
            self.sekunde.start()
        else:
            self.sekunde.stop()
        self.anzeige.setText(kurz)
        self.anzeige.setAccessibleName(f"Zustand: {kurz[2:]}")
        self.anzeige.setProperty("zustand", self.zustand)
        self.anzeige.style().unpolish(self.anzeige)
        self.anzeige.style().polish(self.anzeige)
        self.erklaerung.setText(lang)
        hatte_fokus = self.focusWidget()
        self.ein_knopf.setEnabled(self.zustand in ("aus", "unbekannt"))
        self.bestaetigen_knopf.setEnabled(self.zustand == "probe")
        if hatte_fokus in (self.ein_knopf, self.bestaetigen_knopf) and not hatte_fokus.isEnabled():
            self.aus_knopf.setFocus()

    def _ticken(self):
        self.rest = max(0, self.rest - 1)
        self._zeigen_zustand()
        if self.rest in (30, 10):
            ansagen(self, f"Noch {self.rest} Sekunden zum Bestätigen.")
        if self.rest == 0:
            self.sekunde.stop()
            self.status_holen()

    # Beenden und Neustart

    def beenden_frage(self):
        frage = QDialog(self, objectName="einstellungsfenster")
        frage.setWindowTitle("IP-Wache komplett beenden?")
        start = abschluss.autostart_satz().rstrip(".")
        satz = (f"Komplett beenden: Der Schutz ist dann aus, und "
                f"{start[0].lower()}{start[1:]} – trotzdem?")
        frage.setAccessibleName(satz)
        spalte = QVBoxLayout(frage)
        spalte.addWidget(text(satz, "meldung"))
        frage.ja = knopf("Komplett &beenden", frage.accept)
        frage.nein = knopf("&Abbrechen", frage.reject)
        frage.ja.setAutoDefault(False)
        frage.nein.setDefault(True)
        spalte.addLayout(reihe(frage.nein, frage.ja))
        frage.nein.setFocus()
        em = self.fontMetrics().height()
        frage.resize(em * 30, em * 12)
        return frage

    def beenden_fragen(self):
        if self.endet:
            return
        frage = self.beenden_frage()
        QTimer.singleShot(0, frage, lambda: ansagen(frage, frage.accessibleName()))
        if frage.exec() == QDialog.Accepted:
            self.komplett_beenden()
        frage.deleteLater()

    def komplett_beenden(self):
        if self.endet:
            return
        self.endet = True
        self.ein_nach_laden = False
        self.wartend.clear()
        self.melden("Beende: Sperre wird ausgeschaltet.")

        def fertig(antwort):
            if not antwort["ok"] or antwort["zustand"] != "aus":
                self.endet = self.laedt = False
                self.laden_knopf.setText("Jetzt a&ktualisieren")
                grund = antwort.get("fehler", "Die Sperre ist noch aktiv.")
                self.melden(f"Nicht beendet. {grund}")
                return
            if not abschluss.programm_starten("ipwache.abschluss", str(os.getpid())):
                self.endet = False
                self._antwort(antwort)
                self.melden("Die Sperre ist aus, aber die Nachprüfung startet nicht. "
                            "Das Programm läuft weiter.")
                return
            self._schluss()

        self.steuerung.ausfuehren("aus", fertig)

    def neu_starten(self):
        if self.endet:
            return
        if self.steuerung.beschaeftigt():
            self.melden("Bitte kurz warten, dann erneut neu starten.")
            return
        if not abschluss.programm_starten("ipwache", "--nach-neustart", str(os.getpid())):
            self.melden("Neu starten ist fehlgeschlagen. Das Programm läuft weiter.")
            return
        self.endet = True
        self.melden("Die IP-Wache startet neu.")
        self._schluss()

    def _schluss(self):
        for uhr in self.findChildren(QTimer):
            uhr.stop()
        if self.leser:
            self.leser.beenden()
        QApplication.instance().quit()

    def neustart_melden(self, vorsatz="Neu gestartet. "):
        def fertig(antwort):
            self._antwort(antwort)
            if not antwort["ok"]:
                satz = f"{vorsatz}Schutz nicht prüfbar. {antwort['fehler']}"
            elif antwort["zustand"] == "ein":
                satz = vorsatz + ("Der Schutz läuft wieder." if vorsatz else "Der Schutz läuft.")
            elif antwort["zustand"] == "probe":
                satz = vorsatz + "Der Schutz läuft auf Probe, bitte bestätigen."
            else:
                satz = vorsatz + "Der Schutz ist aus, mit Einschalten wieder einschaltbar."
            log.warning("Nachprüfung Schutz: %s", satz)
            self.melden(satz)

        self.steuerung.ausfuehren("status", fertig)

    def melden(self, satz):
        self.meldung.setText(satz)
        self.meldung.setAccessibleName(f"Meldung: {satz}")
        ansagen(self, satz)

    def merken(self, adresse, gesperrt):
        if gesperrt == (adresse in self.abgelehnt):
            return
        if gesperrt:
            self.abgelehnt.add(adresse)
        else:
            self.abgelehnt.discard(adresse)
        try:
            self.merkdatei.parent.mkdir(parents=True, exist_ok=True)
            listen.schreiben(self.merkdatei, json.dumps(sorted(self.abgelehnt)))
        except OSError:
            self.melden("Entscheidung gilt nur bis zur nächsten Anmeldung.")

    def melden_spaeter(self, satz):
        # Beim Aufbau gibt es das Meldungsfeld schon, die Zeitschleife stellt die Ansage zu.
        QTimer.singleShot(0, self, lambda: self.melden(satz))

    def zahlen_zeigen(self):
        for (titel, feld), zahl in zip(self.werte.items(), self.statistik.zahlen()):
            feld.setText(str(zahl))
            feld.setAccessibleName(f"Heute, {titel}: {zahl}")

    def tag_pruefen(self):
        if self.statistik.tag != date.today().isoformat():
            self.statistik_aktualisieren()

    def statistik_aktualisieren(self, *eintrag):
        try:
            if eintrag:
                self.statistik.buchen(*eintrag)
            else:
                self.statistik.tageswechsel()
        except OSError:
            self.melden("Tagesstatistik konnte nicht gespeichert werden.")
        self.zahlen_zeigen()

    def status_faerben(self, item):
        adresse = item.data(Qt.UserRole)
        frei = adresse in self.freie
        status = "● Durchgelassen" if frei else "■ Gesperrt"
        item.setForeground(QColor("#146332" if frei else "#a20d21"))
        item.setText(f"{status} – {adresse}\n{item.data(Qt.UserRole + 1)}")

    def eintrag(self, zeit, richtung, adresse):
        self.statistik_aktualisieren(zeit, richtung, adresse)
        if richtung == "Eingehend":
            self.zugriffe.buchen(zeit, adresse)
        uhr = time.strftime("%d.%m. %H:%M:%S", time.localtime(zeit / 1_000_000))
        self.verlauf.insertItem(0, "")
        item = self.verlauf.item(0)
        item.setData(Qt.UserRole, adresse)
        item.setData(Qt.UserRole + 1, f"{uhr} – {richtung}")
        self.status_faerben(item)
        if self.verlauf.count() > 500:
            self.verlauf.takeItem(500)
        if self.verlauf.currentRow() < 0:
            self.verlauf.setCurrentRow(0)
        if (richtung == "Ausgehend" and zeit >= self.beginn
                and adresse not in self.abgelehnt and adresse not in self.freie
                and adresse != getattr(self.frage, "adresse", None)):
            self.wartend[adresse] = None
            self.naechste_frage()

    def aktion_zeigen(self):
        item = self.verlauf.currentItem()
        self.aktion.setEnabled(item is not None)
        frei = item and item.data(Qt.UserRole) in self.freie
        self.aktion.setText("&Wieder sperren" if frei else "&Durchlassen")
        self.aktion.setAccessibleName(self.aktion.text().replace("&", ""))

    def protokoll_aktion(self):
        item = self.verlauf.currentItem()
        if item:
            adresse = item.data(Qt.UserRole)
            self.entscheiden(adresse, adresse in self.freie)

    def entscheiden(self, adresse, entziehen=False, dialog=None):
        def fertig(antwort):
            self._antwort(antwort)
            if antwort["ok"]:
                self.merken(adresse, entziehen)
                satz = "Freigabe entfernt." if entziehen else "Bitte Seite neu laden mit F5"
            else:
                satz = antwort["fehler"]
            if dialog is None:
                if antwort["ok"]:
                    self.melden(satz)
            else:
                dialog.laeuft = False
                dialog.setAccessibleName(satz)
                dialog.hinweis.setText(satz)
                dialog.gruen.hide()
                dialog.rot.setText("&Schließen")
                dialog.rot.setAccessibleName("Schließen")
                dialog.rot.setEnabled(True)
                dialog.rot.setFocus()
                ansagen(dialog, satz)

        self.steuerung.ausfuehren("entziehen" if entziehen else "freigeben", fertig,
                                  argument=freigabe_pruefen(adresse))

    def naechste_frage(self):
        if self.frage is not None:
            return
        while self.wartend:
            adresse = next(iter(self.wartend))
            del self.wartend[adresse]
            if adresse not in self.freie and adresse not in self.abgelehnt:
                break
        else:
            return
        dialog = self.frage = Sperrfrage(self, objectName="sperrfrage")
        dialog.adresse = adresse
        dialog.setWindowFlag(Qt.WindowStaysOnTopHint)
        dialog.setWindowModality(Qt.ApplicationModal)
        satz = f"Adresse {adresse} ist gesperrt. Trotzdem zulassen?"
        dialog.setWindowTitle("IP-Wache")
        dialog.setAccessibleName(satz)
        layout = QVBoxLayout(dialog)
        dialog.hinweis = text(satz, "frage")
        dialog.hinweis.setAlignment(Qt.AlignCenter)
        layout.addWidget(dialog.hinweis)
        dialog.entschieden = False

        def durchlassen():
            dialog.laeuft = True
            dialog.entschieden = True
            dialog.gruen.setEnabled(False)
            dialog.rot.setEnabled(False)
            self.entscheiden(adresse, dialog=dialog)

        def geschlossen(_):
            if not dialog.entschieden:
                self.merken(adresse, True)
            self.frage = None
            dialog.deleteLater()
            QTimer.singleShot(0, self.naechste_frage)

        dialog.gruen = knopf("● &Durchlassen", durchlassen, "Durchlassen")
        dialog.rot = knopf("■ &Gesperrt lassen", dialog.reject, "Gesperrt lassen")
        for taste, name in ((dialog.gruen, "gruen"), (dialog.rot, "rot")):
            taste.setObjectName(name)
            layout.addWidget(taste, 1)
        dialog.rot.setDefault(True)
        dialog.rot.setFocus()
        dialog.finished.connect(geschlossen)
        em = self.fontMetrics().height()
        platz = self.screen().availableGeometry()
        dialog.resize(min(40 * em, platz.width()), min(24 * em, platz.height()))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        ansagen(dialog, satz)
