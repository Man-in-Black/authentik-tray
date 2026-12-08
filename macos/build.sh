#!/usr/bin/env bash
# Baut authentik Tray für macOS (.app + .dmg).
#   ./macos/build.sh
# Voraussetzung: Python 3.10+ (python.org oder Homebrew), Xcode Command Line Tools.
# Ergebnis: dist/authentik Tray.app und dist/authentik-tray-<version>-macos-<arch>.dmg
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' authentik_tray/__init__.py)
ARCH=$(uname -m)
echo "== authentik Tray $VERSION ($ARCH)"

[[ -d .venv-build ]] || python3 -m venv .venv-build
PY=.venv-build/bin/python
$PY -m pip install --upgrade pip
$PY -m pip install -r requirements-build.txt

rm -rf build dist
$PY -m PyInstaller \
    --noconfirm --windowed \
    --name "authentik Tray" \
    --icon macos/authentik-tray.icns \
    --osx-bundle-identifier io.github.authentik-tray \
    --hidden-import keyring.backends.macOS \
    --collect-submodules keyring.backends \
    --copy-metadata keyring \
    --exclude-module PyQt6.QtQml --exclude-module PyQt6.QtQuick \
    --exclude-module PyQt6.QtWebEngineCore --exclude-module PyQt6.QtMultimedia \
    run_authentik_tray.py

APP="dist/authentik Tray.app"
PLIST="$APP/Contents/Info.plist"
# Nur Menüleisten-Icon, kein Dock-Symbol
plutil -replace LSUIElement -bool true "$PLIST"
plutil -replace CFBundleShortVersionString -string "$VERSION" "$PLIST"
plutil -replace CFBundleVersion -string "$VERSION" "$PLIST"
plutil -replace NSHumanReadableCopyright -string "authentik Tray – inoffizieller Client für authentik" "$PLIST"
# Info.plist geändert → Signatur erneuern (ad-hoc, nicht notarisiert)
codesign --force --deep --sign - "$APP"

STAGE=dist/dmg
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
DMG="dist/authentik-tray-$VERSION-macos-$ARCH.dmg"
hdiutil create -volname "authentik Tray" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"
echo "Fertig: $DMG"
