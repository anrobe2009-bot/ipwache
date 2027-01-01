"""Aufzeichnung, Diagramm, große Zahlen und Länderdatenbank. Ohne Netz und Root."""

import gzip
import logging
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication  # noqa: E402

from ipwache import geo, zugriffe, zugriffsseite  # noqa: E402

logging.disable(logging.CRITICAL)
app = QApplication.instance() or QApplication([])

DATENBANK = ("1.0.0.0\t1.0.0.255\t13335\tUS\tBeispielnetz\n"
             "5.0.0.0\t5.0.0.255\t0\tNone\tNot routed\n"
             "9.0.0.0\t9.255.255.255\t3\tDE\tTestanbieter\n"
             "2001:db8::\t2001:db8::ffff\t4\tNL\tSechsernetz\n")


def jetzt():
    return time.time_ns() // 1000


class ZugriffeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ordner = Path(tmp.name)
        self.pfad = self.ordner / "zugriffe.json"

    def test_jede_adresse_einmal_und_ueber_neustart(self):
        daten = zugriffe.Zugriffe(self.pfad)
        alt = jetzt() - 3 * 86_400_000_000
        daten.uebernehmen([(alt, "9.1.1.1"), (alt + 1, "9.2.2.2")], jetzt())
        daten.buchen(jetzt(), "9.1.1.1")
        daten.speichern()
        neu = zugriffe.Zugriffe(self.pfad)
        self.assertEqual(neu.zahlen(), (1, 2))
        self.assertFalse(neu.buchen(alt, "9.1.1.1"))
        self.assertEqual(neu.seit, alt)
        self.assertIn(f"{zugriffe.tag_von(alt):%d.%m.%Y}", neu.seit_text())

    def test_gesamtzahl_ueberlebt_kuerzung(self):
        with patch.object(zugriffe, "MEISTE_ZUGRIFFE", 10):
            daten = zugriffe.Zugriffe(self.pfad)
            for i in range(30):
                daten.buchen(1000 + i, f"9.0.0.{i}")
        self.assertLessEqual(len(daten.versuche), 11)
        self.assertEqual(daten.zahlen()[1], 30)

    def test_defekte_datei_bleibt_erhalten(self):
        self.pfad.write_text("kaputt")
        self.assertTrue(zugriffe.Zugriffe(self.pfad).ladefehler)
        self.assertEqual((self.ordner / "zugriffe.json.defekt").read_text(), "kaputt")

    def test_journal_nur_von_aussen(self):
        zeilen = "\n".join(
            '{"MESSAGE":"IPWACHE:%s SRC=9.1.1.1 DST=9.2.2.2 ","__REALTIME_TIMESTAMP":"7000000"}'
            % art for art in "EAWR")
        with patch.object(zugriffe.subprocess, "run") as lauf:
            lauf.return_value.returncode, lauf.return_value.stdout = 0, zeilen
            self.assertEqual(zugriffe.journal_lesen(5_000_000), [(7_000_000, "9.1.1.1")])
        self.assertIn("--boot=all", lauf.call_args.args[0])
        self.assertIn("--since=@5", lauf.call_args.args[0])

    def test_einteilen(self):
        mittag = datetime(2026, 12, 31, 12, 30).timestamp()
        versuche = {(int((mittag - s) * 1e6), "9.1.1.1") for s in (0, 60, 7200, 90_000)}
        faecher = zugriffe.einteilen(versuche, 24, mittag)
        self.assertEqual(len(faecher), 24)
        self.assertEqual(sum(n for _, n in faecher), 3)
        self.assertEqual(faecher[-1][1], 2)
        self.assertEqual(sum(n for _, n in zugriffe.einteilen(versuche, None, mittag)), 4)
        self.assertEqual(len(zugriffe.einteilen(set(), 7 * 24, mittag)), 28)

    def test_herkunft_lokal(self):
        pfad = self.ordner / geo.DATEI
        satz = geo.laden(pfad, lambda: gzip.compress(DATENBANK.encode()), mindestens=1)
        self.assertEqual(satz, "Länderdatenbank geladen.")
        funde = geo.suchen(pfad, ["9.1.1.1", "5.0.0.1", "2001:db8::1", "1.0.0.7", "200.0.0.1"])
        self.assertEqual(funde["9.1.1.1"], ("DE", "Testanbieter"))
        self.assertEqual(funde["1.0.0.7"], ("US", "Beispielnetz"))
        self.assertEqual(funde["2001:db8::1"], ("NL", "Sechsernetz"))
        self.assertEqual(funde["5.0.0.1"], ("", ""))
        self.assertEqual(funde["200.0.0.1"], ("", ""))
        self.assertIn("nicht geladen", geo.laden(pfad, lambda: b"<html>", mindestens=1))
        self.assertEqual(geo.suchen(pfad, ["9.1.1.1"])["9.1.1.1"][0], "DE")

    def test_seite_zahlen_diagramm_und_text(self):
        meldungen = []
        seite = zugriffsseite.Zugriffsseite(self.ordner, self.ordner, meldungen.append,
                                            im_hintergrund=False)
        self.addCleanup(seite.close)
        (self.ordner / geo.DATEI).write_bytes(gzip.compress(DATENBANK.encode()))
        alt = jetzt() - 3 * 86_400_000_000
        seite.einlesen(lambda seit: [(alt, "9.1.1.1"), (jetzt(), "9.2.2.2")])
        self.assertEqual(seite.heute_zahl.text(), "1")
        self.assertEqual(seite.gesamt_zahl.accessibleName(),
                         "Insgesamt blockierte IP-Adressen: 2")
        self.assertIn("Gezählt ab", seite.seit.text())
        self.assertEqual(sum(n for _, n in seite.diagramm.faecher), 1)
        self.assertIn("1 Versuche", seite.diagramm.accessibleDescription())
        seite.zeitraum.setCurrentIndex(3)
        self.assertEqual(seite.liste.count(), 2)
        self.assertIn("9.2.2.2", seite.liste.item(0).text())
        self.assertIn("Testanbieter", seite.liste.item(0).text())
        seite.resize(400, 600)
        self.assertFalse(seite.grab().isNull())
        self.assertFalse(meldungen)


if __name__ == "__main__":
    unittest.main()
