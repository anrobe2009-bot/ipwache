"""Land und Anbieter nur aus einer lokalen Datei. Adressen verlassen den Rechner nie."""

import gettext
import gzip
import ipaddress
import json
import logging
import os
import urllib.request
from bisect import bisect_left
from pathlib import Path

log = logging.getLogger(__name__)

# Gemeinfreie Datenbank; geladen wird immer die ganze Datei.
URL = "https://iptoasn.com/data/ip2asn-combined.tsv.gz"
DATEI = "ip2asn-combined.tsv.gz"
GROESSTE_DATEI = 60 * 1024 * 1024
MINDEST_ZEILEN = 100_000
ISO = Path("/usr/share/iso-codes/json/iso_3166-1.json")


def suchen(pfad, adressen):
    """{Adresse: (Ländercode, Anbieter)}; Unbekanntes bleibt leer."""
    ergebnis = {a: ("", "") for a in adressen}
    gesucht = {4: [], 6: []}
    for text in adressen:
        adresse = ipaddress.ip_address(text)
        gesucht[adresse.version].append((int(adresse), text))
    for liste in gesucht.values():
        liste.sort()
    werte = {v: [zahl for zahl, _ in liste] for v, liste in gesucht.items()}
    with gzip.open(pfad, "rt", encoding="utf-8", errors="replace") as datei:
        for zeile in datei:
            teile = zeile.rstrip("\n").split("\t")
            if len(teile) != 5 or teile[2] == "0":
                continue
            version = 6 if ":" in teile[0] else 4
            if not werte[version]:
                continue
            i = bisect_left(werte[version], int(ipaddress.ip_address(teile[0])))
            if i == len(werte[version]):
                continue
            ende = int(ipaddress.ip_address(teile[1]))
            while i < len(werte[version]) and werte[version][i] <= ende:
                land = "" if teile[3] == "None" else teile[3]
                ergebnis[gesucht[version][i][1]] = (land, teile[4])
                i += 1
    return ergebnis


def holen():
    anfrage = urllib.request.Request(URL, headers={"User-Agent": "ipwache"})
    with urllib.request.urlopen(anfrage, timeout=60) as antwort:
        if not antwort.geturl().startswith("https://"):
            raise OSError("Unverschlüsselte Weiterleitung abgelehnt")
        return antwort.read(GROESSTE_DATEI + 1)


def laden(pfad, holen=holen, mindestens=MINDEST_ZEILEN):
    """Lädt und prüft die Datenbank. Liefert einen Satz für die Anzeige."""
    try:
        daten = holen()
        if len(daten) > GROESSTE_DATEI:
            raise ValueError("Datei ist zu groß")
        zeilen = gzip.decompress(daten).decode("utf-8", errors="replace").splitlines()
        if len(zeilen) < mindestens or len(zeilen[0].split("\t")) != 5:
            raise ValueError("Datei hat nicht die erwartete Form")
        pfad.parent.mkdir(parents=True, exist_ok=True)
        neu = pfad.with_name(pfad.name + ".neu")
        neu.write_bytes(daten)
        os.replace(neu, pfad)
    except (OSError, ValueError, EOFError) as fehler:
        log.error("Länderdatenbank nicht geladen: %s", fehler)
        return f"Länderdatenbank nicht geladen. {fehler}"
    return "Länderdatenbank geladen."


def _laendernamen():
    try:
        laender = json.loads(ISO.read_text("utf-8"))["3166-1"]
        deutsch = gettext.translation("iso_3166-1", languages=["de"], fallback=True)
        return {x["alpha_2"]: deutsch.gettext(x.get("common_name", x["name"])) for x in laender}
    except (OSError, ValueError, KeyError) as fehler:
        log.warning("Ländernamen fehlen: %s", fehler)
        return {}


NAMEN = _laendernamen()


def beschreiben(land, anbieter):
    return f"{NAMEN.get(land, land) or 'Land unbekannt'}, {anbieter or 'Anbieter unbekannt'}"
