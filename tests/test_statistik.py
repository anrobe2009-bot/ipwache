import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from ipwache.statistik import Tagesstatistik


class StatistikTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pfad = Path(tmp.name) / "heute.json"
        self.tag = date(2026, 12, 25)
        self.zeit = int(datetime(2026, 12, 25, 12).timestamp()) * 1_000_000
        self.stat = self.neu()

    def neu(self):
        return Tagesstatistik(self.pfad, lambda: self.tag)

    def test_richtungen(self):
        for i, art in enumerate(("Eingehend", "Eingehend", "Ausgehend",
                                 "Weitergeleitet", "Ausgehendes Paket")):
            self.stat.buchen(self.zeit + i, art, "192.0.2.1")
        self.stat.buchen(self.zeit, "Weitergeleitet", "2001:db8::1")
        self.assertEqual(self.stat.zahlen(), (1, 2, 6))

    def test_neustart(self):
        for i in range(502):
            self.stat.buchen(self.zeit + i, "Eingehend", "192.0.2.1")
        neu = self.neu()
        for i in range(2, 503):
            neu.buchen(self.zeit + i, "Eingehend", "192.0.2.1")
        self.assertEqual(self.neu().zahlen(), (1, 0, 503))

    def test_mitternacht_und_altes_journal(self):
        self.stat.buchen(self.zeit, "Eingehend", "192.0.2.1")
        self.tag += timedelta(days=1)
        self.assertTrue(self.stat.tageswechsel())
        self.assertNotIn("192.0.2.1", self.pfad.read_text())
        self.stat.buchen(self.zeit, "Eingehend", "192.0.2.1")
        self.assertEqual(self.neu().zahlen(), (0, 0, 0))
        self.stat.buchen(self.zeit + 86400_000_000, "Ausgehend", "192.0.2.2")
        self.assertEqual(self.neu().zahlen(), (0, 1, 1))
        self.tag += timedelta(days=1)
        self.assertEqual(self.neu().zahlen(), (0, 0, 0))
