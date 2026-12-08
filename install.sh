#!/usr/bin/env bash
# Installiert authentik-tray für den aktuellen Benutzer (ohne root).
#   ./install.sh            installieren
#   ./install.sh --uninstall  entfernen (Einstellungen bleiben erhalten)
set -euo pipefail

APP=authentik-tray
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN="$HOME/.local/bin"
PREFIX="$DATA/$APP"

if [[ "${1:-}" == "--uninstall" ]]; then
    pkill -x -f "python3 -m authentik_tray" 2>/dev/null || true
    rm -rf "$PREFIX" "$BIN/$APP" "$DATA/applications/$APP.desktop" \
           "$DATA/icons/hicolor/scalable/apps/$APP.svg" \
           "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/$APP.desktop"
    echo "Entfernt. Einstellungen liegen weiter in ~/.config/$APP (Tokens im Schlüsselbund)."
    exit 0
fi

# --- Abhängigkeiten prüfen ---------------------------------------------------
missing=()
python3 -c "import PyQt6.QtWidgets, PyQt6.QtNetwork, PyQt6.QtDBus" 2>/dev/null || missing+=(python3-pyqt6)
python3 -c "import keyring" 2>/dev/null || missing+=(python3-keyring)
python3 - <<'EOF' 2>/dev/null || missing+=(qt6-svg-plugins)
from PyQt6.QtGui import QImageReader
import sys
sys.exit(0 if b"svg" in [bytes(f) for f in QImageReader.supportedImageFormats()] else 1)
EOF
if ((${#missing[@]})); then
    echo "Es fehlen Pakete: ${missing[*]}"
    echo "Installieren mit:  sudo apt install ${missing[*]}"
    [[ " ${missing[*]} " == *" python3-pyqt6 "* ]] && exit 1
    echo "(Die App läuft auch ohne, dann aber mit Einschränkungen.)"
fi

# --- Dateien kopieren --------------------------------------------------------
mkdir -p "$PREFIX" "$BIN" "$DATA/applications" "$DATA/icons/hicolor/scalable/apps"
rm -rf "$PREFIX/authentik_tray"
cp -r "$SRC/authentik_tray" "$PREFIX/"
find "$PREFIX" -name __pycache__ -prune -exec rm -rf {} +

cat > "$BIN/$APP" <<EOF
#!/bin/sh
export PYTHONPATH="$PREFIX\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m authentik_tray "\$@"
EOF
chmod +x "$BIN/$APP"

python3 -c "import sys; sys.path.insert(0, '$PREFIX'); from authentik_tray.icons import TRAY_SVG; print(TRAY_SVG)" \
    > "$DATA/icons/hicolor/scalable/apps/$APP.svg"

cat > "$DATA/applications/$APP.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=authentik Tray
GenericName=App-Starter für authentik
Comment=Zeigt deine authentik-Anwendungen in der Taskleiste
Exec=$BIN/$APP
Icon=$APP
Terminal=false
Categories=Network;Utility;
Keywords=authentik;SSO;Apps;
Actions=Toggle;

[Desktop Action Toggle]
Name=Popup ein-/ausblenden
Exec=$BIN/$APP --toggle
EOF

# Autostart-Eintrag auf den neuen Pfad aktualisieren, falls aktiv
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/$APP.desktop"
[[ -f "$AUTOSTART" ]] && sed -i "s|^Exec=.*|Exec=$BIN/$APP|" "$AUTOSTART"

command -v update-desktop-database >/dev/null && update-desktop-database "$DATA/applications" 2>/dev/null || true

echo "Installiert:"
echo "  Programm:  $BIN/$APP"
echo "  Menü:      authentik Tray"
echo "Starten mit:  $APP &"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Hinweis: $BIN ist nicht in deinem PATH." ;; esac
