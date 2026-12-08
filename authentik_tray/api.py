"""Asynchroner Zugriff auf die authentik-API (über QNetworkAccessManager)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urljoin, urlparse

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QSize, QUrl, Qt
from PyQt6.QtGui import QImage, QImageReader, QPixmap
from PyQt6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkDiskCache,
    QNetworkReply,
    QNetworkRequest,
)

from .config import CACHE_DIR

ICON_PX = 96  # Icons werden in dieser Größe gerendert (für HiDPI ausreichend)

ACCESSIBLE = "@accessible/"  # authentik ≥ 2026.x
LEGACY = ""  # ältere Versionen


@dataclass
class AppEntry:
    name: str
    slug: str
    launch_url: str
    icon_url: str | None
    description: str
    publisher: str
    group: str

    def matches(self, needle: str) -> bool:
        if not needle:
            return True
        hay = " ".join((self.name, self.slug, self.description, self.publisher, self.group)).casefold()
        return all(part in hay for part in needle.casefold().split())


def _parse_app(base_url: str, raw: dict) -> AppEntry | None:
    launch = raw.get("launch_url") or ""
    if not launch:
        return None
    if launch.startswith("/"):
        launch = base_url + launch
    icon = raw.get("meta_icon_url") or raw.get("meta_icon") or None
    if icon:
        if icon.startswith("fa://"):
            icon = None  # Font-Awesome-Icons können wir nicht darstellen
        elif not icon.startswith(("http://", "https://", "data:")):
            icon = urljoin(base_url + "/", icon.lstrip("/"))
    return AppEntry(
        name=raw.get("name") or raw.get("slug") or "?",
        slug=raw.get("slug") or "",
        launch_url=launch,
        icon_url=icon,
        description=raw.get("meta_description") or "",
        publisher=raw.get("meta_publisher") or "",
        group=raw.get("group") or "",
    )


class AuthentikApi(QObject):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.nam = QNetworkAccessManager(self)
        self.nam.setTransferTimeout(15000)
        self.nam.setRedirectPolicy(QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        cache = QNetworkDiskCache(self)
        (CACHE_DIR / "http").mkdir(parents=True, exist_ok=True)
        cache.setCacheDirectory(str(CACHE_DIR / "http"))
        cache.setMaximumCacheSize(50 * 1024 * 1024)
        self.nam.setCache(cache)
        self._apps_endpoint: dict[str, str] = {}
        self._icons: dict[str, QPixmap | None] = {}
        self._icon_waiters: dict[str, list[Callable[[QPixmap | None], None]]] = {}

    # --- JSON -----------------------------------------------------------
    def _get_json(self, url: str, token: str, cb: Callable[[object, str | None, int], None]) -> None:
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"Authorization", f"Bearer {token}".encode())
        req.setRawHeader(b"Accept", b"application/json")
        req.setAttribute(
            QNetworkRequest.Attribute.CacheLoadControlAttribute,
            QNetworkRequest.CacheLoadControl.AlwaysNetwork,
        )
        reply = self.nam.get(req)

        def done() -> None:
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            body = bytes(reply.readAll())
            err = reply.error()
            err_str = reply.errorString()
            reply.deleteLater()
            detail = _error_detail(body)
            if status in (401, 403):
                msg = f"Zugriff verweigert (HTTP {status})"
                cb(None, f"{msg}: {detail}" if detail else f"{msg} – Token ungültig oder abgelaufen?", status)
                return
            if not status:
                cb(None, f"Server nicht erreichbar: {err_str}", 0)
                return
            if status >= 400 or err != QNetworkReply.NetworkError.NoError:
                cb(None, f"Fehler vom Server: HTTP {status}" + (f" – {detail}" if detail else ""), status)
                return
            try:
                cb(json.loads(body), None, status)
            except ValueError:
                cb(None, "Keine gültige API-Antwort – stimmt die Server-URL?", status)

        reply.finished.connect(done)

    def fetch_user(self, base_url: str, token: str, cb: Callable[[dict | None, str | None], None]) -> None:
        def got(data, err, _status):
            if err:
                cb(None, err)
            elif not isinstance(data, dict) or "user" not in data:
                cb(None, "Unerwartete Antwort – ist das ein authentik-Server?")
            else:
                cb(data["user"], None)

        self._get_json(f"{base_url}/api/v3/core/users/me/", token, got)

    def fetch_apps(self, base_url: str, token: str, cb: Callable[[list[AppEntry] | None, str | None], None]) -> None:
        """Lädt alle Apps, die der Benutzer öffnen darf.

        Ab authentik 2026.x liefert nur noch `/applications/@accessible/` diese Liste für
        normale Benutzer; das klassische `/applications/` braucht dort Admin-Rechte.
        Ältere Server kennen `@accessible` nicht (404) → Rückfall auf den alten Endpunkt.
        """
        apps: list[AppEntry] = []
        endpoint = self._apps_endpoint.get(base_url, ACCESSIBLE)

        def load_page(page: int) -> None:
            nonlocal endpoint
            url = (
                f"{base_url}/api/v3/core/applications/{endpoint}"
                f"?ordering=name&only_with_launch_url=true&page={page}&page_size=100"
            )

            def got(data, err, status):
                nonlocal endpoint
                if err and page == 1 and endpoint == ACCESSIBLE and status in (404, 405):
                    endpoint = LEGACY
                    self._apps_endpoint[base_url] = LEGACY
                    load_page(1)
                    return
                if err:
                    cb(None, err)
                    return
                if not isinstance(data, dict) or "results" not in data:
                    cb(None, "Unerwartete Antwort – ist das ein authentik-Server?")
                    return
                self._apps_endpoint[base_url] = endpoint
                for raw in data["results"]:
                    entry = _parse_app(base_url, raw)
                    if entry:
                        apps.append(entry)
                nxt = (data.get("pagination") or {}).get("next") or 0
                if nxt and nxt > page and page < 50:
                    load_page(int(nxt))
                else:
                    apps.sort(key=lambda a: a.name.casefold())
                    cb(apps, None)

            self._get_json(url, token, got)

        load_page(1)

    # --- Icons ----------------------------------------------------------
    def cached_icon(self, url: str) -> QPixmap | None:
        return self._icons.get(url)

    def fetch_icon(self, url: str, token: str, base_url: str, cb: Callable[[QPixmap | None], None]) -> None:
        if url in self._icons:
            cb(self._icons[url])
            return
        if url in self._icon_waiters:
            self._icon_waiters[url].append(cb)
            return
        self._icon_waiters[url] = [cb]

        req = QNetworkRequest(QUrl(url))
        req.setAttribute(
            QNetworkRequest.Attribute.CacheLoadControlAttribute,
            QNetworkRequest.CacheLoadControl.PreferCache,
        )
        if urlparse(url).netloc == urlparse(base_url).netloc:
            req.setRawHeader(b"Authorization", f"Bearer {token}".encode())
        reply = self.nam.get(req)

        def done() -> None:
            data = bytes(reply.readAll())
            ok = reply.error() == QNetworkReply.NetworkError.NoError
            reply.deleteLater()
            pix = _decode_image(data) if ok and data else None
            self._icons[url] = pix
            for waiter in self._icon_waiters.pop(url, []):
                waiter(pix)

        reply.finished.connect(done)


def _error_detail(body: bytes) -> str:
    """Liest die Fehlermeldung aus einer authentik-/DRF-Antwort ({"detail": ...})."""
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    if isinstance(data, dict):
        detail = data.get("detail") or data.get("non_field_errors") or ""
        if isinstance(detail, list):
            detail = "; ".join(map(str, detail))
        return str(detail)[:200]
    return ""


def _decode_image(data: bytes) -> QPixmap | None:
    buf = QBuffer()
    buf.setData(QByteArray(data))
    buf.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buf)
    reader.setAutoTransform(True)
    fmt = bytes(reader.format()).lower()
    if fmt in (b"svg", b"svgz") or data.lstrip()[:5] in (b"<svg ", b"<?xml"):
        size = reader.size()
        if size.isValid() and size.width() > 0 and size.height() > 0:
            size.scale(ICON_PX, ICON_PX, Qt.AspectRatioMode.KeepAspectRatio)
        else:
            size = QSize(ICON_PX, ICON_PX)
        reader.setScaledSize(size)
    img: QImage = reader.read()
    if img.isNull():
        return None
    if img.width() > ICON_PX or img.height() > ICON_PX:
        img = img.scaled(ICON_PX, ICON_PX, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return QPixmap.fromImage(img)
