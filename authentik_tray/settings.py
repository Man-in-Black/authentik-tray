"""Einstellungsdialog: mehrere authentik-Server mit Namen, URL und Token."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (
    QCheckBox,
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

if TYPE_CHECKING:
    from .app import TrayApp

TOKEN_HELP = (
    "So bekommst du ein Token: In authentik oben rechts auf <b>Einstellungen</b> → "
    "<b>Tokens und App-Passwörter</b> → <b>New Token</b> (kein App-Passwort). "
    "Damit es nicht nach kurzer Zeit abläuft, „Ablaufend“ abwählen oder ein spätes Ablaufdatum setzen. "
    "Die App liest damit nur, welche Anwendungen du öffnen darfst."
)


class SettingsDialog(QDialog):
    def __init__(self, app: "TrayApp", select_id: str | None = None) -> None:
        super().__init__(None)
        self.app = app
        self.setWindowTitle(f"{APP_NAME} – Einstellungen")
        self.setWindowIcon(app.icon)
        self.resize(720, 460)

        self.servers: list[Server] = [copy.copy(s) for s in app.config.servers]
        self.tokens: dict[str, str] = {s.id: app.tokens.get(s.id) for s in self.servers}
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
        form.addRow("Name:", self.ed_name)
        form.addRow("URL:", self.ed_url)
        form.addRow("Token:", self.ed_token)

        help_lbl = QLabel(TOKEN_HELP)
        help_lbl.setWordWrap(True)
        help_lbl.setTextFormat(Qt.TextFormat.RichText)
        help_lbl.setEnabled(False)
        form.addRow(help_lbl)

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
        self._loading = False

    def _sync_from_form(self) -> None:
        s = self._current()
        if not s or self._loading:
            return
        s.name = self.ed_name.text().strip()
        s.url = self.ed_url.text().strip()
        self.tokens[s.id] = self.ed_token.text().strip()
        item = self.list.currentItem()
        if item:
            item.setText(s.name or "(ohne Namen)")
        self.test_result.clear()

    def _add(self) -> None:
        n = len(self.servers) + 1
        s = Server(name="authentik" if n == 1 else f"authentik {n}", url="")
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
        if not s.base_url or not self.tokens.get(s.id):
            self.test_result.setText("Bitte URL und Token eintragen.")
            return
        self.test_result.setText("Teste …")
        self.btn_test.setEnabled(False)
        sid, base, token = s.id, s.base_url, self.tokens[s.id]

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

    def _save(self) -> None:
        for i, s in enumerate(self.servers):
            if not s.base_url:
                self.list.setCurrentRow(i)
                QMessageBox.warning(self, "URL fehlt", f"Für „{s.name or 'Server'}“ fehlt die URL.")
                return
            if not s.name:
                s.name = s.base_url.split("://", 1)[-1]
        self.app.apply_settings(self.servers, self.tokens)
        try:
            set_autostart(self.cb_autostart.isChecked())
        except OSError as exc:
            QMessageBox.warning(self, "Autostart", f"Autostart konnte nicht gesetzt werden: {exc}")
        self.accept()
