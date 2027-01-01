"""Listen, Schutzregeln, Regel-Erzeugung und Helfer. Ohne Netz und ohne Root."""

import ipaddress
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import unittest
import time
import xml.etree.ElementTree as ET
import runpy
from unittest.mock import patch
from pathlib import Path

from ipwache import protokoll, helfer, listen, regeln, schutz

logging.disable(logging.CRITICAL)
DROP = listen.LISTEN[0]
NETSET = listen.LISTEN[2]


def drop_text(anzahl=120, angaben=True, records=None):
    zeilen = [json.dumps({"cidr": f"9.{i}.0.0/16"}) for i in range(anzahl)]
    if angaben:
        zeilen.append(json.dumps({"type": "metadata", "records": anzahl if records is None
                                  else records, "copyright": "(c) Test", "terms": "Bedingungen"}))
    return "\n".join(zeilen)


class ListenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.zeit, self.antwort, self.abrufe = 1_000_000.0, drop_text(), 0

        def holen(url):
            self.abrufe += 1
            if isinstance(self.antwort, Exception):
                raise self.antwort
            return self.antwort

        self.speicher = listen.Speicher(self.tmp.name, holen, lambda: self.zeit)

    def test_drop_lesen(self):
        netze, hinweis = listen.einlesen(DROP, drop_text())
        self.assertEqual(len(netze), 120)
        self.assertIn("(c) Test", hinweis)

    def test_netset_lesen(self):
        inhalt = "# Kopf\n\n0.0.0.0/1\n" + "\n".join(f"9.0.{i}.1" for i in range(100))
        netze, _ = listen.einlesen(NETSET, inhalt)
        self.assertEqual(len(netze), 100)
        self.assertNotIn("0.0.0.0/1", netze)

    def test_fehlerhaftes_wird_verworfen(self):
        for inhalt in ("", "<html>Fehler</html>", drop_text(angaben=False),
                       drop_text(records=500), drop_text(3), drop_text() + "\nMüll"):
            with self.subTest(inhalt[-30:]), self.assertRaises(listen.ListenFehler):
                listen.einlesen(DROP, inhalt)

    def test_hoechstens_einmal_taeglich(self):
        self.speicher.aktualisieren(DROP)
        self.zeit += listen.TAG - 60
        meldung = self.speicher.aktualisieren(DROP)
        zeit = time.strftime("%H:%M", time.localtime(1_000_000))
        self.assertIn(f"Liste ist aktuell, 120 Einträge, Stand {zeit} Uhr", meldung)
        self.assertNotIn("nicht geladen", meldung)
        self.assertEqual(self.abrufe, 1)
        self.zeit += 120
        self.speicher.aktualisieren(DROP)
        self.assertEqual(self.abrufe, 2)

    def test_schlechter_download_behaelt_letzte_gute_liste(self):
        self.speicher.aktualisieren(DROP)
        gut = self.speicher.netze(DROP)
        for schlecht in ("", OSError("kein Netz"), drop_text(3)):
            self.zeit += listen.TAG + 1
            self.antwort = schlecht
            self.assertIn("fehlgeschlagen", self.speicher.aktualisieren(DROP))
            self.assertEqual(self.speicher.netze(DROP), gut)

    def test_nach_fehler_erst_spaeter_wieder(self):
        self.antwort = OSError("kein Netz")
        for _ in range(2):
            meldung = self.speicher.aktualisieren(DROP)
            self.assertIn("nicht geladen", meldung)
            self.assertIn("kein Netz", meldung)
        self.assertEqual(self.abrufe, 1)

    def test_fehlende_datei_trotz_erfolgszeit(self):
        self.speicher.aktualisieren(DROP)
        (Path(self.tmp.name) / "drop_v4.txt").unlink()
        self.assertIn("Liste ist aktuell", self.speicher.aktualisieren(DROP))
        self.assertEqual(self.abrufe, 2)

    def test_alte_liste_bei_wartezeit(self):
        self.speicher.aktualisieren(DROP)
        self.zeit += listen.TAG
        self.antwort = OSError("kein Netz")
        self.speicher.aktualisieren(DROP)
        meldung = self.speicher.aktualisieren(DROP)
        self.assertIn("Bisherige Liste bleibt", meldung)
        self.assertNotIn("nicht geladen", meldung)
        self.assertEqual(self.abrufe, 2)


class RechteTest(unittest.TestCase):
    system = Path(__file__).resolve().parents[1] / "system"

    def test_getrennte_pfade(self):
        xml = ET.parse(self.system / "de.ipwache.helfer.policy")
        for name, datei, recht in (("status", "ipwache-status", "yes"),
                                   ("aendern", "ipwache-helfer", "yes")):
            aktion = xml.find(f"action[@id='de.ipwache.helfer.{name}']")
            self.assertEqual(aktion.findtext("defaults/allow_active"), recht)
            for art in ("any", "inactive"):
                self.assertEqual(aktion.findtext("defaults/allow_" + art), "auth_admin")
            self.assertEqual([a.text for a in aktion.findall("annotate")],
                             ["/usr/local/libexec/" + datei])
            self.assertIn("/usr/local/libexec/" + datei,
                          (self.system / "installieren.sh").read_text())

    def test_protokoll_nur_lesen(self):
        pfad = str(self.system / "ipwache-status")
        with patch.object(sys, "path", sys.path.copy()), patch.object(sys, "argv", [pfad, "protokoll"]), \
                patch.object(helfer, "Helfer") as klasse, patch.object(protokoll, "folgen") as folgen:
            with self.assertRaises(SystemExit) as ende:
                runpy.run_path(pfad)
            self.assertEqual(ende.exception.code, 0)
            sys.argv.append("/tmp")
            with self.assertRaises(SystemExit) as ende:
                runpy.run_path(pfad)
            self.assertEqual(ende.exception.code, 2)
            folgen.assert_called_once_with()
            klasse.assert_not_called()

    def test_statusprogramm_nur_lesen(self):
        pfad = str(self.system / "ipwache-status")
        self.assertTrue(Path(pfad).read_text().startswith("#!/usr/bin/python3 -I\n"))
        with patch.object(sys, "path", sys.path.copy()), patch.object(sys, "argv", [pfad]), \
                patch.object(helfer, "Helfer") as klasse, patch("builtins.print"):
            klasse.return_value.status.return_value = {"ok": True}
            runpy.run_path(pfad)
            klasse.return_value.status.assert_called_once_with()
            sys.argv.append("aus")
            with self.assertRaises(SystemExit) as ende:
                runpy.run_path(pfad)
            self.assertEqual(ende.exception.code, 2)
            klasse.assert_called_once_with()
            klasse.return_value.ausfuehren.assert_not_called()


class SchutzTest(unittest.TestCase):
    def liegt_in(self, adresse, netze):
        a = ipaddress.ip_address(adresse)
        return any(a in n for n in netze if n.version == a.version)

    def test_geschuetzte_netze_verschwinden(self):
        sperr4, sperr6 = schutz.bereinigen(["0.0.0.0/0", "::/0"])
        for adresse in ("10.1.2.3", "172.31.0.1", "192.168.178.1", "127.0.0.53", "169.254.1.1",
                        "224.0.0.251", "255.255.255.255", "100.64.0.1"):
            self.assertFalse(self.liegt_in(adresse, sperr4), adresse)
        for adresse in ("::1", "fe80::1", "fd00::1", "ff02::fb", "::ffff:192.168.0.1"):
            self.assertFalse(self.liegt_in(adresse, sperr6), adresse)
        self.assertTrue(self.liegt_in("8.8.8.8", sperr4))
        self.assertTrue(self.liegt_in("2001:db8::1", sperr6))

    def test_gateway_und_dns_ausgenommen(self):
        sperr4, _ = schutz.bereinigen(["9.9.9.0/24"], ["9.9.9.9"])
        self.assertFalse(self.liegt_in("9.9.9.9", sperr4))
        self.assertTrue(self.liegt_in("9.9.9.8", sperr4))
        self.assertTrue(self.liegt_in("9.9.9.10", sperr4))

    def test_ueberschneidungen_zusammengefasst(self):
        sperr4, _ = schutz.bereinigen(["9.0.0.0/8", "9.1.0.0/16", "9.0.0.0/8"])
        self.assertEqual([str(n) for n in sperr4], ["9.0.0.0/8"])

    def test_system_adressen(self):
        with tempfile.TemporaryDirectory() as tmp:
            r4, r6, dns = (Path(tmp) / n for n in ("r4", "r6", "dns"))
            r4.write_text("Kopf\neth0 00000000 01B2A8C0 0003\n")
            null = "0" * 32
            r6.write_text(f"{null} 00 {null} 00 fe80{'0' * 27}1 1 0 0 3 eth0\n")
            dns.write_text("# x\nnameserver 9.9.9.9\nnameserver fe80::2%eth0\nnameserver kaputt\n")
            self.assertEqual(schutz.system_adressen(r4, r6, [dns, Path(tmp) / "fehlt"]),
                             ["192.168.178.1", "9.9.9.9", "fe80::1", "fe80::2"])


class RegelTest(unittest.TestCase):
    def setUp(self):
        self.netze = schutz.bereinigen(["9.0.0.0/8", "2001:db8::/32"])

    def test_nur_eigene_tabelle(self):
        skript = regeln.erzeugen(*self.netze)
        self.assertNotIn("flush", skript)
        for zeile in skript.splitlines():
            if zeile.startswith(("table", "delete", "add")):
                self.assertIn("inet ipwache", zeile)

    def test_probe_verfaellt_und_bestaetigt_nicht(self):
        self.assertIn("9.0.0.0/8 timeout 60s", regeln.erzeugen(*self.netze, dauer=60))
        self.assertNotIn("timeout", regeln.erzeugen(*self.netze))

    def test_freigabe_vor_sperre(self):
        skript = regeln.erzeugen(*self.netze, frei=["9.1.1.1/32"])
        self.assertLess(skript.index("daddr @frei4 accept"), skript.index("daddr @sperr4"))
        self.assertIn("elements = { 9.1.1.1/32 }", skript)

    @unittest.skipUnless(shutil.which("unshare") and Path(helfer.NFT).exists(), "kein nft")
    def test_echtes_nft_im_abgeschotteten_netzraum(self):
        hof = ["unshare", "-rn"]
        if subprocess.run([*hof, helfer.NFT, "list", "tables"], capture_output=True).returncode:
            self.skipTest("kein abgeschotteter Netzraum erlaubt")
        for dauer in (60, None):
            skript = regeln.erzeugen(*self.netze, frei=["9.1.1.1", "9.1.0.0/16"], dauer=dauer)
            ergebnis = subprocess.run([*hof, helfer.NFT, "-f", "-"], input=skript + skript,
                                      text=True, capture_output=True)
            self.assertEqual(ergebnis.returncode, 0, ergebnis.stderr)


class FalschesNft:
    def __init__(self):
        self.skript, self.kaputt = None, False

    def __call__(self, argumente, eingabe=None):
        if argumente[0] == "-f":
            if self.kaputt:
                return subprocess.CompletedProcess(argumente, 1, "", "Fehler")
            self.skript = None if eingabe == regeln.ENTFERNEN else eingabe
            return subprocess.CompletedProcess(argumente, 0, "", "")
        if self.skript is None:
            return subprocess.CompletedProcess(argumente, 1, "", "fehlt")
        aus = json.dumps({"nftables": [{"counter": {"name": "gesperrt", "packets": 7}}]})
        return subprocess.CompletedProcess(argumente, 0, aus, "")


class HelferTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.zeit, self.nft = 100.0, FalschesNft()
        self.h = helfer.Helfer(tmp.name, self.nft, lambda: self.zeit, lambda: ["9.9.9.9"])

    def tun(self, *argumente, netze=("9.0.0.0/8",)):
        return self.h.ausfuehren(list(argumente), lambda: json.dumps({"netze": list(netze)}))

    def test_probe_ohne_bestaetigung(self):
        self.assertEqual(self.tun("ein")["zustand"], "probe")
        self.assertIn("timeout 60s", self.nft.skript)
        self.zeit += 61
        self.assertEqual(self.tun("status")["zustand"], "aus")
        with self.assertRaises(helfer.HelferFehler):
            self.tun("bestaetigen")

    def test_bestaetigt_und_nach_neustart_an(self):
        self.tun("ein")
        antwort = self.tun("bestaetigen")
        self.assertEqual((antwort["zustand"], antwort["gesperrt"]), ("ein", 7))
        self.assertNotIn("timeout", self.nft.skript)
        self.nft.skript = None
        self.assertEqual(self.tun("boot")["zustand"], "ein")

    def test_unbestaetigt_nach_neustart_aus(self):
        self.tun("ein")
        self.nft.skript = None
        self.assertEqual(self.tun("boot")["zustand"], "aus")
        self.assertIsNone(self.nft.skript)

    def test_aus_bleibt_aus(self):
        self.tun("ein")
        self.tun("bestaetigen")
        self.assertEqual(self.tun("aus")["zustand"], "aus")
        self.tun("boot")
        self.assertIsNone(self.nft.skript)

    def test_anwenden_verlaengert_probe_nicht(self):
        self.tun("ein")
        self.zeit += 20
        self.tun("anwenden")
        self.assertIn("timeout 40s", self.nft.skript)

    def test_anwenden_im_aus_setzt_keine_regeln(self):
        self.tun("anwenden")
        self.assertIsNone(self.nft.skript)

    def test_schutz_auch_im_helfer(self):
        self.tun("ein", netze=["192.168.0.0/16", "9.9.9.0/24"])
        self.assertNotIn("9.9.9.9 ", self.nft.skript)
        self.assertNotIn("9.9.9.9/32", self.nft.skript)
        self.assertNotIn("192.168.0.0/16 timeout", self.nft.skript)

    def test_freigeben_und_entziehen(self):
        self.assertEqual(self.tun("freigeben", "9.1.1.1")["frei"], ["9.1.1.1/32"])
        self.assertEqual(self.tun("entziehen", "9.1.1.1/32")["frei"], [])

    def test_unsinn_wird_abgelehnt(self):
        for argumente in (["rm"], [], ["ein", "x"], ["freigeben", "0.0.0.0/0"],
                          ["freigeben", "a; flush ruleset"]):
            with self.subTest(argumente), self.assertRaises(helfer.HelferFehler):
                self.tun(*argumente)
        for netze in (["9.0.0.0/8 } ; flush ruleset"], [5], [], ["10.0.0.0/8"]):
            with self.subTest(netze), self.assertRaises(helfer.HelferFehler):
                self.tun("ein", netze=netze)
        self.assertIsNone(self.nft.skript)

    def test_abgelehnte_regeln_aendern_nichts(self):
        self.nft.kaputt = True
        with self.assertRaises(helfer.HelferFehler):
            self.tun("ein")
        self.assertEqual(self.h.laden()["netze"], [])


class DateienTest(unittest.TestCase):
    def test_helfer_startet_nur_aus_rootordner(self):
        wurzel = Path(__file__).parent.parent
        inhalt = (wurzel / "system" / "ipwache-helfer").read_text()
        self.assertTrue(inhalt.startswith("#!/usr/bin/python3 -I\n"))
        self.assertIn('"/usr/local/lib/ipwache"', inhalt)

    def test_helfer_braucht_kein_qt(self):
        pruefung = "import sys, ipwache.helfer; sys.exit('PySide6' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", pruefung],
                                        cwd=Path(__file__).parent.parent).returncode, 0)


class ProtokollTest(unittest.TestCase):
    def test_nur_eigene_kennung_und_richtige_adresse(self):
        def lesen(meldung):
            return protokoll.eintrag(json.dumps({"MESSAGE": meldung, "__REALTIME_TIMESTAMP": "42"}))

        paket = " IN= OUT=eth0 SRC=9.1.1.1 DST=2001:0db8::1 LEN=60"
        self.assertEqual(lesen("IPWACHE:A" + paket), [42, "Ausgehend", "2001:db8::1"])
        self.assertEqual(lesen("IPWACHE:E" + paket), [42, "Eingehend", "9.1.1.1"])
        self.assertEqual(lesen("IPWACHE:W" + paket), [42, "Weitergeleitet", "2001:db8::1"])
        for falsch in ("fremd IPWACHE:A", "IPWACHE:X", "IPWACHE:AA", "ANDERES:A"):
            self.assertIsNone(lesen(falsch + paket))
        self.assertIsNone(lesen("IPWACHE:A DST=9.9.9.999"))
        self.assertIsNone(protokoll.eintrag("kaputt"))

    def test_limit_nur_vor_log(self):
        skript = regeln.erzeugen(*schutz.bereinigen(["9.0.0.0/8", "2001:db8::/32"]))
        zeilen = skript.splitlines()
        self.assertEqual(skript.count('log prefix "IPWACHE:'), 10)
        self.assertEqual(skript.count("ct state new ct direction original limit rate"), 2)
        self.assertEqual(skript.count('log prefix "IPWACHE:A '), 2)
        for i, zeile in enumerate(zeilen):
            if "log prefix" in zeile:
                regel, _ = zeile.split(" limit rate ")
                regel = regel.split(" ct state")[0]
                sperre = next(z for z in zeilen[i+1:] if "log prefix" not in z)
                self.assertIn(sperre, [regel + " counter name gesperrt " + ende
                                       for ende in ("drop", "reject")])

    def test_nur_einzeladressen(self):
        self.assertEqual(helfer.freigabe_pruefen("2001:db8::1"), "2001:db8::1/128")
        for text in ("9.0.0.0/31", "2001:db8::/127", "fe80::1%text", "/tmp", "9.1.1.1 extra"):
            with self.assertRaises(helfer.HelferFehler):
                helfer.freigabe_pruefen(text)

    def test_starter_in_testordner(self):
        system = Path(__file__).resolve().parents[1] / "system"
        skript = (system / "installieren.sh").read_text()
        self.assertIn('env HOME="$heim"', skript)
        teil = skript.split("sh -eu -c '", 1)[1].split("' <", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            heim = Path(tmp) / "Test mit Leerzeichen"
            ziel = heim / "Schreibtisch"
            ziel.mkdir(parents=True)
            alt = ziel / "IP-Wache.desktop"
            alt.touch()
            for name, befehl in (("xdg-user-dir", 'echo "$HOME/Schreibtisch"'),
                                 ("gio", "true"), ("id", "echo 123")):
                datei = heim / name
                datei.write_text("#!/bin/sh\n" + befehl + "\n")
                datei.chmod(0o700)
            subprocess.run(["sh", "-eu", "-c", teil],
                           input=(system / "ipwache.desktop").read_text(), text=True,
                           env={"HOME": str(heim), "PATH": f"{heim}:/usr/bin:/bin"}, check=True)
            self.assertFalse(alt.exists())
            starter = (ziel / "ipwache.desktop").read_text()
            self.assertIn(f"Icon={heim}/.local/share/icons/ipwache.svg", starter)
            self.assertNotIn("--hintergrund", starter)
            auto = (heim / ".config/autostart/ipwache.desktop").read_text()
            self.assertIn("Exec=/usr/bin/python3 -m ipwache --hintergrund", auto)


if __name__ == "__main__":
    unittest.main()
