#!/bin/sh
# Von Hand ausführen: pkexec env SUDO_USER="$(id -un)" sh "$PWD/system/installieren.sh"  (schaltet noch nichts ein)
set -eu
quelle=$(cd "$(dirname "$0")/.." && pwd)
install -d -m 755 /usr/local/lib/ipwache/ipwache /usr/local/libexec
install -m 644 "$quelle"/ipwache/*.py "$quelle"/ipwache/stil.qss /usr/local/lib/ipwache/ipwache/
install -m 755 "$quelle"/system/ipwache-helfer /usr/local/libexec/ipwache-helfer
install -m 755 "$quelle"/system/ipwache-status /usr/local/libexec/ipwache-status
install -m 644 "$quelle"/system/de.ipwache.helfer.policy /usr/share/polkit-1/actions/
install -m 644 "$quelle"/system/ipwache.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable ipwache.service
# Nur mit Benutzerrechten in den persönlichen Schreibtisch schreiben.
benutzer=${SUDO_USER:?Benutzername fehlt}
heim=$(getent passwd "$benutzer" | cut -d: -f6)
test -n "$heim" && test "$(id -u "$benutzer")" != 0 || exit 1
runuser -u "$benutzer" -- env HOME="$heim" XDG_CONFIG_HOME="$heim/.config" sh -eu -c '
    cd "$HOME"
    ziel=$(xdg-user-dir DESKTOP)
    if [ -z "$ziel" ] || [ "$ziel" = "$HOME" ]; then
        echo "Kein Schreibtisch eingerichtet." >&2
        exit 1
    fi
    mkdir -p "$ziel"
    starter="$ziel/ipwache.desktop"
    neu=$(mktemp "$ziel/.ipwache.XXXXXXXX")
    while IFS= read -r zeile; do
        case "$zeile" in
            Icon=*) echo "Icon=$HOME/.local/share/icons/ipwache.svg" ;;
            *) echo "$zeile" ;;
        esac
    done > "$neu"
    chmod 755 "$neu"
    mv -fT "$neu" "$starter"
    rm -f -- "$ziel/IP-Wache.desktop"
    auto="$HOME/.config/autostart"
    mkdir -p "$auto"
    neu=$(mktemp "$auto/.ipwache.XXXXXXXX")
    sed "/^Exec=/s/$/ --hintergrund/" "$starter" > "$neu"
    chmod 644 "$neu"
    mv -fT "$neu" "$auto/ipwache.desktop"
    export XDG_RUNTIME_DIR="/run/user/$(id -u)"
    export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
    gio set "$starter" metadata::trusted true || echo "Bitte dem Starter auf dem Schreibtisch vertrauen."
' < "$quelle/system/ipwache.desktop"
echo "Installiert. Start über den Schreibtisch oder im Projektordner mit python3 -m ipwache"
