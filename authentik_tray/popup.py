"""Das Popup-Fenster mit Server-Reitern, Suche und App-Raster."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icons import letter_avatar, themed_icon

if TYPE_CHECKING:
    from .app import TrayApp

POPUP_W, POPUP_H = 468, 540
ROLE_APP = Qt.ItemDataRole.UserRole + 1


class Popup(QWidget):
    server_selected = pyqtSignal(str)

    def __init__(self, app: "TrayApp") -> None:
        super().__init__(None)
        self.app = app
        self.setWindowTitle("authentik Apps")
        self.setWindowFlags(
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(POPUP_W, POPUP_H)
        self._hidden_at = 0.0
        self._keep_open = 0
        self._server_ids: list[str] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.panel = QFrame(self)
        self.panel.setObjectName("panel")
        outer.addWidget(self.panel)

        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        # --- Kopfzeile: Reiter oder Titel ------------------------------
        self.tabs = QTabBar()
        self.tabs.setDocumentMode(True)
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setToolTip("Doppelklick zum Umbenennen")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabBarDoubleClicked.connect(self._rename_tab)
        self.title = QLabel()
        f = self.title.font()
        f.setPointSizeF(f.pointSizeF() * 1.15)
        f.setBold(True)
        self.title.setFont(f)
        lay.addWidget(self.tabs)
        lay.addWidget(self.title)

        # --- Suche -----------------------------------------------------
        self.search = QLineEdit()
        self.search.setPlaceholderText("Apps durchsuchen …")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(themed_icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self._apply_filter)
        self.search.installEventFilter(self)
        lay.addWidget(self.search)

        # --- Inhalt ----------------------------------------------------
        self.stack = QStackedWidget()
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(48, 48))
        self.list.setGridSize(QSize(100, 100))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setWordWrap(True)
        self.list.setUniformItemSizes(True)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setMouseTracking(True)
        self.list.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.list.itemClicked.connect(self._launch_item)
        self.list.installEventFilter(self)
        self.list.setStyleSheet("QListWidget { background: transparent; }")
        self.stack.addWidget(self.list)

        self.msg_page = QWidget()
        msg_lay = QVBoxLayout(self.msg_page)
        msg_lay.addStretch()
        self.msg = QLabel()
        self.msg.setWordWrap(True)
        self.msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.msg_btn = QPushButton()
        self.msg_btn.clicked.connect(self._on_msg_button)
        msg_lay.addWidget(self.msg)
        msg_lay.addWidget(self.msg_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        msg_lay.addStretch()
        self._msg_action = None
        self.stack.addWidget(self.msg_page)
        lay.addWidget(self.stack, 1)

        # --- Fußzeile --------------------------------------------------
        foot = QHBoxLayout()
        foot.setSpacing(4)
        self.status = QLabel()
        self.status.setEnabled(False)  # gedimmte Schrift
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        foot.addWidget(self.status, 1)

        self.btn_browser = QToolButton()
        self.btn_browser.setText("authentik im Browser öffnen")
        self.btn_browser.setIcon(themed_icon("browser"))
        self.btn_browser.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_browser.setAutoRaise(True)
        self.btn_browser.clicked.connect(lambda: self._run_and_hide(self.app.open_in_browser, self.current_server_id))
        foot.addWidget(self.btn_browser)

        self.btn_refresh = QToolButton()
        self.btn_refresh.setIcon(themed_icon("refresh"))
        self.btn_refresh.setToolTip("Aktualisieren (F5)")
        self.btn_refresh.setAutoRaise(True)
        self.btn_refresh.clicked.connect(lambda: self.app.refresh(self.current_server_id, force=True))
        foot.addWidget(self.btn_refresh)

        self.btn_settings = QToolButton()
        self.btn_settings.setIcon(themed_icon("settings"))
        self.btn_settings.setToolTip("Einstellungen")
        self.btn_settings.setAutoRaise(True)
        self.btn_settings.clicked.connect(lambda: self._run_and_hide(self.app.open_settings))
        foot.addWidget(self.btn_settings)
        lay.addLayout(foot)

        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.hide)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Refresh), self,
                  lambda: self.app.refresh(self.current_server_id, force=True))
        QShortcut(QKeySequence("Ctrl+Tab"), self, lambda: self._cycle_tab(1))
        QShortcut(QKeySequence("Ctrl+Shift+Tab"), self, lambda: self._cycle_tab(-1))
        QShortcut(QKeySequence(QKeySequence.StandardKey.Preferences), self,
                  lambda: self._run_and_hide(self.app.open_settings))
        for i in range(9):
            QShortcut(QKeySequence(f"Alt+{i + 1}"), self, lambda i=i: self.tabs.setCurrentIndex(i))

        self._apply_style()

    # ------------------------------------------------------------------
    def _apply_style(self) -> None:
        pal = self.palette()
        bg = pal.window().color()
        border = pal.mid().color()
        self.panel.setStyleSheet(
            f"#panel {{ background: {bg.name()}; border: 1px solid {border.name()}; border-radius: 10px; }}"
        )

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_style()
        elif event.type() == QEvent.Type.ActivationChange:
            if not self.isActiveWindow() and self.isVisible() and not self._keep_open:
                active = QGuiApplication.focusWindow()
                if active is None or active is not self.windowHandle():
                    self.hide()
        super().changeEvent(event)

    def hideEvent(self, event) -> None:
        self._hidden_at = time.monotonic()
        super().hideEvent(event)

    def recently_hidden(self) -> bool:
        # Klick aufs Tray-Icon bei offenem Popup: zuerst verliert das Popup den Fokus
        # (→ hide), dann kommt das Activate. Das soll nicht sofort wieder öffnen.
        return time.monotonic() - self._hidden_at < 0.35

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if obj is self.search:
                if key in (Qt.Key.Key_Down, Qt.Key.Key_PageDown) and self.list.count():
                    self._focus_first_visible()
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    item = self._first_visible()
                    if item:
                        self._launch_item(item)
                    return True
            elif obj is self.list:
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    item = self.list.currentItem()
                    if item and not item.isHidden():
                        self._launch_item(item)
                    return True
                text = event.text()
                if text and text.isprintable() and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    self.search.setFocus()
                    self.search.insert(text)
                    return True
                if key == Qt.Key.Key_Backspace:
                    self.search.setFocus()
                    self.search.backspace()
                    return True
        return super().eventFilter(obj, event)

    # --- Positionierung ---------------------------------------------------
    def show_at(self, pos: QPoint | None) -> None:
        screen = QGuiApplication.screenAt(pos) if pos is not None else None
        screen = screen or QGuiApplication.primaryScreen()
        g = screen.availableGeometry()
        if pos is None:
            pos = QPoint(g.right(), g.bottom())
        w, h, m = self.width(), self.height(), 6
        dist = {
            "bottom": g.bottom() - pos.y(),
            "top": pos.y() - g.top(),
            "left": pos.x() - g.left(),
            "right": g.right() - pos.x(),
        }
        edge = min(dist, key=dist.get)
        if edge == "bottom":
            x, y = pos.x() - w // 2, pos.y() - h - m
        elif edge == "top":
            x, y = pos.x() - w // 2, pos.y() + m
        elif edge == "left":
            x, y = pos.x() + m, pos.y() - h // 2
        else:
            x, y = pos.x() - w - m, pos.y() - h // 2
        x = max(g.left() + m, min(x, g.right() - w - m))
        y = max(g.top() + m, min(y, g.bottom() - h - m))
        self.move(x, y)
        self.search.clear()
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus()
        self.list.scrollToTop()

    # --- Reiter -----------------------------------------------------------
    @property
    def current_server_id(self) -> str | None:
        idx = self.tabs.currentIndex()
        if 0 <= idx < len(self._server_ids):
            return self._server_ids[idx]
        return None

    def set_servers(self, servers, current_id: str | None) -> None:
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        self._server_ids = [s.id for s in servers]
        for s in servers:
            self.tabs.addTab(s.name)
            self.tabs.setTabToolTip(self.tabs.count() - 1, f"{s.base_url}\nDoppelklick zum Umbenennen")
        idx = self._server_ids.index(current_id) if current_id in self._server_ids else 0
        if servers:
            self.tabs.setCurrentIndex(idx)
        self.tabs.blockSignals(False)
        multi = len(servers) > 1
        self.tabs.setVisible(multi)
        self.title.setVisible(not multi)
        self.title.setText(servers[0].name if servers else "authentik")
        self.btn_browser.setEnabled(bool(servers))
        self.btn_refresh.setEnabled(bool(servers))
        self.render()

    def _on_tab_changed(self, idx: int) -> None:
        sid = self.current_server_id
        if sid:
            self.server_selected.emit(sid)
        self.search.clear()
        self.render()
        self.search.setFocus()

    def _cycle_tab(self, step: int) -> None:
        n = self.tabs.count()
        if n > 1:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % n)

    def _rename_tab(self, idx: int) -> None:
        if not (0 <= idx < len(self._server_ids)):
            return
        sid = self._server_ids[idx]
        server = self.app.config.server(sid)
        if not server:
            return
        self._keep_open += 1
        try:
            name, ok = QInputDialog.getText(self, "Server umbenennen", "Name:", text=server.name)
        finally:
            self._keep_open -= 1
        if ok and name.strip():
            self.app.rename_server(sid, name.strip())
        self.activateWindow()
        self.search.setFocus()

    # --- Inhalt -----------------------------------------------------------
    def _show_message(self, text: str, button: str | None = None, action=None) -> None:
        self.msg.setText(text)
        self.msg_btn.setVisible(bool(button))
        if button:
            self.msg_btn.setText(button)
        self._msg_action = action
        self.stack.setCurrentWidget(self.msg_page)

    def _on_msg_button(self) -> None:
        if self._msg_action:
            self._msg_action()

    def render(self) -> None:
        """Baut die Ansicht für den aktuellen Server neu auf."""
        sid = self.current_server_id
        self.list.clear()
        if sid is None:
            self.status.setText("")
            self._show_message(
                "Noch kein authentik-Server eingerichtet.",
                "Server hinzufügen …",
                lambda: self._run_and_hide(self.app.open_settings),
            )
            return
        state = self.app.state(sid)
        self._update_status(sid)
        if state.apps is None:
            if state.error and any(k in state.error for k in ("Token", "Zugriff verweigert", "anmelden")):
                self._show_message(
                    f"⚠ {state.error}",
                    "Einstellungen öffnen",
                    lambda: self._run_and_hide(self.app.open_settings, sid),
                )
            elif state.error:
                self._show_message(
                    f"⚠ {state.error}",
                    "Erneut versuchen",
                    lambda: self.app.refresh(sid, force=True),
                )
            else:
                self._show_message("Lade Apps …")
            return
        if not state.apps:
            self._show_message("Für dich sind auf diesem Server keine Apps freigegeben.")
            return

        server = self.app.config.server(sid)
        token = self.app.auth.cached_token(server) if server else ""
        for entry in state.apps:
            item = QListWidgetItem(entry.name)
            item.setData(ROLE_APP, entry)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            tip = f"<b>{entry.name}</b>"
            if entry.description:
                tip += f"<br>{entry.description}"
            if entry.publisher:
                tip += f"<br><i>{entry.publisher}</i>"
            tip += f"<br><small>{entry.launch_url}</small>"
            item.setToolTip(tip)
            pix = self.app.api.cached_icon(entry.icon_url) if entry.icon_url else None
            item.setIcon(QIcon(pix or letter_avatar(entry.name)))
            self.list.addItem(item)
            if entry.icon_url and pix is None and server:
                self.app.api.fetch_icon(
                    entry.icon_url, token, server.base_url,
                    lambda p, url=entry.icon_url, s=sid: self._icon_arrived(s, url, p),
                )
        self.stack.setCurrentWidget(self.list)
        self._apply_filter(self.search.text())

    def _icon_arrived(self, sid: str, url: str, pix) -> None:
        if pix is None or sid != self.current_server_id:
            return
        for i in range(self.list.count()):
            item = self.list.item(i)
            entry = item.data(ROLE_APP)
            if entry and entry.icon_url == url:
                item.setIcon(QIcon(pix))

    def _update_status(self, sid: str) -> None:
        state = self.app.state(sid)
        parts = []
        if state.user:
            parts.append(state.user.get("name") or state.user.get("username") or "")
        if state.loading:
            parts.append("aktualisiere …")
        elif state.apps is not None and state.error:
            parts.append("⚠ Aktualisierung fehlgeschlagen")
            self.status.setToolTip(state.error)
        else:
            self.status.setToolTip("")
        self.status.setText(" · ".join(p for p in parts if p))

    def state_changed(self, sid: str) -> None:
        if sid != self.current_server_id:
            return
        if self._only_status_changed(sid):
            self._update_status(sid)
        else:
            self.render()

    def _only_status_changed(self, sid: str) -> bool:
        state = self.app.state(sid)
        return state.loading and state.apps is not None and self.stack.currentWidget() is self.list

    def _apply_filter(self, text: str) -> None:
        if self.stack.currentWidget() is not self.list and self.list.count() == 0:
            return
        visible = 0
        for i in range(self.list.count()):
            item = self.list.item(i)
            entry = item.data(ROLE_APP)
            hide = not entry.matches(text)
            item.setHidden(hide)
            visible += not hide
        if self.list.count():
            if visible:
                self.stack.setCurrentWidget(self.list)
                first = self._first_visible()
                self.list.setCurrentItem(first)
            else:
                self._show_message(f"Keine App passt zu „{text}“.")

    def _first_visible(self) -> QListWidgetItem | None:
        for i in range(self.list.count()):
            if not self.list.item(i).isHidden():
                return self.list.item(i)
        return None

    def _focus_first_visible(self) -> None:
        item = self._first_visible()
        if item:
            self.list.setFocus()
            self.list.setCurrentItem(item)

    def _launch_item(self, item: QListWidgetItem) -> None:
        entry = item.data(ROLE_APP)
        if entry:
            self._run_and_hide(self.app.launch, entry)

    def _run_and_hide(self, fn, *args) -> None:
        self.hide()
        fn(*args)
