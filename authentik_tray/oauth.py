"""Anmeldung per OAuth2 (Authorization Code + PKCE) und automatische Token-Erneuerung.

API-Tokens, die normale Benutzer in authentik anlegen, laufen nach der
System-Einstellung „Default token duration“ ab und lassen sich nicht verlängern.
Stattdessen meldet sich die App einmal im Browser an und bekommt ein kurzlebiges
Access-Token (Scope `goauthentik.io/api`) plus ein Refresh-Token (`offline_access`),
mit dem sie sich selbst neue Access-Tokens holt.

Voraussetzung in authentik: ein OAuth2/OpenID-Provider mit Client-Typ „Public“ und Signaturschlüssel,
Redirect-URI `http://127.0.0.1:<port>/callback` (Regex) und den Scope-Mappings
für `goauthentik.io/api` und `offline_access`, verknüpft mit einer Anwendung.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import secrets
import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable
from urllib.parse import parse_qs, urlencode, urlparse

from PyQt6.QtCore import QByteArray, QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtNetwork import (
    QHostAddress,
    QNetworkAccessManager,
    QNetworkRequest,
    QTcpServer,
    QTcpSocket,
)

from .config import APP_NAME

if TYPE_CHECKING:
    from .config import Server, TokenStore

API_SCOPE = "goauthentik.io/api"
SCOPES = f"openid profile {API_SCOPE} offline_access"
CALLBACK_PATH = "/callback"
REDIRECT_URI_REGEX = r"http://127\.0\.0\.1:\d+/callback"
LOGIN_TIMEOUT_MS = 10 * 60 * 1000
EXPIRY_MARGIN = 60  # Sekunden: Access-Token so lange vor Ablauf erneuern

NOT_LOGGED_IN = "Nicht angemeldet – bitte in den Einstellungen im Browser anmelden."
LOGIN_EXPIRED = "Anmeldung abgelaufen – bitte in den Einstellungen neu anmelden."


def authorize_endpoint(base_url: str) -> str:
    return f"{base_url}/application/o/authorize/"


def token_endpoint(base_url: str) -> str:
    return f"{base_url}/application/o/token/"


@dataclass
class OAuthTokens:
    access_token: str
    expires_at: float
    refresh_token: str
    scope: str = ""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def post_token(
    nam: QNetworkAccessManager,
    base_url: str,
    form: dict[str, str],
    cb: Callable[[OAuthTokens | None, str | None, bool], None],
) -> None:
    """POST an den Token-Endpunkt. cb(tokens, fehler, grant_ungültig)."""
    req = QNetworkRequest(QUrl(token_endpoint(base_url)))
    req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/x-www-form-urlencoded")
    req.setRawHeader(b"Accept", b"application/json")
    req.setAttribute(
        QNetworkRequest.Attribute.CacheLoadControlAttribute,
        QNetworkRequest.CacheLoadControl.AlwaysNetwork,
    )
    req.setAttribute(QNetworkRequest.Attribute.CacheSaveControlAttribute, False)
    reply = nam.post(req, QByteArray(urlencode(form).encode()))

    def done() -> None:
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        body = bytes(reply.readAll())
        err_str = reply.errorString()
        reply.deleteLater()
        if not status:
            cb(None, f"Server nicht erreichbar: {err_str}", False)
            return
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            print(f"[{APP_NAME}] Token-Endpunkt HTTP {status}: {body[:2000]!r}", file=sys.stderr)
            is_html = body.lstrip()[:15].lower().startswith((b"<!doctype", b"<html"))
            snippet = "" if is_html else _text_snippet(body)
            if status >= 500:
                msg = (
                    f"Interner Fehler im authentik-Server beim Token-Abruf (HTTP {status}). "
                    "Häufigster Grund: beim OAuth2-Provider ist kein Signaturschlüssel ausgewählt. "
                    "Sonst zeigt authentik den Grund unter Ereignisse → Logs („System exception“)."
                )
            else:
                msg = f"Unerwartete Antwort vom Token-Endpunkt (HTTP {status}) – stimmt die Server-URL?"
            cb(None, msg + (f" Antwort: {snippet}" if snippet else ""), False)
            return
        if status >= 400 or data.get("error"):
            code = str(data.get("error") or f"HTTP {status}")
            desc = str(data.get("error_description") or "")[:200]
            msg = f"Anmeldung abgelehnt: {code}" + (f" – {desc}" if desc else "")
            cb(None, msg, code == "invalid_grant")
            return
        access = data.get("access_token")
        if not access:
            cb(None, "Token-Endpunkt hat kein Access-Token geliefert.", False)
            return
        try:
            expires_in = float(data.get("expires_in") or 300)
        except (TypeError, ValueError):
            expires_in = 300.0
        cb(
            OAuthTokens(
                access_token=str(access),
                expires_at=time.time() + expires_in,
                # Ohne Rotation liefert der Server evtl. kein neues Refresh-Token
                refresh_token=str(data.get("refresh_token") or form.get("refresh_token") or ""),
                scope=str(data.get("scope") or ""),
            ),
            None,
            False,
        )

    reply.finished.connect(done)


def _text_snippet(body: bytes, limit: int = 160) -> str:
    """Kurzer Klartext aus einer (evtl. HTML-)Fehlerseite."""
    text = body.decode("utf-8", "replace")
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")


class BrowserLogin(QObject):
    """Ein Anmeldevorgang: lokaler Callback-Server, Browser öffnen, Code gegen Tokens tauschen."""

    finished = pyqtSignal(object, str)  # OAuthTokens | None, Fehlermeldung ("" = abgebrochen)

    def __init__(self, nam: QNetworkAccessManager, base_url: str, client_id: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.nam = nam
        self.base_url = base_url
        self.client_id = client_id
        self.verifier = _b64url(secrets.token_bytes(48))
        self.state = _b64url(secrets.token_bytes(24))
        self.redirect_uri = ""
        self.auth_url = ""
        self._done = False
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_connection)
        self._buffers: dict[QTcpSocket, bytes] = {}
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(lambda: self._finish(None, "Zeitüberschreitung – keine Antwort vom Browser."))

    def start(self) -> None:
        if not self._server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
            QTimer.singleShot(0, lambda: self._finish(None, f"Lokaler Port nicht verfügbar: {self._server.errorString()}"))
            return
        self.redirect_uri = f"http://127.0.0.1:{self._server.serverPort()}{CALLBACK_PATH}"
        challenge = _b64url(hashlib.sha256(self.verifier.encode()).digest())
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "scope": SCOPES,
                "state": self.state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        self.auth_url = f"{authorize_endpoint(self.base_url)}?{query}"
        self._timeout.start(LOGIN_TIMEOUT_MS)
        if not QDesktopServices.openUrl(QUrl.fromEncoded(self.auth_url.encode())):
            self._finish(None, "Browser konnte nicht geöffnet werden.")

    def cancel(self) -> None:
        self._finish(None, "")

    # --- lokaler HTTP-Server -------------------------------------------------
    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                break
            self._buffers[sock] = b""
            sock.readyRead.connect(lambda s=sock: self._on_ready(s))
            sock.disconnected.connect(lambda s=sock: self._drop(s))

    def _drop(self, sock: QTcpSocket) -> None:
        self._buffers.pop(sock, None)
        sock.deleteLater()

    def _on_ready(self, sock: QTcpSocket) -> None:
        buf = self._buffers.get(sock, b"") + bytes(sock.readAll())
        if len(buf) > 16384:
            self._respond(sock, 400, "Anfrage zu groß.")
            return
        self._buffers[sock] = buf
        if b"\r\n\r\n" not in buf and b"\n\n" not in buf:
            return
        line = buf.split(b"\n", 1)[0].decode("latin-1").strip()
        parts = line.split(" ")
        if len(parts) < 2 or parts[0] != "GET":
            self._respond(sock, 405, "Nicht erlaubt.")
            return
        url = urlparse(parts[1])
        if url.path != CALLBACK_PATH or self._done:
            self._respond(sock, 404, "Nicht gefunden.")
            return
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        if params.get("state") != self.state:
            self._respond(sock, 400, "Ungültige Anfrage (state stimmt nicht).")
            return
        if params.get("error"):
            msg = params.get("error_description") or params["error"]
            self._respond(sock, 400, f"Anmeldung abgebrochen: {msg}")
            self._finish(None, f"Anmeldung abgebrochen: {msg}")
            return
        code = params.get("code")
        if not code:
            self._respond(sock, 400, "Kein Code erhalten.")
            return
        self._respond(sock, 200, f"Anmeldung abgeschlossen. Du kannst dieses Fenster schließen und zu {APP_NAME} zurückkehren.")
        self._server.close()
        post_token(
            self.nam,
            self.base_url,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "client_id": self.client_id,
                "code_verifier": self.verifier,
            },
            self._on_tokens,
        )

    def _respond(self, sock: QTcpSocket, status: int, text: str) -> None:
        reason = {200: "OK", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed"}.get(status, "OK")
        body = (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{html.escape(APP_NAME)}</title>"
            "<style>body{font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;"
            "height:100vh;margin:0;background:#f5f5f7;color:#222}"
            "@media (prefers-color-scheme: dark){body{background:#1e1e20;color:#eee}}"
            "p{max-width:32em;text-align:center;font-size:1.15em;line-height:1.5}</style></head>"
            f"<body><p>{'✔' if status == 200 else '⚠'} {html.escape(text)}</p></body></html>"
        ).encode()
        head = (
            f"HTTP/1.1 {status} {reason}\r\n"
            "Content-Type: text/html; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        ).encode()
        sock.write(head + body)
        sock.flush()
        sock.disconnectFromHost()

    # --- Ergebnis -------------------------------------------------------------
    def _on_tokens(self, tokens: OAuthTokens | None, err: str | None, _invalid: bool) -> None:
        if tokens is None:
            self._finish(None, err or "Anmeldung fehlgeschlagen.")
            return
        granted = tokens.scope.split()
        if granted and API_SCOPE not in granted:
            self._finish(
                None,
                f"Der Provider gibt den Scope „{API_SCOPE}“ nicht frei – in authentik beim Provider "
                "das Scope-Mapping „authentik API access“ hinzufügen.",
            )
            return
        if not tokens.refresh_token:
            self._finish(
                None,
                "Kein Refresh-Token erhalten – in authentik beim Provider das Scope-Mapping "
                "„offline_access“ hinzufügen.",
            )
            return
        self._finish(tokens, "")

    def _finish(self, tokens: OAuthTokens | None, err: str) -> None:
        if self._done:
            return
        self._done = True
        self._timeout.stop()
        self._server.close()
        self.finished.emit(tokens, err)


class AuthManager(QObject):
    """Liefert für jeden Server ein gültiges Bearer-Token (API-Token oder OAuth-Access-Token)."""

    def __init__(self, store: "TokenStore", nam: QNetworkAccessManager, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.nam = nam
        self._access: dict[str, tuple[str, float]] = {}
        self._waiters: dict[str, list[Callable[[str | None, str | None], None]]] = {}

    @staticmethod
    def _refresh_key(sid: str) -> str:
        return f"{sid}/refresh"

    def has_credentials(self, server: "Server") -> bool:
        if server.auth == "oauth":
            return bool(server.client_id and self.store.get(self._refresh_key(server.id)))
        return bool(self.store.get(server.id))

    def cached_token(self, server: "Server") -> str:
        """Für Nebensächliches wie Icons: aktuelles Token ohne Netzwerkzugriff."""
        if server.auth == "oauth":
            return self._access.get(server.id, ("", 0.0))[0]
        return self.store.get(server.id)

    def get_token(self, server: "Server", cb: Callable[[str | None, str | None], None]) -> None:
        sid = server.id
        if server.auth != "oauth":
            token = self.store.get(sid)
            if token:
                cb(token, None)
            else:
                cb(None, "Für diesen Server ist noch kein API-Token hinterlegt.")
            return
        cached = self._access.get(sid)
        if cached and cached[1] - EXPIRY_MARGIN > time.time():
            cb(cached[0], None)
            return
        refresh = self.store.get(self._refresh_key(sid))
        if not refresh or not server.client_id:
            cb(None, NOT_LOGGED_IN)
            return
        if sid in self._waiters:
            self._waiters[sid].append(cb)
            return
        self._waiters[sid] = [cb]

        def done(tokens: OAuthTokens | None, err: str | None, invalid: bool) -> None:
            waiters = self._waiters.pop(sid, [])
            if tokens is not None:
                self.set_tokens(sid, tokens)
                for w in waiters:
                    w(tokens.access_token, None)
                return
            if invalid:
                # Refresh-Token abgelaufen oder widerrufen → neu anmelden
                self.forget(sid)
                err = LOGIN_EXPIRED
            for w in waiters:
                w(None, err)

        post_token(
            self.nam,
            server.base_url,
            {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": server.client_id},
            done,
        )

    def set_tokens(self, sid: str, tokens: OAuthTokens) -> None:
        self._access[sid] = (tokens.access_token, tokens.expires_at)
        if tokens.refresh_token:
            self.store.set(self._refresh_key(sid), tokens.refresh_token)

    def invalidate(self, sid: str) -> None:
        """Access-Token verwerfen (z. B. nach HTTP 401), beim nächsten Abruf erneuern."""
        self._access.pop(sid, None)

    def forget(self, sid: str) -> None:
        self._access.pop(sid, None)
        self.store.delete(self._refresh_key(sid))
