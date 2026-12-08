"""Eigene Icons: Tray-Icon und Buchstaben-Avatare als Fallback."""

from __future__ import annotations

import hashlib
from pathlib import Path

from PyQt6.QtCore import QByteArray, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QIcon, QImage, QPainter, QPixmap

from .config import APP_ID, CACHE_DIR

TRAY_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect x="6" y="6" width="23" height="23" rx="6" fill="#fd4b2d"/>
  <rect x="35" y="6" width="23" height="23" rx="6" fill="#8b95a5"/>
  <rect x="6" y="35" width="23" height="23" rx="6" fill="#8b95a5"/>
  <rect x="35" y="35" width="23" height="23" rx="6" fill="#8b95a5"/>
</svg>
"""

# macOS-Menüleiste: einfarbiges „Template“-Icon, das sich hell/dunkel anpasst
TRAY_SVG_MONO = TRAY_SVG.replace("#fd4b2d", "#000000").replace("#8b95a5", "#000000")

ICON_DIR = CACHE_DIR / "icons"


def _render_svg(svg: str, px: int) -> QImage:
    img = QImage.fromData(QByteArray(svg.encode()), "svg")
    if img.isNull():  # SVG-Plugin fehlt → einfaches Ersatzbild malen
        img = QImage(px, px, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#fd4b2d"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(px * 0.1, px * 0.1, px * 0.8, px * 0.8), px * 0.18, px * 0.18)
        p.end()
        return img
    return img.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def prepare_tray_icon_files() -> tuple[str, str]:
    """Legt das Tray-Icon als Dateien ab (für StatusNotifierItem IconName/IconThemePath)."""
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    (ICON_DIR / f"{APP_ID}.svg").write_text(TRAY_SVG, encoding="utf-8")
    # zusätzlich PNG, falls der Tray kein SVG lädt
    _render_svg(TRAY_SVG, 64).save(str(ICON_DIR / f"{APP_ID}.png"))
    return APP_ID, str(ICON_DIR)


def app_icon() -> QIcon:
    icon = QIcon()
    for px in (16, 22, 24, 32, 48, 64, 128):
        icon.addPixmap(QPixmap.fromImage(_render_svg(TRAY_SVG, px)))
    return icon


def tray_template_icon() -> QIcon:
    icon = QIcon()
    for px in (16, 18, 22, 32, 36, 44):
        icon.addPixmap(QPixmap.fromImage(_render_svg(TRAY_SVG_MONO, px)))
    icon.setIsMask(True)
    return icon


_PALETTE = ["#e8590c", "#1971c2", "#2f9e44", "#9c36b5", "#c2255c", "#0c8599", "#5f3dc4", "#e67700", "#3b5bdb", "#087f5b"]
_avatar_cache: dict[str, QPixmap] = {}


def letter_avatar(name: str, px: int = 96) -> QPixmap:
    key = f"{name}:{px}"
    if key in _avatar_cache:
        return _avatar_cache[key]
    color = QColor(_PALETTE[int(hashlib.md5(name.encode()).hexdigest(), 16) % len(_PALETTE)])
    pix = QPixmap(QSize(px, px))
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawRoundedRect(QRectF(0, 0, px, px), px * 0.22, px * 0.22)
    font = QFont()
    font.setPixelSize(int(px * 0.48))
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor("white"))
    letter = (name.strip()[:1] or "?").upper()
    p.drawText(QRectF(0, 0, px, px), Qt.AlignmentFlag.AlignCenter, letter)
    p.end()
    _avatar_cache[key] = pix
    return pix


# --- Symbole für Knöpfe/Menüs ------------------------------------------------
# Unter Linux kommen sie aus dem Icon-Theme (Breeze & Co.). Windows hat kein
# Icon-Theme – dann wird ein Unicode-Zeichen als Icon gezeichnet.

_THEMED: dict[str, tuple[tuple[str, ...], str]] = {
    "browser": (("internet-web-browser", "applications-internet"), "🌐"),
    "apps": (("view-list-icons", "view-grid"), "▦"),
    "refresh": (("view-refresh",), "⟳"),
    "settings": (("configure", "preferences-system"), "⚙"),
    "quit": (("application-exit",), "⏻"),
    "search": (("search", "edit-find"), "⌕"),
    "add": (("list-add",), "+"),
    "remove": (("list-remove",), "−"),
    "up": (("go-up",), "▲"),
    "down": (("go-down",), "▼"),
    "reveal": (("view-visible", "password-show-on"), "👁"),
    "connect": (("network-connect",), "⇄"),
}


def themed_icon(key: str) -> QIcon:
    names, glyph = _THEMED[key]
    for name in names:
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return icon
    return glyph_icon(glyph)


def glyph_icon(glyph: str) -> QIcon:
    color = QGuiApplication.palette().windowText().color()
    icon = QIcon()
    for px in (16, 24, 32, 48):
        pix = QPixmap(px, px)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        font = QFont("Segoe UI Symbol")  # Windows; sonst nimmt Qt einen Ersatz
        font.setPixelSize(int(px * 0.85))
        p.setFont(font)
        p.setPen(color)
        p.drawText(QRectF(0, 0, px, px), Qt.AlignmentFlag.AlignCenter, glyph)
        p.end()
        icon.addPixmap(pix)
    return icon
