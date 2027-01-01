# IP-Wache

Die IP-Wache sperrt unter Linux Verbindungen zu Adressen, die auf öffentlichen
Sperrlisten als bösartig geführt werden. Dafür nutzt sie eine eigene
nftables-Tabelle `inet ipwache`. Andere Firewall-Regeln bleiben unberührt.

## Was sie tut

- Sperren auf Probe einschalten: ohne Bestätigung innerhalb von 60 Sekunden
  gehen sie von selbst wieder aus.
- Listen wählen, einzelne Adressen freigeben, Meldungen im Protokoll ansehen.
- Reiter „Zugriffe“: von außen blockierte Adressen als Zahlen, Diagramm und
  Textliste, auf Wunsch mit Land und Anbieter aus einer lokalen Datei.
- Bei ausgehenden Sperren nachfragen.

Die Oberfläche ist für Bedienung mit Tastatur und Screenreader angelegt. Wir
halten uns an die Vorgaben der DIN EN 301 549, soweit es uns möglich ist.
Die Bedienung mit Screenreader ist noch nicht vollständig geprüft.

## Installation

Entwickelt unter Zorin OS 18 (Basis Ubuntu 24.04).

    sudo apt install git nftables pkexec python3-pip libxcb-cursor0 iso-codes xdg-user-dirs
    python3 -m pip install --user --break-system-packages PySide6
    git clone https://github.com/anrobe2009-bot/ipwache.git
    cd ipwache
    pkexec env SUDO_USER="$(id -un)" sh "$PWD/system/installieren.sh"
    python3 -m ipwache

Die Installation schaltet noch nichts ein. Auf dem Schreibtisch liegt danach
der Starter „IP-Wache“. „Einschalten“ lädt fehlende Listen. Die Probe innerhalb
von 60 Sekunden bestätigen. Bei der Anmeldung startet die IP-Wache unsichtbar;
Schließen lässt die Überwachung weiterlaufen.

## Komplett beenden und neu starten

Beide Knöpfe stehen unten im Fenster.

- „Komplett beenden“ (Strg+Q) fragt nach, Vorgabe ist Abbrechen. Danach sind
  Fenster, Hintergrundprozesse und Sperre aus. Ein kleines Fenster meldet die
  Nachprüfung und bietet „Wieder starten“ an; die Sperre schaltest du dann mit
  „Einschalten“ wieder ein. Für die Netzprüfung wird eine Verbindung zu
  www.spamhaus.org aufgebaut. Nach dem nächsten Rechnerstart bleibt die Sperre
  aus; der Autostart wird nicht geändert.
- „Neu starten“ (Strg+Umschalt+N) startet das Programm neu. Eine eingeschaltete
  Sperre bleibt dabei ohne Lücke bestehen.

Für Tests lässt sich die laufende IP-Wache auch von der Befehlszeile steuern,
ohne Rückfrage: `python3 -m ipwache --steuern=status` (außerdem `neustart`,
`beenden`, `einschalten`, `bestaetigen`).

## Sofort abschalten

    sudo /usr/local/libexec/ipwache-helfer aus

Das gilt auch nach einem Neustart. Notfalls ohne Helfer, nur bis zum Neustart:
`sudo nft delete table inet ipwache`

## Deinstallation

Die Befehle der Reihe nach ausführen. Sie löschen auch Einstellungen,
Aufzeichnungen und geladene Listen.

    sudo /usr/local/libexec/ipwache-helfer aus
    pkill -u "$(id -un)" -f "python3 -m ipwache"
    sudo systemctl disable ipwache.service
    sudo rm -f /etc/systemd/system/ipwache.service /usr/share/polkit-1/actions/de.ipwache.helfer.policy
    sudo rm -f /usr/local/libexec/ipwache-helfer /usr/local/libexec/ipwache-status
    sudo rm -rf /usr/local/lib/ipwache /var/lib/ipwache
    sudo systemctl daemon-reload
    rm -f "$(xdg-user-dir DESKTOP)/ipwache.desktop" ~/.config/autostart/ipwache.desktop
    rm -rf ~/.config/ipwache ~/.local/share/ipwache ~/.local/state/ipwache

## Grenzen

- Gesperrt werden nur Adressen, die auf den gewählten Listen stehen. Das ist
  kein Virenschutz, kein Ersatz für eine Firewall und keine Zusage, dass der
  Rechner sicher ist.
- Private, lokale, Link-Local-, Multicast- und Loopback-Netze, Gateway und DNS
  werden nie gesperrt.
- Jede am Rechner angemeldete, aktive Person kann die Sperre und Freigaben
  ohne Passwort für den ganzen Rechner ändern. Inaktive und entfernte
  Sitzungen brauchen Administratorrechte.
- Freigeben lassen sich nur einzelne IP-Adressen.
- Bei hoher Last begrenzt nftables die Meldungen, die Sperren bleiben wirksam.
  Das Protokoll zeigt bis zu 500 Meldungen des laufenden Systemstarts.
- Alte Meldungen aus dem Systemjournal liest die IP-Wache nur für Benutzer in
  der Gruppe `adm`.
- Ein eigenes Programmsymbol liegt nicht bei.

## Daten und Lizenzen

Der Code steht unter der MIT-Lizenz, siehe [LICENSE](LICENSE). Listen und
Datenbank liegen nicht bei. Sie werden erst auf deinem Rechner vom Anbieter
geladen, höchstens einmal täglich bei den Listen. Es gelten die Bedingungen
der Anbieter.

- Spamhaus DROP, (c) The Spamhaus Project, Bedingungen:
  https://www.spamhaus.org/drop/terms/
- FireHOL Level 1 (standardmäßig aus), https://iplists.firehol.org/ –
  zusammengestellt aus Listen Dritter mit eigenen Bedingungen.
- Länderdatenbank von https://iptoasn.com/ (gemeinfrei), erst auf Knopfdruck.
  IP-Adressen werden dafür nicht versendet.
- Ländernamen aus dem Systempaket `iso-codes`.
- Die Oberfläche nutzt PySide6 (LGPL), getrennt installiert.

## Tests

Ohne Netz und ohne Root:

    python3 -m unittest

Der Test mit echtem `nft` läuft in einem abgeschotteten Netzraum und wird
übersprungen, wenn das System keinen erlaubt.
