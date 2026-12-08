# Baut authentik Tray für Windows.
#
#   powershell -ExecutionPolicy Bypass -File windows\build.ps1
#
# Voraussetzung: Python 3.10+ (python.org oder Microsoft Store).
# Optional: Inno Setup 6 (https://jrsoftware.org/isdl.php) für ein Setup-Programm.
#
# Ergebnis in dist\:
#   authentik-tray\authentik-tray.exe        Programmordner (lauffähig)
#   authentik-tray-<version>-windows.zip      portable Version zum Weitergeben
#   authentik-tray-setup-<version>.exe        Installer (nur wenn Inno Setup da ist)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Version = (Select-String -Path "authentik_tray\__init__.py" -Pattern '__version__ = "(.+)"').Matches[0].Groups[1].Value
Write-Host "== authentik Tray $Version"

# --- Python-Umgebung --------------------------------------------------------
if (-not (Test-Path ".venv-build")) {
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv-build }
    else { python -m venv .venv-build }
    if ($LASTEXITCODE -ne 0) { throw "Python nicht gefunden - bitte Python 3.10+ installieren." }
}
$VenvPy = ".venv-build\Scripts\python.exe"
& $VenvPy -m pip install --upgrade pip
& $VenvPy -m pip install -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "pip install fehlgeschlagen" }

# --- PyInstaller ------------------------------------------------------------
Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
& $VenvPy -m PyInstaller `
    --noconfirm --windowed `
    --name authentik-tray `
    --icon windows\authentik-tray.ico `
    --hidden-import keyring.backends.Windows `
    --collect-submodules keyring.backends `
    --copy-metadata keyring `
    --exclude-module PyQt6.QtQml --exclude-module PyQt6.QtQuick `
    --exclude-module PyQt6.QtWebEngineCore --exclude-module PyQt6.QtMultimedia `
    run_authentik_tray.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller fehlgeschlagen" }

$Zip = "dist\authentik-tray-$Version-windows.zip"
Compress-Archive -Path "dist\authentik-tray\*" -DestinationPath $Zip -Force
Write-Host "Portable Version: $Zip"

# --- Installer (optional) ---------------------------------------------------
$Iscc = @(
    (Get-Command iscc -ErrorAction SilentlyContinue).Source,
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if ($Iscc) {
    & $Iscc "/DAppVersion=$Version" windows\installer.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup fehlgeschlagen" }
    Write-Host "Installer: dist\authentik-tray-setup-$Version.exe"
} else {
    Write-Host "Inno Setup nicht gefunden - kein Installer gebaut (die ZIP-Datei reicht aber)."
}
