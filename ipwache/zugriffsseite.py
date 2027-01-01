"""Reiter „Zugriffe“: zwei große Zahlen, Diagramm und dieselben Angaben als Text."""

import logging
import threading
import time
from datetime import date

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from . import geo
from .zugriffe import Zugriffe, einteilen, journal_lesen

log = logging.getLogger(__name__)

ZEITRAEUME = (("Letzte 24 Stunden", 24), ("Letzte 7 Tage", 7 * 24),
              ("Letzte 30 Tage", 30 * 24), ("Alles", None))
MEISTE_ZEILEN = 500


def uhrzeit(sekunden, mit_sekunden=False):
    form = "%d.%m.%Y %H:%M:%S" if mit_sekunden else "%d.%m. %H:%M"
    return time.strftime(form, time.localtime(sekunden))


class Diagramm(QWidget):
    """Balken je Zeitabschnitt. Die Farbe kommt aus der Stildatei."""

    def __init__(self):
        super().__init__(objectName="diagramm")
        self.faecher = []
        self.setFocusPolicy(Qt.TabFocus)
        self.setMinimumHeight(11 * self.fontMetrics().height())

    def setzen(self, faecher, beschreibung):
        self.faecher = faecher
        self.setAccessibleName("Diagramm der blockierten Zugriffsversuche")
        self.setAccessibleDescription(beschreibung)
        self.update()

    def paintEvent(self, _event):
        maler = QPainter(self)
        farbe = self.palette().color(self.foregroundRole())
        maler.setPen(farbe)
        zeile = self.fontMetrics().height()
        hoechst = max((n for _, n in self.faecher), default=0)
        flaeche = QRectF(3, zeile * 2.4, self.width() - 6, self.height() - zeile * 4.9)
        maler.drawText(QRectF(3, 0, self.width() - 6, zeile), Qt.AlignLeft,
                       f"Höchstwert: {hoechst} Versuche" if hoechst else "Keine Versuche")
        maler.drawLine(flaeche.bottomLeft(), flaeche.bottomRight())
        if self.faecher:
            breite = flaeche.width() / len(self.faecher)
            for i, (_, anzahl) in enumerate(self.faecher):
                if anzahl:
                    hoehe = max(3.0, flaeche.height() * anzahl / hoechst)
                    links = flaeche.left() + i * breite
                    maler.fillRect(QRectF(links + breite * .1, flaeche.bottom() - hoehe,
                                          breite * .8, hoehe), farbe)
                    zahl = str(anzahl)
                    if self.fontMetrics().horizontalAdvance(zahl) <= breite:
                        maler.drawText(QRectF(links, flaeche.bottom() - hoehe - zeile,
                                              breite, zeile), Qt.AlignCenter, zahl)
            unten = QRectF(3, flaeche.bottom() + 3, self.width() - 6, zeile * 2.4)
            maler.drawText(unten, Qt.AlignLeft | Qt.AlignTop,
                           uhrzeit(self.faecher[0][0]).replace(" ", "\n"))
            maler.drawText(unten, Qt.AlignRight | Qt.AlignTop,
                           uhrzeit(self.faecher[-1][0]).replace(" ", "\n"))
        if self.hasFocus():
            maler.drawRect(self.rect().adjusted(0, 0, -1, -1))


class Zugriffsseite(QScrollArea):
    eingelesen = Signal(object)
    gefunden = Signal(object)
    db_fertig = Signal(str)

    def __init__(self, ordner_daten, ordner_config, melden, im_hintergrund=True):
        super().__init__(widgetResizable=True)
        self.setFocusPolicy(Qt.NoFocus)
        self.melden = melden
        self.im_hintergrund = im_hintergrund
        self.daten = Zugriffe(ordner_config / "zugriffe.json")
        self.db = ordner_daten / geo.DATEI
        self.herkunft = {}
        self.sucht = False
        self.zuletzt_gesucht = 0.0
        self.stand = None

        inhalt = QWidget()
        spalte = QVBoxLayout(inhalt)
        zahlen = QHBoxLayout()
        self.heute_zahl = self._zahl(zahlen, "Heute blockierte IP-Adressen")
        self.gesamt_zahl = self._zahl(zahlen, "Insgesamt blockierte IP-Adressen")
        spalte.addLayout(zahlen)
        self.seit = QLabel(objectName="feldname", wordWrap=True)
        self.seit.setFocusPolicy(Qt.TabFocus)
        spalte.addWidget(self.seit)

        self.zeitraum = QComboBox()
        self.zeitraum.addItems([name for name, _ in ZEITRAEUME])
        self.zeitraum.setAccessibleName("Zeitraum")
        schild = QLabel("&Zeitraum:", objectName="feldname")
        schild.setBuddy(self.zeitraum)
        wahl = QHBoxLayout()
        wahl.addWidget(schild)
        wahl.addWidget(self.zeitraum)
        wahl.addStretch()
        spalte.addLayout(wahl)
        self.diagramm = Diagramm()
        spalte.addWidget(self.diagramm)
        self.zusammenfassung = QLabel(objectName="hinweis", wordWrap=True)
        self.zusammenfassung.setFocusPolicy(Qt.TabFocus)
        spalte.addWidget(self.zusammenfassung)

        self.liste = QListWidget(objectName="zugriffsliste")
        self.liste.setAccessibleName("Von außen blockierte Zugriffsversuche, neueste zuerst")
        self.liste.setWordWrap(True)
        self.liste.setResizeMode(QListWidget.Adjust)
        self.liste.setMinimumHeight(9 * self.fontMetrics().height())
        spalte.addWidget(self.liste, 1)

        self.db_hinweis = QLabel(objectName="hinweis", wordWrap=True)
        spalte.addWidget(self.db_hinweis)
        self.db_knopf = QPushButton("Länderdatenban&k laden")
        self.db_knopf.clicked.connect(self.datenbank_laden)
        zeile = QHBoxLayout()
        zeile.addWidget(self.db_knopf)
        zeile.addStretch()
        spalte.addLayout(zeile)
        self.setWidget(inhalt)

        self.zeitraum.currentIndexChanged.connect(lambda _: self.zeigen())
        self.eingelesen.connect(self._einlesen_fertig)
        self.gefunden.connect(self._suche_fertig)
        self.db_fertig.connect(self._datenbank_fertig)
        # Gebündelt, damit viele Meldungen weder Platte noch Vorleser überrennen.
        self.uhr = QTimer(self, interval=2000)
        self.uhr.timeout.connect(self.auffrischen)
        self.uhr.start()
        self.zeigen()
        if self.daten.ladefehler:
            melden("Die Zugriffsaufzeichnung war beschädigt und wird neu aufgebaut.")

    def _zahl(self, zeile, titel):
        rahmen = QFrame(objectName="karte")
        spalte = QVBoxLayout(rahmen)
        name = QLabel(titel, objectName="kartentitel", wordWrap=True)
        name.setAlignment(Qt.AlignCenter)
        zahl = QLabel(objectName="grosszahl")
        zahl.setAlignment(Qt.AlignCenter)
        zahl.setFocusPolicy(Qt.StrongFocus)
        zahl.setProperty("titel", titel)
        spalte.addWidget(name)
        spalte.addWidget(zahl)
        zeile.addWidget(rahmen)
        return zahl

    def _starten(self, arbeit):
        if self.im_hintergrund:
            threading.Thread(target=arbeit, daemon=True).start()
        else:
            arbeit()

    def buchen(self, zeit, adresse):
        self.daten.buchen(zeit, adresse)

    def einlesen(self, lesen=journal_lesen):
        """Vorhandene Protokolle übernehmen, auch Lücken seit dem letzten Lauf."""
        seit = self.daten.eingelesen_bis
        beginn = time.time_ns() // 1000 - 60_000_000

        def arbeit():
            try:
                self.eingelesen.emit((lesen(seit), beginn))
            except Exception:
                log.exception("Protokolle nicht eingelesen")
                self.eingelesen.emit(None)

        self._starten(arbeit)

    def _einlesen_fertig(self, ergebnis):
        if ergebnis is None:
            self.melden("Alte Protokolle konnten nicht gelesen werden.")
            return
        try:
            self.daten.uebernehmen(*ergebnis)
        except OSError:
            log.exception("Zugriffe nicht gespeichert")
            self.melden("Zugriffe konnten nicht gespeichert werden.")
        self.auffrischen()

    def auffrischen(self):
        if self.daten.geaendert:
            try:
                self.daten.speichern()
            except OSError:
                log.exception("Zugriffe nicht gespeichert")
        aktuell = (len(self.daten.versuche), len(self.daten.adressen), date.today(),
                   time.localtime().tm_hour)
        if aktuell != self.stand:
            self.zeigen()
        self._herkunft_suchen()

    def zeigen(self):
        self.stand = (len(self.daten.versuche), len(self.daten.adressen), date.today(),
                      time.localtime().tm_hour)
        for feld, wert in zip((self.heute_zahl, self.gesamt_zahl), self.daten.zahlen()):
            feld.setText(str(wert))
            feld.setAccessibleName(f"{feld.property('titel')}: {wert}")
        self.seit.setText(self.daten.seit_text() + " Nur Zugriffe von außen. "
                          "Das Protokoll erfasst bei hoher Last nur einen Teil.")
        name, stunden = ZEITRAEUME[self.zeitraum.currentIndex()]
        faecher = einteilen(self.daten.versuche, stunden)
        summe = sum(n for _, n in faecher)
        satz = f"{name}: {summe} Versuche."
        if summe:
            beginn, hoechst = max(faecher, key=lambda f: f[1])
            satz += f" Die meisten im Abschnitt ab {uhrzeit(beginn)} Uhr: {hoechst}."
        self.zusammenfassung.setText(satz)
        self.diagramm.setzen(faecher, satz)
        self._liste_fuellen(faecher[0][0])
        vorhanden = self.db.exists()
        self.db_hinweis.setText(
            "Land und Anbieter stammen aus der lokalen Datenbank von iptoasn.com."
            if vorhanden else
            "Land und Anbieter fehlen. Der Knopf lädt die freie Datenbank von iptoasn.com "
            "als ganze Datei; es werden keine IP-Adressen gesendet.")
        self.db_knopf.setText("Länderdatenban&k erneuern" if vorhanden
                              else "Länderdatenban&k laden")
        self.db_knopf.setAccessibleName(self.db_knopf.text().replace("&", ""))

    def _liste_fuellen(self, ab):
        gewaehlt = self.liste.currentItem()
        merken = gewaehlt.data(Qt.UserRole) if gewaehlt else None
        versuche = sorted((v for v in self.daten.versuche if v[0] >= ab * 1_000_000),
                          reverse=True)
        self.liste.clear()
        for zeit, adresse in versuche[:MEISTE_ZEILEN]:
            text = f"{uhrzeit(zeit / 1_000_000, True)} – {adresse}"
            if adresse in self.herkunft:
                text += f" – {geo.beschreiben(*self.herkunft[adresse])}"
            self.liste.addItem(text)
            item = self.liste.item(self.liste.count() - 1)
            item.setData(Qt.UserRole, f"{zeit} {adresse}")
            if item.data(Qt.UserRole) == merken:
                self.liste.setCurrentItem(item)
        if len(versuche) > MEISTE_ZEILEN:
            self.liste.addItem(f"{len(versuche) - MEISTE_ZEILEN} ältere Versuche nicht gezeigt.")

    def _herkunft_suchen(self):
        fehlend = set(self.daten.adressen) - set(self.herkunft)
        if (self.sucht or not fehlend or not self.db.exists()
                or time.monotonic() - self.zuletzt_gesucht < 30):
            return
        self.sucht = True
        self.zuletzt_gesucht = time.monotonic()

        def arbeit():
            try:
                self.gefunden.emit(geo.suchen(self.db, fehlend))
            except Exception:
                log.exception("Länderdatenbank unlesbar")
                self.gefunden.emit({a: ("", "") for a in fehlend})

        self._starten(arbeit)

    def _suche_fertig(self, funde):
        self.sucht = False
        self.herkunft.update(funde)
        self.zeigen()

    def datenbank_laden(self, _=False, laden=geo.laden):
        self.db_knopf.setEnabled(False)
        self.melden("Länderdatenbank wird geladen.")

        def arbeit():
            try:
                self.db_fertig.emit(laden(self.db))
            except Exception:
                log.exception("Länderdatenbank nicht geladen")
                self.db_fertig.emit("Länderdatenbank nicht geladen.")

        self._starten(arbeit)

    def _datenbank_fertig(self, satz):
        self.db_knopf.setEnabled(True)
        self.db_knopf.setFocus()
        self.herkunft.clear()
        self.zuletzt_gesucht = 0.0
        self.melden(satz)
        self.zeigen()
        self._herkunft_suchen()
