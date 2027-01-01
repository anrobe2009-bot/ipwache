"""Oberfläche ohne Bildschirm, mit nachgestelltem Helfer."""

import json
import logging
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox,  # noqa: E402
                               QLabel, QLineEdit, QListWidget)

from ipwache import listen, oberflaeche, steuerung  # noqa: E402

logging.disable(logging.CRITICAL)
app = QApplication.instance() or QApplication([])


class FalscheSteuerung:
    def __init__(self):
        self.befehle = []

    def beschaeftigt(self):
        return False

    def ausfuehren(self, befehl, fertig, argument=None, eingabe=None):
        self.befehle.append((befehl, argument, eingabe))
        self.fertig = fertig

    def antworten(self, zustand, rest=0, gesperrt=0, frei=()):
        self.fertig({"ok": True, "zustand": zustand, "rest": rest, "gesperrt": gesperrt,
                     "frei": list(frei)})


class OberflaecheTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ordner = Path(tmp.name)
        zeilen = [json.dumps({"cidr": f"9.{i}.0.0/16"}) for i in range(120)]
        zeilen.append(json.dumps({"type": "metadata", "records": 120, "copyright": "(c) Test"}))
        self.speicher = listen.Speicher(self.ordner / "listen", lambda url: "\n".join(zeilen))
        self.st = FalscheSteuerung()
        self.f = self.neu()

    def neu(self):
        f = oberflaeche.Fenster(self.st, self.speicher, self.ordner / "e.json",
                                im_hintergrund=False, system=lambda: ["9.0.0.1"])
        self.addCleanup(f.close)
        f.show()
        f.activateWindow()
        app.processEvents()
        return f

    def laden_und_probe(self):
        self.f.aktualisieren()
        self.f.einschalten()
        self.st.antworten("probe", 60)

    def test_standardwahl_und_speichern(self):
        self.assertEqual([x.kennung for x in self.f.gewaehlt()], ["drop_v4", "drop_v6"])
        self.f.haken["firehol_level1"].setChecked(True)
        self.assertIn("firehol_level1", [x.kennung for x in self.neu().gewaehlt()])

    def test_einschalten_ohne_liste(self):
        self.f.einschalten()
        self.assertEqual([b[0] for b in self.st.befehle], ["ein"])
        for liste in self.f.gewaehlt():
            self.assertEqual(len(self.speicher.netze(liste)), 120)

    def test_einschalten_waehrend_laden(self):
        with patch.object(oberflaeche.threading, "Thread") as thread:
            self.f.im_hintergrund = True
            self.f.aktualisieren()
            self.f.einschalten()
            self.assertEqual(self.st.befehle, [])
            thread.assert_called_once()
            thread.call_args.kwargs["target"]()
        self.assertEqual([b[0] for b in self.st.befehle], ["ein"])

    def test_start_mit_aktuellen_listen(self):
        self.f.aktualisieren()
        fenster = self.neu()
        with patch.object(self.speicher, "holen") as holen:
            fenster.starten()
            holen.assert_not_called()
        self.assertEqual(fenster.meldung.text().count("Liste ist aktuell, 120 Einträge"), 2)
        self.assertEqual([b[0] for b in self.st.befehle], ["status"])

    def test_kleine_hoehe(self):
        self.f.resize(600, 240)
        self.f.melden("Lange Meldung " * 40)
        app.processEvents()
        self.assertLessEqual(self.f.height(), 240)
        self.assertGreater(self.f.roll.verticalScrollBar().maximum(), 0)
        for knopf in (self.f.hilfe_knopf, self.f.zu_knopf):
            self.assertTrue(self.f.rect().contains(knopf.geometry()))
            self.assertTrue(knopf.isVisible())

    def test_einschalten_ohne_liste_bei_ladefehler(self):
        self.speicher.holen = lambda url: ""

        self.f.einschalten()
        self.assertEqual(self.st.befehle, [])
        self.assertIn("aktualisieren", self.f.meldung.text())

    def test_probe_zustand_und_fokus(self):
        self.laden_und_probe()
        befehl, _, eingabe = self.st.befehle[-1]
        self.assertEqual(befehl, "ein")
        self.assertNotIn("9.0.0.1/32", json.loads(eingabe)["netze"])
        self.assertEqual(self.f.anzeige.text(), "▲ PROBE, noch 60 Sekunden")
        self.assertFalse(self.f.ein_knopf.isEnabled())
        self.assertIs(self.f.focusWidget(), self.f.bestaetigen_knopf)
        self.f.bestaetigen_knopf.click()
        self.st.antworten("ein", gesperrt=5)
        self.assertEqual(self.f.anzeige.text(), "● EIN")
        self.assertIn("5", self.f.zaehler.text())
        self.assertIs(self.f.focusWidget(), self.f.aus_knopf)

    def test_probe_laeuft_ab(self):
        self.laden_und_probe()
        for _ in range(60):
            self.f._ticken()
        self.assertEqual(self.st.befehle[-1][0], "status")
        self.st.antworten("aus")
        self.assertEqual(self.f.anzeige.text(), "■ AUS")
        self.assertFalse(self.f.sekunde.isActive())

    def test_aktualisieren_wendet_nur_bei_aktiver_sperre_an(self):
        self.f.aktualisieren()
        self.assertEqual(self.st.befehle, [])
        self.f.status_holen()
        self.st.antworten("ein")
        self.f.aktualisieren()
        self.assertEqual(self.st.befehle[-1][0], "anwenden")

    def test_fehler_wird_gemeldet(self):
        self.f.ausschalten()
        self.st.fertig({"ok": False, "fehler": "Abgelehnt."})
        self.assertEqual(self.f.meldung.text(), "Abgelehnt.")

    def test_statusfehler_ohne_schleife(self):
        self.f.status_holen()
        for _ in range(2):
            self.st.fertig({"ok": False, "fehler": "Kein Helfer."})
        app.processEvents()
        self.assertEqual(len(self.st.befehle), 1)

    def test_freigeben_per_eingabetaste(self):
        self.f.reiter.setCurrentIndex(2)
        self.f.adresse.setFocus()
        self.f.adresse.setText("9.1.1.1")
        QTest.keyClick(self.f.adresse, Qt.Key_Return)
        self.assertEqual([b[:2] for b in self.st.befehle], [("freigeben", "9.1.1.1/32")])
        self.st.antworten("aus", frei=["9.1.1.1/32"])
        self.assertEqual(self.f.adresse.text(), "")
        self.f.frei_liste.setCurrentRow(0)
        self.f.entziehen()
        self.assertEqual(self.st.befehle[-1][:2], ("entziehen", "9.1.1.1/32"))

    def test_ungueltige_adresse(self):
        self.f.adresse.setText("Unsinn")
        self.f.freigeben()
        self.assertEqual(self.st.befehle, [])

    def test_fragen_einzeln_und_escape_bleibt(self):
        f = self.f
        jetzt = f.beginn
        f.eintrag(jetzt - 1, "Ausgehend", "9.1.1.1")
        f.eintrag(jetzt, "Eingehend", "9.1.1.1")
        f.eintrag(jetzt, "Weitergeleitet", "9.1.1.1")
        self.assertIsNone(f.frage)
        with patch.object(oberflaeche, "ansagen") as ansage:
            f.eintrag(jetzt, "Ausgehend", "9.1.1.1")
            erste = f.frage
            ansage.assert_called_with(erste, "Adresse 9.1.1.1 ist gesperrt. Trotzdem zulassen?")
        self.assertTrue(erste.rot.isDefault())
        self.assertIs(erste.focusWidget(), erste.rot)
        f.eintrag(jetzt, "Ausgehend", "9.1.1.1")
        f.eintrag(jetzt, "Ausgehend", "9.2.2.2")
        self.assertIs(f.frage, erste)
        QTest.keyClick(erste, Qt.Key_Escape)
        app.processEvents()
        self.assertEqual(f.frage.adresse, "9.2.2.2")
        f.frage.rot.click()
        app.processEvents()
        self.assertIsNone(f.frage)
        neu = self.neu()
        neu.eintrag(neu.beginn, "Ausgehend", "9.1.1.1")
        self.assertIsNone(neu.frage)
        self.assertFalse(self.st.befehle)

    def test_durchlassen_und_zuruecknehmen(self):
        f = self.f
        f.eintrag(f.beginn, "Ausgehend", "2001:db8::1")
        f.frage.gruen.click()
        self.assertEqual(self.st.befehle[-1][:2], ("freigeben", "2001:db8::1/128"))
        self.st.antworten("ein", frei=["2001:db8::1/128"])
        self.assertEqual(f.frage.hinweis.text(), "Bitte Seite neu laden mit F5")
        f.frage.reject()
        self.assertEqual(f.aktion.accessibleName(), "Wieder sperren")
        f.aktion.click()
        self.assertEqual(self.st.befehle[-1][:2], ("entziehen", "2001:db8::1/128"))
        self.st.antworten("ein")
        self.assertEqual(f.aktion.accessibleName(), "Durchlassen")

    def test_protokoll_farben_und_zahlen(self):
        f = self.f
        f.reiter.setCurrentIndex(3)
        for i in range(2):
            f.eintrag(f.beginn + i, "Eingehend", "192.0.2.1")
        for frei, wort, farbe in ((False, "■ Gesperrt", "#a20d21"),
                                  (True, "● Durchgelassen", "#146332"),
                                  (False, "■ Gesperrt", "#a20d21")):
            f.status_holen()
            self.st.antworten("ein", frei=["192.0.2.1/32"] if frei else [])
            for i in range(2):
                item = f.verlauf.item(i)
                self.assertTrue(item.text().startswith(wort))
                self.assertEqual(item.foreground().color().name(), farbe)
            for (titel, feld), zahl in zip(f.werte.items(), (1, 0, 2)):
                self.assertEqual(feld.accessibleName(), f"Heute, {titel}: {zahl}")
        f.aktion.setFocus()
        QTest.keyClick(f.aktion, Qt.Key_Tab)
        self.assertIs(f.focusWidget(), next(iter(f.werte.values())))

    def test_screenreader_namen(self):
        for art in (QAbstractButton, QCheckBox, QLineEdit, QListWidget):
            for w in self.f.findChildren(art):
                self.assertTrue(w.accessibleName(), f"{art.__name__} ohne Namen")

    def test_alt_kuerzel_eindeutig(self):
        def kuerzel(texte):
            return [t[t.index("&") + 1].lower() for t in texte if "&" in t]

        immer = [self.f.reiter.tabText(i) for i in range(self.f.reiter.count())]
        immer += [self.f.hilfe_knopf.text(), self.f.zu_knopf.text()]
        for i in range(self.f.reiter.count()):
            self.f.reiter.setCurrentIndex(i)
            inhalt = self.f.reiter.currentWidget()
            texte = [w.text() for w in inhalt.findChildren(QAbstractButton)]
            texte += [w.text() for w in inhalt.findChildren(QLabel) if w.buddy()]
            alle = kuerzel(immer + texte)
            self.assertEqual(len(alle), len(set(alle)), alle)

    def test_f6_und_strg_tab(self):
        self.f.reiter.tabBar().setFocus()
        self.f.naechster_bereich()
        self.assertTrue(self.f.reiter.currentWidget().isAncestorOf(self.f.focusWidget()))
        self.f.naechster_bereich()
        self.assertIs(self.f.focusWidget(), self.f.hilfe_knopf)
        self.f.naechster_bereich()
        self.assertIs(self.f.focusWidget(), self.f.reiter.tabBar())
        QTest.keyClick(self.f.reiter.tabBar(), Qt.Key_Tab, Qt.ControlModifier)
        self.assertEqual(self.f.reiter.currentIndex(), 1)
        self.assertIs(self.f.focusWidget(), self.f.reiter.tabBar())

    def test_hilfe(self):
        hilfe = self.f.hilfe_fenster()
        self.assertIn("F6", hilfe.findChild(QListWidget).item(1).text())

    def test_kein_stil_im_code(self):
        quelle = Path(oberflaeche.__file__).read_text("utf-8")
        self.assertEqual(quelle.count("setStyleSheet"), 1)


class SteuerungTest(unittest.TestCase):
    @patch.object(steuerung.os.path, "exists", return_value=True)
    @patch.object(steuerung, "QProcess")
    def test_programmpfade(self, prozess, exists):
        steuerung.Steuerung().ausfuehren("status", lambda _: None)
        prozess.return_value.start.assert_called_once_with(
            "pkexec", ["/usr/local/libexec/ipwache-status"])
        steuerung.Steuerung().ausfuehren("aus", lambda _: None)
        prozess.return_value.start.assert_called_with(
            "pkexec", ["/usr/local/libexec/ipwache-helfer", "aus"])


    def test_ohne_helfer(self):
        antworten = []
        steuerung.Steuerung(helfer="/gibt/es/nicht").ausfuehren("status", antworten.append)
        self.assertIn("nicht installiert", antworten[0]["fehler"])

    def test_antworten_lesen(self):
        self.assertFalse(steuerung.antwort_lesen(126, b"")["ok"])
        self.assertFalse(steuerung.antwort_lesen(1, b"kaputt")["ok"])
        self.assertTrue(steuerung.antwort_lesen(0, b'{"ok": true}\n')["ok"])


if __name__ == "__main__":
    unittest.main()
