"""Einstellungsdialog: mehrere authentik-Server mit Namen, URL und Anmeldung (OAuth oder API-Token)."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .config import APP_NAME, Server, autostart_enabled, set_autostart
from .icons import themed_icon
from .oauth import REDIRECT_URI_REGEX, BrowserLogin, OAuthTokens

if TYPE_CHECKING:
    from .app import TrayApp

TOKEN_HELP = (
    "So bekommst du ein Token: In authentik oben rechts auf <b>Einstellungen</b> → "
    "<b>Tokens und App-Passwörter</b> → <b>New Token</b> (kein App-Passwort). "
    "Achtung: Für normale Benutzer läuft es nach der Standarddauer des Servers ab (meist 1 Tag), "
    "außer ein Admin setzt beim Benutzer das Attribut <code>goauthentik.io/user/token-expires: false</code>. "
    "Besser ist die Anmeldung im Browser."
)

OAUTH_HELP = (
    "Die App meldet sich einmal im Browser an und erneuert den Zugang danach selbst. "
    "Dafür braucht es in authentik einmalig einen OAuth2-Provider (Client-Typ <b>Public</b>, "
    "mit <b>Signaturschlüssel</b>, "
    f"Redirect-URI als Regex <nobr><code>{REDIRECT_URI_REGEX}</code></nobr>, zusätzliche Scope-Mappings "
    "<b>authentik API access</b> und <b>offline_access</b>) samt Anwendung – "
    "die Client-ID steht beim Provider bzw. bekommst du von deinem authentik-Admin."
)

AUTH_MODES = [("oauth", "Im Browser anmelden (empfohlen)"), ("token", "API-Token")]


class SettingsDialog(QDialog):
    def __init__(self, app: "TrayApp", select_id: str | None = None) -> None:
        super().__init__(None)
        self.app = app
        self.setWindowTitle(f"{APP_NAME} – Einstellungen")
        self.setWindowIcon(app.icon)
        self.resize(720, 460)

        self.servers: list[Server] = [copy.copy(s) for s in app.config.servers]
        self.tokens: dict[str, str] = {s.id: app.tokens.get(s.id) for s in self.servers}
        self.logins: dict[str, OAuthTokens | None] = {}  # neue Anmeldungen (None = abgemeldet)
        self._login: BrowserLogin | None = None
        self._login_sid: str | None = None
        self._loading = False

        root = QVBoxLayout(self)
        body = QHBoxLayout()
        root.addLayout(body, 1)

        # --- Liste links -------------------------------------------------
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(200)
        self.list.currentRowChanged.connect(self._on_row_changed)
        left.addWidget(self.list, 1)
        btns = QHBoxLayout()
        self.btn_add = self._tool("add", "Server hinzufügen", self._add)
        self.btn_del = self._tool("remove", "Server entfernen", self._remove)
        self.btn_up = self._tool("up", "Nach oben (Reihenfolge der Reiter)", lambda: self._move(-1))
        self.btn_down = self._tool("down", "Nach unten", lambda: self._move(1))
        for b in (self.btn_add, self.btn_del, self.btn_up, self.btn_down):
            btns.addWidget(b)
        btns.addStretch()
        left.addLayout(btns)
        body.addLayout(left)

        # --- Formular rechts --------------------------------------------
        self.form_box = QGroupBox("Server")
        form = QFormLayout(self.form_box)
        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("z. B. Firma, Privat, Kunde X")
        self.ed_url = QLineEdit()
        self.ed_url.setPlaceholderText("https://auth.example.com")
        self.ed_token = QLineEdit()
        self.ed_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_token.setPlaceholderText("API-Token")
        reveal = QAction(themed_icon("reveal"), "Token anzeigen", self.ed_token)
        reveal.setCheckable(True)
        reveal.toggled.connect(
            lambda on: self.ed_token.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        )
        self.ed_token.addAction(reveal, QLineEdit.ActionPosition.TrailingPosition)
        self.cb_auth = QComboBox()
        for key, label in AUTH_MODES:
            self.cb_auth.addItem(label, key)
        self.ed_client = QLineEdit()
        self.ed_client.setPlaceholderText("Client-ID des OAuth2-Providers")

        self.account_row = QWidget()
        arow = QHBoxLayout(self.account_row)
        arow.setContentsMargins(0, 0, 0, 0)
        self.login_status = QLabel()
        self.btn_login = QPushButton(themed_icon("browser"), "Im Browser anmelden")
        self.btn_login.clicked.connect(self._login_clicked)
        self.btn_logout = QPushButton("Abmelden")
        self.btn_logout.clicked.connect(self._logout)
        arow.addWidget(self.login_status, 1)
        arow.addWidget(self.btn_login)
        arow.addWidget(self.btn_logout)

        form.addRow("Name:", self.ed_name)
        form.addRow("URL:", self.ed_url)
        form.addRow("Anmeldung:", self.cb_auth)
        form.addRow("Client-ID:", self.ed_client)
        form.addRow("Konto:", self.account_row)
        form.addRow("Token:", self.ed_token)
        self._form = form

        self.help_lbl = QLabel()
        self.help_lbl.setWordWrap(True)
        self.help_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.help_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.help_lbl.setEnabled(False)
        form.addRow(self.help_lbl)

        test_row = QHBoxLayout()
        self.btn_test = QPushButton(themed_icon("connect"), "Verbindung testen")
        self.btn_test.clicked.connect(self._test)
        self.btn_open = QPushButton(themed_icon("browser"), "Tokens in authentik öffnen")
        self.btn_open.clicked.connect(self._open_token_page)
        test_row.addWidget(self.btn_test)
        test_row.addWidget(self.btn_open)
        test_row.addStretch()
        form.addRow(test_row)
        self.test_result = QLabel()
        self.test_result.setWordWrap(True)
        form.addRow(self.test_result)

        self.empty_hint = QLabel("Füge links mit „+“ einen authentik-Server hinzu.")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right = QWidget()
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.addWidget(self.form_box)
        rlay.addWidget(self.empty_hint, 1)
        rlay.addStretch()
        body.addWidget(right, 1)

        self.ed_name.textEdited.connect(self._sync_from_form)
        self.ed_url.textEdited.connect(self._sync_from_form)
        self.ed_token.textEdited.connect(self._sync_from_form)
        self.ed_client.textEdited.connect(self._sync_from_form)
        self.cb_auth.currentIndexChanged.connect(self._sync_from_form)

        # --- unten -----------------------------------------------------
        bottom = QHBoxLayout()
        self.cb_autostart = QCheckBox("Beim Anmelden automatisch starten")
        self.cb_autostart.setChecked(autostart_enabled())
        bottom.addWidget(self.cb_autostart)
        bottom.addStretch()
        store = QLabel(f"Tokens: {app.tokens.backend_name}")
        store.setEnabled(False)
        bottom.addWidget(store)
        root.addLayout(bottom)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)

        self._reload_list(select_id)
        if not self.servers:
            self._add()

    # ------------------------------------------------------------------
    def _tool(self, icon: str, tip: str, fn) -> QToolButton:
        b = QToolButton()
        b.setIcon(themed_icon(icon))
        b.setToolTip(tip)
        b.clicked.connect(fn)
        return b

    def _reload_list(self, select_id: str | None = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for s in self.servers:
            QListWidgetItem(s.name or "(ohne Namen)", self.list)
        self.list.blockSignals(False)
        row = next((i for i, s in enumerate(self.servers) if s.id == select_id), 0)
        if self.servers:
            self.list.setCurrentRow(row)
        self._on_row_changed(self.list.currentRow())

    def _current(self) -> Server | None:
        row = self.list.currentRow()
        return self.servers[row] if 0 <= row < len(self.servers) else None

    def _on_row_changed(self, row: int) -> None:
        s = self._current()
        has = s is not None
        self.form_box.setVisible(has)
        self.empty_hint.setVisible(not has)
        self.btn_del.setEnabled(has)
        self.btn_up.setEnabled(has and row > 0)
        self.btn_down.setEnabled(has and row < len(self.servers) - 1)
        self.test_result.clear()
        if not s:
            return
        self._loading = True
        self.ed_name.setText(s.name)
        self.ed_url.setText(s.url)
        self.ed_token.setText(self.tokens.get(s.id, ""))
        self.ed_client.setText(s.client_id)
        self.cb_auth.setCurrentIndex(max(0, self.cb_auth.findData(s.auth)))
        self._loading = False
        self._update_auth_rows()

    def _sync_from_form(self) -> None:
        s = self._current()
        if not s or self._loading:
            return
        old = (s.base_url, s.client_id, s.auth)
        s.name = self.ed_name.text().strip()
        s.url = self.ed_url.text().strip()
        s.client_id = self.ed_client.text().strip()
        s.auth = self.cb_auth.currentData() or "oauth"
        self.tokens[s.id] = self.ed_token.text().strip()
        if old != (s.base_url, s.client_id, s.auth):
            if self.logins.get(s.id) is not None:
                self.logins.pop(s.id)  # Anmeldung galt für andere URL/Client-ID
            if self._login_sid == s.id and self._login:
                self._login.cancel()
        item = self.list.currentItem()
        if item:
            item.setText(s.name or "(ohne Namen)")
        self.test_result.clear()
        self._update_auth_rows()

    # --- Anmeldung ---------------------------------------------------------
    def _set_row_visible(self, field: QWidget, visible: bool) -> None:
        label = self._form.labelForField(field)
        if label is not None:
            label.setVisible(visible)
        field.setVisible(visible)

    def _is_logged_in(self, s: Server) -> bool:
        if s.id in self.logins:
            return self.logins[s.id] is not None
        orig = self.app.config.server(s.id)
        return bool(
            orig
            and orig.auth == "oauth"
            and (orig.base_url, orig.client_id) == (s.base_url, s.client_id)
            and self.app.auth.has_credentials(orig)
        )

    def _update_auth_rows(self) -> None:
        s = self._current()
        if not s:
            return
        oauth = s.auth == "oauth"
        self._set_row_visible(self.ed_client, oauth)
        self._set_row_visible(self.account_row, oauth)
        self._set_row_visible(self.ed_token, not oauth)
        self.btn_open.setVisible(not oauth)
        self.help_lbl.setText(OAUTH_HELP if oauth else TOKEN_HELP)
        if not oauth:
            return
        waiting = self._login is not None and self._login_sid == s.id
        logged_in = self._is_logged_in(s)
        if waiting:
            self.login_status.setText("Warte auf Anmeldung im Browser …")
        elif logged_in:
            self.login_status.setText("<span style=\"color:#27ae60\">✔</span> Angemeldet")
        else:
            self.login_status.setText("Nicht angemeldet")
        self.btn_login.setText("Abbrechen" if waiting else ("Neu anmelden" if logged_in else "Im Browser anmelden"))
        self.btn_login.setEnabled(waiting or self._login is None)
        self.btn_logout.setVisible(logged_in and not waiting)

    def _login_clicked(self) -> None:
        s = self._current()
        if not s:
            return
        if self._login is not None:
            self._login.cancel()
            return
        if not s.base_url or not s.client_id:
            self.test_result.setText("Bitte URL und Client-ID eintragen.")
            return
        self.test_result.clear()
        self._login_sid = s.id
        self._login = BrowserLogin(self.app.api.nam, s.base_url, s.client_id, self)
        self._login.finished.connect(self._login_finished)
        self._update_auth_rows()
        self._login.start()

    def _login_finished(self, tokens: OAuthTokens | None, err: str) -> None:
        sid = self._login_sid
        if self._login is not None:
            self._login.deleteLater()
        self._login, self._login_sid = None, None
        cur = self._current()
        if tokens is not None and sid:
            self.logins[sid] = tokens
        self._update_auth_rows()
        if tokens is not None or err:
            self.raise_()
            self.activateWindow()
        if cur is None or cur.id != sid:
            return
        if tokens is not None:
            self._test()
        elif err:
            self.test_result.setText(f"<span style=\"color:#da4453\">✘ {err}</span>")

    def _logout(self) -> None:
        s = self._current()
        if s:
            self.logins[s.id] = None
            self.test_result.clear()
            self._update_auth_rows()

    def _with_token(self, s: Server, cb) -> None:
        """Token für „Verbindung testen“ – bei OAuth aus der (neuen oder gespeicherten) Anmeldung."""
        if s.auth != "oauth":
            token = self.tokens.get(s.id, "")
            cb(token or None, None if token else "Bitte URL und Token eintragen.")
            return
        login = self.logins.get(s.id)
        if login is not None:
            cb(login.access_token, None)
        elif self._is_logged_in(s):
            self.app.auth.get_token(self.app.config.server(s.id), cb)
        else:
            cb(None, "Bitte zuerst im Browser anmelden.")

    def _add(self) -> None:
        n = len(self.servers) + 1
        s = Server(name="authentik" if n == 1 else f"authentik {n}", url="", auth="oauth")
        self.servers.append(s)
        self.tokens[s.id] = ""
        self._reload_list(s.id)
        self.ed_url.setFocus()

    def _remove(self) -> None:
        s = self._current()
        if not s:
            return
        if QMessageBox.question(self, "Server entfernen", f"„{s.name}“ entfernen?") != QMessageBox.StandardButton.Yes:
            return
        row = self.list.currentRow()
        self.servers.pop(row)
        self.tokens.pop(s.id, None)
        nxt = self.servers[min(row, len(self.servers) - 1)].id if self.servers else None
        self._reload_list(nxt)

    def _move(self, step: int) -> None:
        row = self.list.currentRow()
        new = row + step
        if 0 <= row < len(self.servers) and 0 <= new < len(self.servers):
            self.servers[row], self.servers[new] = self.servers[new], self.servers[row]
            self._reload_list(self.servers[new].id)

    def _test(self) -> None:
        s = self._current()
        if not s:
            return
        if not s.base_url:
            self.test_result.setText("Bitte die URL eintragen.")
            return
        self.test_result.setText("Teste …")
        self.btn_test.setEnabled(False)
        sid, base = s.id, s.base_url

        def got_token(token, err):
            if not token:
                self._test_done(sid, f"<span style=\"color:#da4453\">✘ {err}</span>")
                return
            self._run_test(sid, base, token)

        self._with_token(s, got_token)

    def _run_test(self, sid: str, base: str, token: str) -> None:
        def user_done(user, err):
            if err:
                self._test_done(sid, f"<span style=\"color:#da4453\">✘ {err}</span>")
                return
            who = user.get("name") or user.get("username")

            def apps_done(apps, err2):
                if err2:
                    self._test_done(sid, f"⚠ Angemeldet als {who}, aber Apps-Abruf fehlgeschlagen: {err2}")
                else:
                    self._test_done(sid, f"<span style=\"color:#27ae60\">✔</span> Verbunden als <b>{who}</b> – {len(apps)} App(s) verfügbar.")

            self.app.api.fetch_apps(base, token, apps_done)

        self.app.api.fetch_user(base, token, user_done)

    def _test_done(self, sid: str, text: str) -> None:
        self.btn_test.setEnabled(True)
        cur = self._current()
        if cur and cur.id == sid:
            self.test_result.setText(text)

    def _open_token_page(self) -> None:
        s = self._current()
        if s and s.base_url:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl(f"{s.base_url}/if/user/#/settings;%7B%22page%22%3A%22page-tokens%22%7D"))

    def done(self, result: int) -> None:
        if self._login is not None:
            self._login.cancel()
        super().done(result)

    def _save(self) -> None:
        for i, s in enumerate(self.servers):
            if not s.base_url:
                self.list.setCurrentRow(i)
                QMessageBox.warning(self, "URL fehlt", f"Für „{s.name or 'Server'}“ fehlt die URL.")
                return
            if not s.name:
                s.name = s.base_url.split("://", 1)[-1]
        if self._login is not None:
            self._login.cancel()
        self.app.apply_settings(self.servers, self.tokens, self.logins)
        try:
            set_autostart(self.cb_autostart.isChecked())
        except OSError as exc:
            QMessageBox.warning(self, "Autostart", f"Autostart konnte nicht gesetzt werden: {exc}")
        self.accept()
