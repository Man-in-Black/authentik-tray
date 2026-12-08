"""Tray-Icon und Einzelinstanz-Steuerung.

Linux: eigenes StatusNotifierItem über D-Bus. Nur so liefert KDE Plasma die
Bildschirmkoordinaten des Klicks, damit das Popup direkt am Icon erscheint.

Windows (und Linux ohne StatusNotifierWatcher): QSystemTrayIcon. Unter
Windows liefert dessen geometry() die Position des Icons.
"""

from __future__ import annotations

import getpass
import os
import sys
from typing import Callable

from PyQt6.QtCore import QObject, QPoint, pyqtClassInfo, pyqtProperty, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QCursor, QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

from .config import APP_ID, APP_NAME

try:  # QtDBus gibt es in den Windows-Builds von PyQt6 nicht
    from PyQt6.QtDBus import (
        QDBusAbstractAdaptor,
        QDBusConnection,
        QDBusInterface,
        QDBusMessage,
        QDBusServiceWatcher,
    )

    HAS_DBUS = sys.platform.startswith("linux") and os.environ.get("AUTHENTIK_TRAY_NO_DBUS") != "1"
except ImportError:
    HAS_DBUS = False

WATCHER_SERVICE = "org.kde.StatusNotifierWatcher"


class TrayBase(QObject):
    # Koordinaten des Klicks (global) oder None, wenn unbekannt
    activated = pyqtSignal(object)
    context_menu_requested = pyqtSignal(object)
    middle_clicked = pyqtSignal()


class QtTray(TrayBase):
    """QSystemTrayIcon – Standard unter Windows, Fallback unter Linux."""

    def __init__(self, icon: QIcon, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tray = QSystemTrayIcon(icon, self)
        self._tray.setToolTip(APP_NAME)
        self._tray.activated.connect(self._on_activated)
        self._menu: QMenu | None = None

    def start(self) -> bool:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return False
        self._tray.show()
        return True

    def set_menu_factory(self, fill: Callable[[QMenu], None]) -> None:
        """Natives Kontextmenü, das bei jedem Öffnen frisch befüllt wird.

        Unter Windows sorgt setContextMenu() dafür, dass sich das Menü beim
        Klick daneben zuverlässig schließt.
        """
        menu = QMenu()

        def refill() -> None:
            menu.clear()
            for sub in menu.findChildren(QMenu):  # Untermenüs der letzten Runde
                sub.deleteLater()
            fill(menu)

        menu.aboutToShow.connect(refill)
        self._menu = menu
        self._tray.setContextMenu(menu)

    def _pos(self) -> QPoint | None:
        geo = self._tray.geometry()
        if geo.isValid() and not geo.isEmpty():
            return geo.center()
        return QCursor.pos()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        R = QSystemTrayIcon.ActivationReason
        if reason == R.Trigger:
            self.activated.emit(self._pos())
        elif reason == R.Context and self._menu is None:
            self.context_menu_requested.emit(self._pos())
        elif reason == R.MiddleClick:
            self.middle_clicked.emit()

    def set_title(self, title: str) -> None:
        self._tray.setToolTip(title)


# --- Einzelinstanz über lokalen Socket / Named Pipe (Windows) ---------------

class LocalControlService(QObject):
    """Erlaubt `authentik-tray --toggle` über QLocalServer (Named Pipe unter Windows)."""

    toggle_requested = pyqtSignal()
    show_requested = pyqtSignal()
    NAME = f"{APP_ID}-{getpass.getuser()}"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_connection)

    def register(self) -> bool:
        # Wird erst aufgerufen, nachdem call_running() keine laufende Instanz fand,
        # ein evtl. vorhandener Socket ist also verwaist.
        QLocalServer.removeServer(self.NAME)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        return self._server.listen(self.NAME)

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)

    def _read(self, sock: QLocalSocket) -> None:
        for line in bytes(sock.readAll()).decode(errors="ignore").split():
            if line == "Toggle":
                self.toggle_requested.emit()
            elif line == "Show":
                self.show_requested.emit()

    @classmethod
    def call_running(cls, method: str) -> bool:
        sock = QLocalSocket()
        sock.connectToServer(cls.NAME)
        if not sock.waitForConnected(500):
            return False
        sock.write(f"{method}\n".encode())
        sock.waitForBytesWritten(500)
        sock.disconnectFromServer()
        return True


# --- Linux / D-Bus ----------------------------------------------------------

if HAS_DBUS:

    @pyqtClassInfo("D-Bus Interface", "org.kde.StatusNotifierItem")
    class _SniAdaptor(QDBusAbstractAdaptor):
        NewTitle = pyqtSignal()
        NewIcon = pyqtSignal()
        NewToolTip = pyqtSignal()
        NewStatus = pyqtSignal(str)

        def __init__(self, parent: "SniTray") -> None:
            super().__init__(parent)
            self._tray = parent

        @pyqtProperty(str)
        def Category(self) -> str:
            return "ApplicationStatus"

        @pyqtProperty(str)
        def Id(self) -> str:
            return APP_ID

        @pyqtProperty(str)
        def Title(self) -> str:
            return self._tray.title

        @pyqtProperty(str)
        def Status(self) -> str:
            return "Active"

        @pyqtProperty(int)
        def WindowId(self) -> int:
            return 0

        @pyqtProperty(str)
        def IconName(self) -> str:
            return self._tray.icon_name

        @pyqtProperty(str)
        def IconThemePath(self) -> str:
            return self._tray.icon_theme_path

        @pyqtProperty(bool)
        def ItemIsMenu(self) -> bool:
            return False

        @pyqtSlot(int, int)
        def Activate(self, x: int, y: int) -> None:
            self._tray.activated.emit(QPoint(x, y))

        @pyqtSlot(int, int)
        def SecondaryActivate(self, x: int, y: int) -> None:
            self._tray.middle_clicked.emit()

        @pyqtSlot(int, int)
        def ContextMenu(self, x: int, y: int) -> None:
            self._tray.context_menu_requested.emit(QPoint(x, y))

        @pyqtSlot(int, str)
        def Scroll(self, delta: int, orientation: str) -> None:
            pass

        @pyqtSlot(str)
        def ProvideXdgActivationToken(self, token: str) -> None:
            # Für native Wayland-Fenster; unter XWayland nicht nötig.
            os.environ["XDG_ACTIVATION_TOKEN"] = token

    class SniTray(TrayBase):
        def __init__(self, icon_name: str, icon_theme_path: str, parent: QObject | None = None) -> None:
            super().__init__(parent)
            self.title = APP_NAME
            self.icon_name = icon_name
            self.icon_theme_path = icon_theme_path
            self._adaptor = _SniAdaptor(self)
            self._bus = QDBusConnection.sessionBus()
            self._service = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
            self._watcher = QDBusServiceWatcher(
                WATCHER_SERVICE, self._bus, QDBusServiceWatcher.WatchModeFlag.WatchForRegistration, self
            )
            self._watcher.serviceRegistered.connect(lambda _name: self._register_with_watcher())

        def start(self) -> bool:
            if not self._bus.isConnected():
                return False
            if not self._bus.registerService(self._service):
                return False
            if not self._bus.registerObject("/StatusNotifierItem", self):
                return False
            return self._register_with_watcher()

        def _register_with_watcher(self) -> bool:
            iface = QDBusInterface(WATCHER_SERVICE, "/StatusNotifierWatcher", WATCHER_SERVICE, self._bus)
            if not iface.isValid():
                return False
            reply = iface.call("RegisterStatusNotifierItem", self._service)
            if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                print(f"[{APP_ID}] SNI-Registrierung fehlgeschlagen: {reply.errorMessage()}", file=sys.stderr)
                return False
            return True

        def set_title(self, title: str) -> None:
            self.title = title
            self._adaptor.NewTitle.emit()

    @pyqtClassInfo("D-Bus Interface", "org.authentiktray.Tray")
    class _ControlAdaptor(QDBusAbstractAdaptor):
        def __init__(self, parent: "DBusControlService") -> None:
            super().__init__(parent)
            self._svc = parent

        @pyqtSlot()
        def Toggle(self) -> None:
            self._svc.toggle_requested.emit()

        @pyqtSlot()
        def Show(self) -> None:
            self._svc.show_requested.emit()

    class DBusControlService(QObject):
        """Erlaubt `authentik-tray --toggle` (z. B. für ein Tastenkürzel)."""

        SERVICE = "org.authentiktray.Tray"
        PATH = "/Tray"
        toggle_requested = pyqtSignal()
        show_requested = pyqtSignal()

        def __init__(self, parent: QObject | None = None) -> None:
            super().__init__(parent)
            self._adaptor = _ControlAdaptor(self)

        def register(self) -> bool:
            bus = QDBusConnection.sessionBus()
            if not bus.registerService(self.SERVICE):
                return False
            bus.registerObject(self.PATH, self)
            return True

        @classmethod
        def call_running(cls, method: str) -> bool:
            bus = QDBusConnection.sessionBus()
            iface = QDBusInterface(cls.SERVICE, cls.PATH, cls.SERVICE, bus)
            if not iface.isValid():
                return False
            return iface.call(method).type() != QDBusMessage.MessageType.ErrorMessage

    ControlService = DBusControlService
else:
    SniTray = None  # type: ignore[assignment,misc]
    ControlService = LocalControlService  # type: ignore[assignment,misc]
