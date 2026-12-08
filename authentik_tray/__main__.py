"""Einstiegspunkt: `python3 -m authentik_tray [--toggle|--show|--settings]`."""

from __future__ import annotations

import argparse
import os
import signal
import sys


def main() -> int:
    parser = argparse.ArgumentParser(prog="authentik-tray", description="authentik-Apps in der Taskleiste")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--toggle", action="store_true", help="Popup der laufenden Instanz ein-/ausblenden")
    group.add_argument("--show", action="store_true", help="Popup der laufenden Instanz anzeigen")
    args = parser.parse_args()

    # Unter Wayland darf eine App ihre Fenster nicht selbst positionieren.
    # Über XWayland können wir das Popup direkt am Tray-Icon platzieren.
    if (
        os.environ.get("WAYLAND_DISPLAY")
        and os.environ.get("DISPLAY")
        and "QT_QPA_PLATFORM" not in os.environ
        and os.environ.get("AUTHENTIK_TRAY_NATIVE_WAYLAND") != "1"
    ):
        os.environ["QT_QPA_PLATFORM"] = "xcb"

    from PyQt6.QtWidgets import QApplication

    from .config import APP_ID, APP_NAME
    from .tray import ControlService

    qapp = QApplication(sys.argv)
    qapp.setApplicationName(APP_ID)
    qapp.setApplicationDisplayName(APP_NAME)
    qapp.setDesktopFileName(APP_ID)
    qapp.setQuitOnLastWindowClosed(False)

    # Läuft schon eine Instanz? Dann nur an sie weiterreichen.
    if ControlService.call_running("Toggle" if args.toggle else "Show"):
        return 0
    if args.toggle or args.show:
        print("authentik-tray läuft nicht.", file=sys.stderr)
        return 1

    from .app import TrayApp

    tray_app = TrayApp(qapp)  # noqa: F841 – muss am Leben bleiben
    signal.signal(signal.SIGINT, lambda *_: qapp.quit())
    signal.signal(signal.SIGTERM, lambda *_: qapp.quit())
    # damit Python-Signalhandler laufen
    from PyQt6.QtCore import QTimer

    timer = QTimer()
    timer.timeout.connect(lambda: None)
    timer.start(500)
    return qapp.exec()


if __name__ == "__main__":
    sys.exit(main())
