"""Steuerlogik: verbindet Tray, Popup, Menü, Einstellungen und API."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field

from PyQt6.QtCore import QObject, QPoint, QTimer, QUrl
from PyQt6.QtGui import QAction, QCursor, QDesktopServices, QFont, QIcon
from PyQt6.QtWidgets import QApplication, QMenu

from .api import AppEntry, AuthentikApi
from .config import APP_ID, IS_MAC, IS_WINDOWS, Config, Server, TokenStore, autostart_enabled, set_autostart
from .oauth import NOT_LOGGED_IN, AuthManager, OAuthTokens
from .icons import app_icon, letter_avatar, prepare_tray_icon_files, themed_icon, tray_template_icon
from .popup import Popup
from .settings import SettingsDialog
from .tray import ControlService, QtTray, SniTray, TrayBase

STALE_AFTER = 5 * 60  # Sekunden: beim Öffnen neu laden, wenn älter
AUTO_REFRESH_MS = 15 * 60 * 1000


@dataclass
class ServerState:
    apps: list[AppEntry] | None = None
    user: dict | None = None
    error: str | None = None
    loading: bool = False
    fetched_at: float = 0.0
    generation: int = 0  # verwirft veraltete Antworten nach Änderungen
    pending: int = field(default=0, repr=False)


class TrayApp(QObject):
    def __init__(self, qapp: QApplication) -> None:
        super().__init__()
        self.qapp = qapp
        self.icon = app_icon()
        qapp.setWindowIcon(self.icon)
        self.config = Config.load()
        self.tokens = TokenStore()
        self.api = AuthentikApi(self)
        self.auth = AuthManager(self.tokens, self.api.nam, self)
        self._states: dict[str, ServerState] = {}
        self._settings: SettingsDialog | None = None
        self._menu: QMenu | None = None

        self.popup = Popup(self)
        self.popup.server_selected.connect(self._on_server_selected)
        self.popup.set_servers(self.config.servers, self.config.last_server_id)

        self.tray = self._create_tray()

        self.control = ControlService(self)
        self.control.register()
        self.control.toggle_requested.connect(lambda: self.toggle_popup(None))
        self.control.show_requested.connect(lambda: self.show_popup(None))

        self._timer = QTimer(self)
        self._timer.timeout.connect(lambda: self.refresh_all(force=True))
        self._timer.start(AUTO_REFRESH_MS)

        self.refresh_all(force=True)
        if not self.config.servers:
            QTimer.singleShot(300, self.open_settings)

    def _create_tray(self) -> TrayBase:
        tray: TrayBase | None = None
        if SniTray is not None:
            name, path = prepare_tray_icon_files()
            tray = SniTray(name, path, self)
            if not tray.start():
                print(f"[{APP_ID}] Kein StatusNotifierWatcher – nutze QSystemTrayIcon", file=sys.stderr)
                tray = None
        if tray is None:
            tray = QtTray(tray_template_icon() if IS_MAC else self.icon, self)
            if IS_WINDOWS:
                tray.set_menu_factory(self.fill_menu)
            if not tray.start():
                print(f"[{APP_ID}] Kein System-Tray gefunden – öffne Popup direkt.", file=sys.stderr)
                QTimer.singleShot(0, lambda: self.show_popup(None))
        tray.activated.connect(self.toggle_popup)
        tray.context_menu_requested.connect(self.show_menu)
        tray.middle_clicked.connect(lambda: self.open_in_browser(self.popup.current_server_id))
        return tray

    # --- Zustand ----------------------------------------------------------
    def state(self, sid: str) -> ServerState:
        return self._states.setdefault(sid, ServerState())

    def refresh_all(self, force: bool = False) -> None:
        for s in self.config.servers:
            self.refresh(s.id, force=force)

    def refresh(self, sid: str | None, force: bool = False) -> None:
        server = self.config.server(sid)
        if not server:
            return
        st = self.state(server.id)
        if st.loading or (not force and time.time() - st.fetched_at < STALE_AFTER):
            return
        if not self.auth.has_credentials(server):
            st.apps, st.user = None, None
            st.error = NOT_LOGGED_IN if server.auth == "oauth" else "Für diesen Server ist noch kein API-Token hinterlegt."
            self.popup.state_changed(server.id)
            return
        st.loading = True
        st.generation += 1
        gen = st.generation
        self.popup.state_changed(server.id)

        def apps_done(apps, err):
            if st.generation != gen:
                return
            st.loading = False
            st.fetched_at = time.time()
            st.error = err
            if apps is not None:
                st.apps = apps
            elif server.auth == "oauth":
                self.auth.invalidate(server.id)  # z. B. HTTP 401 → nächstes Mal neues Access-Token
            self.popup.state_changed(server.id)

        def user_done(user, err):
            if st.generation == gen and user:
                st.user = user
                self.popup.state_changed(server.id)

        def got_token(token, err):
            if st.generation != gen:
                return
            if not token:
                st.loading = False
                st.fetched_at = time.time()
                st.error = err
                if not self.auth.has_credentials(server):
                    st.apps, st.user = None, None  # Anmeldung verloren
                self.popup.state_changed(server.id)
                return
            self.api.fetch_apps(server.base_url, token, apps_done)
            self.api.fetch_user(server.base_url, token, user_done)

        self.auth.get_token(server, got_token)

    def _on_server_selected(self, sid: str) -> None:
        self.config.last_server_id = sid
        self._save_config()
        self.refresh(sid)

    # --- Aktionen ---------------------------------------------------------
    def toggle_popup(self, pos: QPoint | None) -> None:
        if self.popup.isVisible():
            self.popup.hide()
        elif not self.popup.recently_hidden():
            self.show_popup(pos)

    def show_popup(self, pos: QPoint | None) -> None:
        if self._menu is not None:
            self._menu.close()
        if pos is None:
            pos = self.tray._pos() if isinstance(self.tray, QtTray) else None
        self.popup.show_at(pos)
        self.refresh(self.popup.current_server_id)

    def launch(self, entry: AppEntry) -> None:
        QDesktopServices.openUrl(QUrl(entry.launch_url))

    def open_in_browser(self, sid: str | None) -> None:
        server = self.config.server(sid) or (self.config.servers[0] if self.config.servers else None)
        if server:
            QDesktopServices.openUrl(QUrl(server.user_interface_url))
        else:
            self.open_settings()

    def open_settings(self, select_id: str | None = None) -> None:
        if self._settings is not None:
            self._settings.raise_()
            self._settings.activateWindow()
            return
        self._settings = SettingsDialog(self, select_id or self.popup.current_server_id)
        self._settings.finished.connect(self._settings_closed)
        self._settings.show()
        self._settings.raise_()
        self._settings.activateWindow()

    def _settings_closed(self) -> None:
        if self._settings:
            self._settings.deleteLater()
        self._settings = None

    def apply_settings(
        self,
        servers: list[Server],
        tokens: dict[str, str],
        logins: dict[str, OAuthTokens | None] | None = None,
    ) -> None:
        """Übernimmt die Einstellungen. `logins`: neue OAuth-Anmeldungen (None = abgemeldet)."""
        logins = logins or {}
        old = {s.id: s for s in self.config.servers}
        new_ids = {s.id for s in servers}
        for sid in old:
            if sid not in new_ids:
                self.tokens.delete(sid)
                self.auth.forget(sid)
                self._states.pop(sid, None)
        changed: list[str] = []
        for s in servers:
            prev = old.get(s.id)
            token = tokens.get(s.id, "") if s.auth == "token" else ""
            oauth_changed = prev is None or (prev.auth, prev.client_id) != (s.auth, s.client_id)
            if prev is None or prev.base_url != s.base_url or oauth_changed or self.tokens.get(s.id) != token:
                changed.append(s.id)
            self.tokens.set(s.id, token)
            if s.id in logins:
                if s.id not in changed:
                    changed.append(s.id)
                login = logins[s.id]
                if login is None or s.auth != "oauth":
                    self.auth.forget(s.id)
                else:
                    self.auth.set_tokens(s.id, login)
            elif s.auth != "oauth" or (prev is not None and (prev.base_url != s.base_url or oauth_changed)):
                self.auth.forget(s.id)  # alte Anmeldung passt nicht mehr
        self.config.servers = servers
        if self.config.last_server_id not in new_ids:
            self.config.last_server_id = servers[0].id if servers else None
        self._save_config()
        for sid in changed:
            self._states[sid] = ServerState()
        self.popup.set_servers(self.config.servers, self.config.last_server_id)
        for sid in changed:
            self.refresh(sid, force=True)

    def rename_server(self, sid: str, name: str) -> None:
        server = self.config.server(sid)
        if server:
            server.name = name
            self._save_config()
            self.popup.set_servers(self.config.servers, sid)

    def _save_config(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            print(f"[{APP_ID}] Konfiguration nicht gespeichert: {exc}", file=sys.stderr)

    # --- Rechtsklick-Menü -------------------------------------------------
    def build_menu(self) -> QMenu:
        menu = QMenu()
        self.fill_menu(menu)
        return menu

    def fill_menu(self, menu: QMenu) -> None:
        menu.setToolTipsVisible(True)
        show = menu.addAction(self.icon, "Apps anzeigen")
        f = QFont(show.font())
        f.setBold(True)
        show.setFont(f)
        show.triggered.connect(lambda: self.show_popup(self._menu_pos))

        servers = self.config.servers
        browser_icon = themed_icon("browser")
        if len(servers) <= 1:
            a = menu.addAction(browser_icon, "authentik im Browser öffnen")
            a.triggered.connect(lambda: self.open_in_browser(servers[0].id if servers else None))
            if servers:
                self._add_app_menu(menu.addMenu(themed_icon("apps"), "Apps"), servers[0])
        else:
            sub = menu.addMenu(browser_icon, "authentik im Browser öffnen")
            for s in servers:
                a = sub.addAction(s.name)
                a.setToolTip(s.base_url)
                a.triggered.connect(lambda _=False, sid=s.id: self.open_in_browser(sid))
            apps = menu.addMenu(themed_icon("apps"), "Apps")
            for s in servers:
                self._add_app_menu(apps.addMenu(s.name), s)

        menu.addSeparator()
        r = menu.addAction(themed_icon("refresh"), "Aktualisieren")
        r.triggered.connect(lambda: self.refresh_all(force=True))
        st = menu.addAction(themed_icon("settings"), "Einstellungen …")
        st.triggered.connect(lambda: self.open_settings())
        auto = menu.addAction("Beim Anmelden starten")
        auto.setCheckable(True)
        auto.setChecked(autostart_enabled())
        auto.toggled.connect(set_autostart)
        menu.addSeparator()
        q = menu.addAction(themed_icon("quit"), "Beenden")
        q.triggered.connect(self.qapp.quit)

    def _add_app_menu(self, menu: QMenu, server: Server) -> None:
        st = self.state(server.id)
        if st.apps is None:
            a = menu.addAction(st.error or "Lade …")
            a.setEnabled(False)
            return
        if not st.apps:
            menu.addAction("Keine Apps").setEnabled(False)
            return
        for entry in st.apps:
            pix = self.api.cached_icon(entry.icon_url) if entry.icon_url else None
            a = menu.addAction(QIcon(pix or letter_avatar(entry.name, 32)), entry.name)
            if entry.description:
                a.setToolTip(entry.description)
            a.triggered.connect(lambda _=False, e=entry: self.launch(e))

    _menu_pos: QPoint | None = None

    def show_menu(self, pos: QPoint | None) -> None:
        self.popup.hide()
        if self._menu is not None:
            self._menu.close()
            self._menu.deleteLater()
        self._menu_pos = pos
        self._menu = self.build_menu()
        self._menu.popup(pos or QCursor.pos())
        self._menu.activateWindow()
