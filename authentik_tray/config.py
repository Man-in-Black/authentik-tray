"""Konfiguration (Server-Liste) und Token-Speicher."""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path

APP_ID = "authentik-tray"
APP_NAME = "authentik Tray"

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

if IS_WINDOWS:
    CONFIG_DIR = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_ID
    CACHE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_ID / "cache"
elif IS_MAC:
    CONFIG_DIR = Path.home() / "Library" / "Application Support" / APP_ID
    CACHE_DIR = Path.home() / "Library" / "Caches" / APP_ID
else:
    CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP_ID
    CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / APP_ID
CONFIG_FILE = CONFIG_DIR / "config.json"
TOKEN_FILE = CONFIG_DIR / "tokens.json"  # nur Fallback, falls kein Schlüsselbund verfügbar
AUTOSTART_FILE = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / f"{APP_ID}.desktop"


@dataclass
class Server:
    name: str
    url: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    auth: str = "token"  # "token" (API-Token) oder "oauth" (Browser-Anmeldung)
    client_id: str = ""  # OAuth2-Client-ID (nur bei auth == "oauth")

    @property
    def base_url(self) -> str:
        url = self.url.strip().rstrip("/")
        if url and "://" not in url:
            url = "https://" + url
        # Falls jemand die URL der Benutzeroberfläche einträgt, auf die Basis kürzen
        for suffix in ("/if/user", "/if/admin", "/if/flow"):
            idx = url.find(suffix)
            if idx > 0:
                url = url[:idx]
        return url

    @property
    def user_interface_url(self) -> str:
        return f"{self.base_url}/if/user/"


@dataclass
class Config:
    servers: list[Server] = field(default_factory=list)
    last_server_id: str | None = None

    @classmethod
    def load(cls) -> "Config":
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError) as exc:
            print(f"[{APP_ID}] Konfiguration unlesbar: {exc}", file=sys.stderr)
            return cls()
        known = set(Server.__dataclass_fields__)
        servers = [Server(**{k: v for k, v in s.items() if k in known}) for s in data.get("servers", []) if s.get("url")]
        return cls(servers=servers, last_server_id=data.get("last_server_id"))

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = {
            "servers": [asdict(s) for s in self.servers],
            "last_server_id": self.last_server_id,
        }
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CONFIG_FILE)

    def server(self, server_id: str | None) -> Server | None:
        return next((s for s in self.servers if s.id == server_id), None)


class TokenStore:
    """Speichert API-Tokens im Schlüsselbund (KWallet / Secret Service).

    Fällt auf eine Datei mit Rechten 0600 zurück, wenn kein Schlüsselbund
    verfügbar ist (oder AUTHENTIK_TRAY_NO_KEYRING=1 gesetzt ist).
    """

    SERVICE = APP_ID

    def __init__(self) -> None:
        self._cache: dict[str, str] = {}
        self._keyring = None
        if os.environ.get("AUTHENTIK_TRAY_NO_KEYRING") != "1":
            try:
                import keyring  # type: ignore
                from keyring.backends import fail  # type: ignore

                if IS_WINDOWS:
                    # Explizit setzen: in der gepackten .exe findet keyring seine
                    # Backends sonst evtl. nicht (Entry-Points fehlen).
                    from keyring.backends.Windows import WinVaultKeyring  # type: ignore

                    keyring.set_keyring(WinVaultKeyring())
                elif IS_MAC:
                    from keyring.backends.macOS import Keyring as MacKeyring  # type: ignore

                    keyring.set_keyring(MacKeyring())

                if not isinstance(keyring.get_keyring(), fail.Keyring):
                    self._keyring = keyring
            except Exception:
                self._keyring = None

    @property
    def backend_name(self) -> str:
        if self._keyring is None:
            return "Datei tokens.json (nur für dich lesbar)"
        if IS_WINDOWS:
            return "Windows-Anmeldeinformationsverwaltung"
        return "macOS-Schlüsselbund" if IS_MAC else "Schlüsselbund des Systems"

    def get(self, server_id: str) -> str:
        if server_id in self._cache:
            return self._cache[server_id]
        token = ""
        if self._keyring is not None:
            try:
                token = self._keyring.get_password(self.SERVICE, server_id) or ""
            except Exception as exc:
                print(f"[{APP_ID}] Schlüsselbund-Fehler: {exc}", file=sys.stderr)
        if not token:
            token = self._file_tokens().get(server_id, "")
        self._cache[server_id] = token
        return token

    def set(self, server_id: str, token: str) -> None:
        token = token.strip()
        if self._cache.get(server_id) == token:
            return
        self._cache[server_id] = token
        if not token:
            self.delete(server_id)
            return
        if self._keyring is not None:
            try:
                self._keyring.set_password(self.SERVICE, server_id, token)
                self._remove_from_file(server_id)
                return
            except Exception as exc:
                print(f"[{APP_ID}] Schlüsselbund-Fehler, nutze Datei: {exc}", file=sys.stderr)
        tokens = self._file_tokens()
        tokens[server_id] = token
        self._write_file(tokens)

    def delete(self, server_id: str) -> None:
        self._cache.pop(server_id, None)
        if self._keyring is not None:
            try:
                self._keyring.delete_password(self.SERVICE, server_id)
            except Exception:
                pass
        self._remove_from_file(server_id)

    # --- Datei-Fallback -------------------------------------------------
    def _file_tokens(self) -> dict[str, str]:
        try:
            return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write_file(self, tokens: dict[str, str]) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(tokens, fh)

    def _remove_from_file(self, server_id: str) -> None:
        tokens = self._file_tokens()
        if server_id in tokens:
            del tokens[server_id]
            self._write_file(tokens)


# --- Autostart -------------------------------------------------------------
# Linux: ~/.config/autostart/authentik-tray.desktop
# Windows: HKCU\Software\Microsoft\Windows\CurrentVersion\Run
# macOS: ~/Library/LaunchAgents/io.github.authentik-tray.plist

WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MAC_AGENT_LABEL = "io.github.authentik-tray"
MAC_AGENT_FILE = Path.home() / "Library" / "LaunchAgents" / f"{MAC_AGENT_LABEL}.plist"


def _launch_argv() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve().parent.parent / "run_authentik_tray.py")]


def launch_command() -> str:
    if getattr(sys, "frozen", False):  # gepackte .exe (PyInstaller)
        return f'"{sys.executable}"'
    pkg_parent = Path(__file__).resolve().parent.parent
    if IS_WINDOWS:
        exe = Path(sys.executable)
        pythonw = exe.with_name("pythonw.exe")  # ohne Konsolenfenster
        python = pythonw if pythonw.exists() else exe
        return f'"{python}" "{pkg_parent / "run_authentik_tray.py"}"'
    import shutil

    exe = shutil.which(APP_ID)
    if exe:
        return exe
    return f"env PYTHONPATH={pkg_parent} {sys.executable} -m authentik_tray"


def autostart_enabled() -> bool:
    if IS_MAC:
        return MAC_AGENT_FILE.exists()
    if IS_WINDOWS:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as key:
                winreg.QueryValueEx(key, APP_NAME)
            return True
        except OSError:
            return False
    return AUTOSTART_FILE.exists()


def set_autostart(enabled: bool) -> None:
    if IS_MAC:
        if not enabled:
            MAC_AGENT_FILE.unlink(missing_ok=True)
            return
        import plistlib

        MAC_AGENT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(MAC_AGENT_FILE, "wb") as fh:
            plistlib.dump(
                {
                    "Label": MAC_AGENT_LABEL,
                    "ProgramArguments": _launch_argv(),
                    "RunAtLoad": True,
                    "ProcessType": "Interactive",
                },
                fh,
            )
        return
    if IS_WINDOWS:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return
    if not enabled:
        AUTOSTART_FILE.unlink(missing_ok=True)
        return
    AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
    AUTOSTART_FILE.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        "Comment=authentik-Apps in der Taskleiste\n"
        f"Exec={launch_command()}\n"
        f"Icon={APP_ID}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
        "X-KDE-autostart-after=panel\n",
        encoding="utf-8",
    )
