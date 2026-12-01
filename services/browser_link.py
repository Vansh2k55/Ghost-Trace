"""Local endpoint for the optional GhostTrace browser extension.

The extension reports the title and address of the active tab so that a memory
can keep its link, and flags private tabs so they are not captured.

The server listens on 127.0.0.1 only, requires the pairing token, checks the
Host header (against DNS rebinding) and rejects requests made by web pages.
Reports are held in memory; nothing is written until a screenshot is stored.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from core.privacy import REDACTED, redact_text

log = logging.getLogger(__name__)

BROWSER_PROCESSES = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"})
MAX_BODY_BYTES = 8192
MAX_URL_LENGTH = 2000
MAX_TABS = 200
TAB_LIFETIME_SECONDS = 12 * 3600
_EXTENSION_ORIGINS = ("chrome-extension://", "moz-extension://")
# Query parameters that commonly carry credentials.
_SENSITIVE_PARAMETER = re.compile(
    r"(?i)(token|key|secret|passw|pwd|auth|session|sid\b|sig|code|otp|credential|jwt|ticket)"
)
# A long unbroken mix of letters and digits is likely to be an identifier or secret.
_OPAQUE_VALUE = re.compile(r"^(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9_\-+/=.]{32,}$")


def clean_url(url: str) -> str:
    """The address with credentials removed, or an empty string if it is unusable.

    Only web addresses are kept. User names, fragments and parameters that look
    like credentials are dropped. This is best-effort, like text redaction.
    """
    try:
        parts = urlsplit(url.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return ""
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        if parts.port:
            host += f":{parts.port}"
    except ValueError:
        return ""
    query = urlencode(
        [
            (name, value)
            for name, value in parse_qsl(parts.query, keep_blank_values=True)
            if not _SENSITIVE_PARAMETER.search(name) and not _OPAQUE_VALUE.match(value)
        ]
    )
    cleaned = urlunsplit((parts.scheme, host, parts.path, query, ""))
    if len(cleaned) > MAX_URL_LENGTH or REDACTED in redact_text(cleaned):
        cleaned = urlunsplit((parts.scheme, host, "", "", ""))
    return cleaned


@dataclass(frozen=True)
class Tab:
    url: str
    private: bool
    seen_at: float


class TabRegistry:
    """Recently reported tabs, looked up by the title of a browser window."""

    def __init__(self) -> None:
        self._tabs: OrderedDict[str, Tab] = OrderedDict()
        self._lock = threading.Lock()

    def report(self, title: str, url: str, private: bool, now: float | None = None) -> None:
        title = title.strip()
        if not title:
            return
        now = time.time() if now is None else now
        with self._lock:
            # Addresses of private tabs are never kept.
            self._tabs[title] = Tab("" if private else clean_url(url), private, now)
            self._tabs.move_to_end(title)
            while len(self._tabs) > MAX_TABS:
                self._tabs.popitem(last=False)

    def lookup(self, process_name: str, window_title: str, now: float | None = None) -> Tab | None:
        """The tab shown in a window titled "<tab title> - <browser name>".

        A private tab wins over a normal one with the same title.
        """
        if process_name.lower() not in BROWSER_PROCESSES:
            return None
        now = time.time() if now is None else now
        with self._lock:
            matches = [
                (len(title), tab)
                for title, tab in self._tabs.items()
                if now - tab.seen_at <= TAB_LIFETIME_SECONDS
                and (window_title == title or window_title.startswith((title + " - ", title + " — ")))
            ]
        if not matches:
            return None
        private = [tab for _, tab in matches if tab.private]
        return private[0] if private else max(matches, key=lambda match: match[0])[1]

    def clear(self) -> None:
        with self._lock:
            self._tabs.clear()


class BrowserLinkServer:
    def __init__(self, registry: TabRegistry, port: int, token: str) -> None:
        """Raises OSError if the port is unavailable. Port 0 picks a free one."""
        if not token:
            raise ValueError("A pairing token is required")
        self.token = token
        self.requested_port = port
        self._server = _Server(("127.0.0.1", port), _handler(registry, token))
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="browser-link", daemon=True
        )
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse would let a second program share the port.
    allow_reuse_address = False


def _handler(registry: TabRegistry, token: str) -> type[BaseHTTPRequestHandler]:
    expected = f"Bearer {token}".encode()

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def do_POST(self) -> None:
            port = self.server.server_address[1]
            origin = self.headers.get("Origin", "")
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return self._reply(403)
            if origin and not origin.startswith(_EXTENSION_ORIGINS):
                return self._reply(403)
            supplied = self.headers.get("Authorization", "").encode("utf-8", "replace")
            if not hmac.compare_digest(supplied, expected):
                return self._reply(401)
            if self.path != "/tab":
                return self._reply(404)
            try:
                length = int(self.headers.get("Content-Length", ""))
                if not 0 < length <= MAX_BODY_BYTES:
                    return self._reply(413)
                body = json.loads(self.rfile.read(length))
                title, url, private = body["title"], body.get("url", ""), body["private"]
                if not (isinstance(title, str) and isinstance(url, str)
                        and isinstance(private, bool)):
                    return self._reply(400)
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._reply(400)
            registry.report(title, url, private)
            self._reply(204)

        def _reply(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass  # request details are not logged

    return Handler
