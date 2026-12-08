# authentik Tray

Ein kleines Taskleisten-Programm für Linux, Windows und macOS. Ein Linksklick auf das Icon öffnet direkt darüber
ein Fenster mit allen authentik-Anwendungen, die du öffnen darfst.

> Inoffizielles Projekt, nicht mit Authentik Security Inc. verbunden.

Fertige Pakete gibt es unter **Releases**:

| System | Datei |
|---|---|
| Linux | `authentik-tray-<version>-linux.tar.gz` – entpacken, `./install.sh` |
| Windows | `authentik-tray-setup-<version>.exe` (Installer) oder `…-windows.zip` (portabel) |
| macOS | `authentik-tray-<version>-macos-arm64.dmg` (Apple Silicon) oder `…-macos-x86_64.dmg` (Intel) |

## Funktionen

- **Linksklick**: Popup mit App-Raster, Suchfeld (sofort lostippen, Enter startet den ersten Treffer)
- **Reiter** für mehrere authentik-Server; Reiter per Doppelklick umbenennen, `Alt+1…9` / `Strg+Tab` zum Wechseln
- **authentik im Browser öffnen**: im Popup unten, im Rechtsklickmenü und per Mittelklick aufs Icon
- **Rechtsklickmenü**: Apps anzeigen, authentik im Browser öffnen, Apps-Untermenü (pro Server),
  Aktualisieren, Einstellungen, Autostart, Beenden
- Tokens liegen im Schlüsselbund (Linux: KWallet / Secret Service, Windows: Anmeldeinformationsverwaltung, macOS: Schlüsselbund)
- `authentik-tray --toggle` blendet das Popup ein und aus, z. B. über ein Tastenkürzel in den Systemeinstellungen

## Installation unter Linux

```bash
sudo apt install python3-pyqt6 python3-keyring qt6-svg-plugins   # meist schon vorhanden
./install.sh
authentik-tray &
```

Entfernen: `./install.sh --uninstall`

## Windows

### Bauen

Auf einem Windows-Rechner mit Python 3.10+ (und optional [Inno Setup 6](https://jrsoftware.org/isdl.php) für einen Installer):

```powershell
powershell -ExecutionPolicy Bypass -File windows\build.ps1
```

Ergebnis in `dist\`:

- `authentik-tray-setup-<version>.exe`: Installer (nur für den eigenen Benutzer, keine Admin-Rechte nötig)
- `authentik-tray-<version>-windows.zip`: portable Version, entpacken und `authentik-tray.exe` starten

Alternativ baut der GitHub-Workflow `.github/workflows/build.yml` alle drei Varianten
(manuell über „Run workflow“; bei einem Tag `v*` zusätzlich als Release).

### Hinweise

- Windows 11 legt neue Tray-Icons im Überlauf (`^`) ab. Zum dauerhaften Anzeigen das Icon in die Taskleiste ziehen
  oder unter *Einstellungen → Personalisierung → Taskleiste → Andere Taskleistensymbole* einschalten.
- Einstellungen: `%APPDATA%\authentik-tray`, Cache: `%LOCALAPPDATA%\authentik-tray`
- Autostart: Registry-Wert „authentik Tray“ unter `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`
- `authentik-tray.exe --toggle` blendet das Popup ein und aus (z. B. als Verknüpfung mit Tastenkürzel)

## macOS

Die App erscheint nur in der Menüleiste (kein Dock-Symbol). Sie ist nicht von Apple notarisiert.
Beim ersten Start deshalb im Finder **Rechtsklick → Öffnen → Öffnen** wählen oder im Terminal:

```bash
xattr -dr com.apple.quarantine "/Applications/authentik Tray.app"
```

Selbst bauen (Python 3.10+, Xcode Command Line Tools): `./macos/build.sh`

- Einstellungen: `~/Library/Application Support/authentik-tray`
- Autostart: `~/Library/LaunchAgents/io.github.authentik-tray.plist`

## Einrichtung

1. In authentik: oben rechts **Einstellungen → Tokens und App-Passwörter → New Token** (kein App-Passwort).
   Damit das Token nicht schnell abläuft, „Ablaufend“ abwählen oder ein spätes Ablaufdatum setzen.
2. In authentik Tray: **Einstellungen → +**, Name, URL (z. B. `https://auth.example.com`) und Token eintragen,
   **Verbindung testen**, **Speichern**.

Die App ruft nur `GET /api/v3/core/applications/@accessible/` (bei authentik vor 2026.x: `/applications/`) und `GET /api/v3/core/users/me/` auf.

## Technik

- Python 3 + PyQt6, keine weiteren Abhängigkeiten außer `keyring`; unter Windows als .exe gepackt mit PyInstaller
- Linux: eigenes StatusNotifierItem über D-Bus: KDE Plasma übergibt beim Klick die Position, das Popup erscheint direkt am Icon.
  Ohne StatusNotifierWatcher wird auf `QSystemTrayIcon` zurückgegriffen.
- Unter Wayland läuft die App über XWayland (`QT_QPA_PLATFORM=xcb`), weil Wayland Apps nicht erlaubt,
  Fenster selbst zu positionieren. Mit `AUTHENTIK_TRAY_NATIVE_WAYLAND=1` läuft sie nativ, dann setzt aber KWin die Position.
- Unter GNOME braucht es die Erweiterung „AppIndicator and KStatusNotifierItem Support“.
- Windows/macOS: `QSystemTrayIcon` (liefert die Icon-Position), Einzelinstanz über `QLocalServer`
  (Named Pipe bzw. Unix-Socket) statt D-Bus. Gepackt mit PyInstaller.

## Lizenz

MIT – siehe [LICENSE](LICENSE).
