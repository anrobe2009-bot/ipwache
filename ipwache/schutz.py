"""Schutz vor Aussperren: diese Netze verlassen jede Liste."""

import ipaddress
import logging

log = logging.getLogger(__name__)

GESCHUETZT = (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "::ffff:0:0/96", "fc00::/7", "fe80::/10", "ff00::/8",
)

ROUTEN4 = "/proc/net/route"
ROUTEN6 = "/proc/net/ipv6_route"
# Die zweite Datei nennt die echten Server hinter dem lokalen Stub von systemd.
RESOLV = ("/etc/resolv.conf", "/run/systemd/resolve/resolv.conf")


def _zusammenfassen(bereiche):
    ergebnis = []
    for anfang, ende in sorted(bereiche):
        if ergebnis and anfang <= ergebnis[-1][1] + 1:
            ergebnis[-1][1] = max(ergebnis[-1][1], ende)
        else:
            ergebnis.append([anfang, ende])
    return ergebnis


def _abziehen(bereiche, schutz):
    for anfang, ende in bereiche:
        for s_anfang, s_ende in schutz:
            if s_ende < anfang or s_anfang > ende:
                continue
            if s_anfang > anfang:
                yield anfang, s_anfang - 1
            anfang = s_ende + 1
        if anfang <= ende:
            yield anfang, ende


def bereinigen(netze, zusaetzlich=()):
    """Liefert (v4, v6): überschneidungsfreie Netze ohne alles Geschützte."""
    sperren = [ipaddress.ip_network(n, strict=False) for n in netze]
    schutz = [ipaddress.ip_network(n, strict=False) for n in (*GESCHUETZT, *zusaetzlich)]
    ergebnis = []
    for version, art in ((4, ipaddress.IPv4Address), (6, ipaddress.IPv6Address)):
        def bereiche(liste):
            return _zusammenfassen(
                (int(n.network_address), int(n.broadcast_address))
                for n in liste if n.version == version)

        rest = _abziehen(bereiche(sperren), bereiche(schutz))
        ergebnis.append([
            netz for anfang, ende in rest
            for netz in ipaddress.summarize_address_range(art(anfang), art(ende))])
    return tuple(ergebnis)


def _lesen(pfad):
    try:
        with open(pfad, encoding="ascii", errors="replace") as datei:
            return datei.read().splitlines()
    except OSError as fehler:
        log.warning("Nicht lesbar: %s (%s)", pfad, fehler)
        return []


def system_adressen(routen4=ROUTEN4, routen6=ROUTEN6, resolv=RESOLV):
    """Gateway- und DNS-Adressen dieses Rechners als Texte."""
    funde = set()
    for zeile in _lesen(routen4)[1:]:
        felder = zeile.split()
        if len(felder) > 2 and int(felder[2], 16):
            roh = int(felder[2], 16).to_bytes(4, "little")
            funde.add(str(ipaddress.IPv4Address(roh)))
    for zeile in _lesen(routen6):
        felder = zeile.split()
        if len(felder) > 4 and int(felder[4], 16):
            funde.add(str(ipaddress.IPv6Address(int(felder[4], 16))))
    for pfad in resolv:
        for zeile in _lesen(pfad):
            felder = zeile.split()
            if len(felder) > 1 and felder[0] == "nameserver":
                try:
                    funde.add(str(ipaddress.ip_address(felder[1].split("%")[0])))
                except ValueError:
                    log.warning("Unbekannter DNS-Eintrag in %s", pfad)
    return sorted(funde)
