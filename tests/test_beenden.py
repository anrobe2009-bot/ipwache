"""Komplett beenden und neu starten, ohne Netz, Root und echte Prozesse."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import test_oberflaeche as basis
from ipwache import abschluss, oberflaeche

AUS = {"ok": True, "zustand": "aus", "rest": 0, "gesperrt": 0, "frei": []}


class BeendenTest(unittest.TestCase):
    setUp = basis.OberflaecheTest.setUp
    neu = basis.OberflaecheTest.neu

    def test_knoepfe_mit_namen(self):
        self.assertEqual(self.f.ende_knopf.accessibleName(), "Komplett beenden, Strg Q")
        self.assertEqual(self.f.neustart_knopf.accessibleName(),
                         "Neu starten, Strg Umschalt N")

    def test_rueckfrage_vorgabe_abbrechen(self):
        frage = self.f.beenden_frage()
        frage.show()
        self.assertTrue(frage.nein.isDefault())
        self.assertFalse(frage.ja.isDefault())
        self.assertIn("Schutz ist dann aus", frage.accessibleName())
        self.assertIn("Rechnerstart", frage.accessibleName())
        basis.QTest.keyClick(frage, basis.Qt.Key_Return)
        self.assertEqual(frage.result(), 0)
        self.assertEqual(self.st.befehle, [])

    def test_beenden_schaltet_aus_und_prueft_nach(self):
        with patch.object(abschluss, "programm_starten", return_value=True) as start, \
                patch.object(self.f, "_schluss") as schluss:
            self.f.komplett_beenden()
            self.assertEqual(self.st.befehle[-1][0], "aus")
            start.assert_not_called()
            self.st.fertig(AUS)
        start.assert_called_once_with("ipwache.abschluss", str(os.getpid()))
        schluss.assert_called_once()

    def test_abgelehnte_anmeldung_beendet_nicht(self):
        with patch.object(abschluss, "programm_starten") as start:
            self.f.komplett_beenden()
            self.st.fertig({"ok": False, "fehler": "Die Anmeldung wurde abgelehnt."})
        start.assert_not_called()
        self.assertFalse(self.f.endet)
        self.assertIn("Nicht beendet", self.f.meldung.text())

    def test_neustart_laesst_sperre(self):
        with patch.object(abschluss, "programm_starten", return_value=True) as start, \
                patch.object(self.f, "_schluss"):
            self.f.neu_starten()
        start.assert_called_once_with("ipwache", "--nach-neustart", str(os.getpid()))
        self.assertEqual(self.st.befehle, [])

    def test_neustart_meldet_schutz(self):
        self.f.neustart_melden()
        self.st.antworten("ein")
        self.assertIn("Schutz läuft wieder", self.f.meldung.text())


class AbschlussTest(unittest.TestCase):
    def test_nur_eigene_prozesse(self):
        with tempfile.TemporaryDirectory() as tmp:
            for nummer, teile in (
                    (11, ["python3", "-m", "ipwache", "--hintergrund"]),
                    (12, ["python3", "-I", "/usr/local/libexec/ipwache-status", "protokoll"]),
                    (13, ["bash", "-c", "pgrep -f 'python3 -m ipwache'"]),
                    (14, ["python3", "-m", "ipwache.abschluss", "11"])):
                ordner = Path(tmp) / str(nummer)
                ordner.mkdir()
                (ordner / "cmdline").write_text("\0".join(teile) + "\0")
            self.assertEqual(abschluss.eigene_prozesse(tmp), [11, 12])
            self.assertEqual(abschluss.eigene_prozesse(tmp, benutzer=-1), [12])

    def test_bericht(self):
        gut, satz = abschluss.bericht(AUS, [], True, "Autostart.")
        self.assertTrue(gut)
        self.assertIn("komplett beendet", satz)
        for antwort, reste, netz in (({**AUS, "zustand": "ein"}, [], True),
                                     (AUS, [5], True), (AUS, [], False),
                                     ({"ok": False, "fehler": "x"}, [], True)):
            self.assertFalse(abschluss.bericht(antwort, reste, netz, "")[0])

    def test_autostart(self):
        with tempfile.TemporaryDirectory() as tmp:
            datei = Path(tmp) / "a.desktop"
            self.assertIn("nicht wieder", abschluss.autostart_satz(datei))
            datei.write_text("[Desktop Entry]\n")
            self.assertIn("startet die IP-Wache wieder", abschluss.autostart_satz(datei))
            self.assertEqual(datei.read_text(), "[Desktop Entry]\n")

    def test_ergebnisfenster(self):
        starts = []
        fenster = abschluss.ergebnisfenster("Beendet.", lambda *a: starts.append(a) or True)
        knoepfe = fenster.findChildren(basis.QAbstractButton)
        self.assertEqual([k.accessibleName() for k in knoepfe], ["Wieder starten", "Schließen"])
        knoepfe[0].click()
        self.assertEqual(starts, [("ipwache",)])


if __name__ == "__main__":
    unittest.main()
