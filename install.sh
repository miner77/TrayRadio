#!/usr/bin/env bash
# Install (or uninstall) TrayRadio for the current user.
#
#   ./install.sh                 -> install to ~/.local/share/tray-radio
#   ./install.sh --autostart     -> also register for session autostart
#   ./install.sh --prefix DIR    -> install somewhere else
#   ./install.sh --uninstall     -> remove everything this script installed
#
# Station lists already present in the target directory are never overwritten.

set -euo pipefail

PREFIX="${PREFIX:-$HOME/.local/share/tray-radio}"
APPS_DIR="${APPS_DIR:-$HOME/.local/share/applications}"
AUTOSTART_DIR="${AUTOSTART_DIR:-$HOME/.config/autostart}"
ICON_DIR="${ICON_DIR:-$HOME/.local/share/icons/hicolor/scalable/apps}"
DO_AUTOSTART=0
UNINSTALL=0

usage() {
    sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --prefix)
            PREFIX="$2"; shift 2 ;;
        --apps-dir)
            APPS_DIR="$2"; shift 2 ;;
        --icon-dir)
            ICON_DIR="$2"; shift 2 ;;
        --autostart)
            DO_AUTOSTART=1; shift ;;
        --uninstall)
            UNINSTALL=1; shift ;;
        -h|--help)
            usage; exit 0 ;;
        *)
            echo "unknown option: $1" >&2
            usage >&2
            exit 1 ;;
    esac
done

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "$UNINSTALL" -eq 1 ]; then
    rm -f "$APPS_DIR/tray-radio.desktop"
    rm -f "$AUTOSTART_DIR/tray-radio.desktop"
    rm -f "$ICON_DIR/tray-radio.svg"
    rm -rf "$PREFIX"
    echo "TrayRadio uninstalled."
    exit 0
fi

if [ ! -f "$SRC_DIR/tray_radio.py" ]; then
    echo "error: $SRC_DIR/tray_radio.py not found - run this from the repo" >&2
    exit 1
fi

mkdir -p "$PREFIX/icons" "$APPS_DIR" "$ICON_DIR"
install -m 0755 "$SRC_DIR/tray_radio.py" "$PREFIX/tray_radio.py"

for f in stations.json stations.m3u; do
    if [ ! -e "$PREFIX/$f" ]; then
        install -m 0644 "$SRC_DIR/$f" "$PREFIX/$f"
    fi
done

for icon in "$SRC_DIR"/icons/*.svg; do
    [ -e "$icon" ] || continue
    install -m 0644 "$icon" "$PREFIX/icons/"
done
install -m 0644 "$SRC_DIR/icons/tray-radio.svg" "$ICON_DIR/tray-radio.svg"

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

sed "s|@APP_DIR@|$PREFIX|g" "$SRC_DIR/desktop/tray-radio.desktop" > "$APPS_DIR/tray-radio.desktop"
chmod 0644 "$APPS_DIR/tray-radio.desktop"

if [ "$DO_AUTOSTART" -eq 1 ]; then
    mkdir -p "$AUTOSTART_DIR"
    cp "$APPS_DIR/tray-radio.desktop" "$AUTOSTART_DIR/tray-radio.desktop"
    chmod 0644 "$AUTOSTART_DIR/tray-radio.desktop"
    echo "Autostart entry: $AUTOSTART_DIR/tray-radio.desktop"
fi

echo "Installed to: $PREFIX"
echo "Menu entry:   $APPS_DIR/tray-radio.desktop"
echo "App icon:     $ICON_DIR/tray-radio.svg"
echo "Start with:   $PREFIX/tray_radio.py"
