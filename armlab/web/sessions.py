"""Credentials for a loopback panel. Browser sessions and operator tabs live in memory."""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from dataclasses import dataclass

PANEL_HEADER = "X-Armlab-Panel-Key"
TAB_HEADER = "X-Armlab-Tab"
BROWSER_HEADER = "X-Armlab-Browser"
SUBPROTOCOL = "armlab.v1"
PANEL_PROTOCOL = 1
PAIR_TTL_S = 90
SESSION_IDLE_S = 12 * 60 * 60
LOOPBACK_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?")


def loopback_host(host: str) -> bool:
    match = LOOPBACK_HOST.fullmatch(host.lower())
    return bool(match and (match[1] is None or 1 <= int(match[1]) <= 65535))


@dataclass
class Browser:
    host: str
    touched: float
    proof: str


@dataclass
class Tab:
    browser: Browser
    touched: float
    sockets: int = 0


class PanelSessions:
    """The ASGI event loop owns this state. The local key grants pairing, not robot control."""

    def __init__(self) -> None:
        self.key = secrets.token_urlsafe(32)
        self.cookie_prefix = "armlab_" + secrets.token_hex(8)
        self.tickets: dict[str, tuple[str, float]] = {}
        self.browsers: dict[str, Browser] = {}
        self.tabs: dict[str, Tab] = {}
        self.operator: Tab | None = None

    def local(self, supplied: str, origin: str | None) -> bool:
        return origin is None and secrets.compare_digest(supplied.encode(), self.key.encode())

    def cookie_name(self, host: str) -> str:
        # Browser cookie storage ignores ports. One agent can have several forwarded ports.
        fingerprint = hashlib.sha256(host.lower().encode()).hexdigest()[:16]
        return f"{self.cookie_prefix}_{fingerprint}"

    def issue(self, host: str) -> str:
        now = time.monotonic()
        self.tickets = {code: entry for code, entry in self.tickets.items() if now < entry[1]}
        if len(self.tickets) >= 32:
            self.tickets.pop(next(iter(self.tickets)))
        code = secrets.token_urlsafe(32)
        self.tickets[code] = (host.lower(), now + PAIR_TTL_S)
        return code

    def pair(self, code: str, host: str, cookie: str) -> str | None:
        entry = self.tickets.get(code)
        now = time.monotonic()
        if entry is None or entry[0] != host.lower() or now >= entry[1]:
            return None
        if self.browser(cookie, host) is not None:
            del self.tickets[code]
            return cookie
        self.browsers = {
            key: browser
            for key, browser in self.browsers.items()
            if now - browser.touched < SESSION_IDLE_S
        }
        if len(self.browsers) >= 32:
            return None
        del self.tickets[code]
        cookie = secrets.token_urlsafe(32)
        self.browsers[cookie] = Browser(host.lower(), now, secrets.token_urlsafe(32))
        return cookie

    def browser(self, cookie: str, host: str) -> Browser | None:
        browser = self.browsers.get(cookie)
        if browser is None or browser.host != host.lower():
            return None
        if time.monotonic() - browser.touched >= SESSION_IDLE_S:
            return None
        return browser

    def new_tab(self, browser: Browser) -> str | None:
        now = time.monotonic()
        self.tabs = {
            token: tab
            for token, tab in self.tabs.items()
            if tab.sockets or now - tab.touched < SESSION_IDLE_S
        }
        if len(self.tabs) >= 128:
            return None
        token = secrets.token_urlsafe(32)
        self.tabs[token] = Tab(browser, now)
        return token

    def tab(self, token: str, browser: Browser | None) -> Tab | None:
        tab = self.tabs.get(token)
        if tab is None or tab.browser is not browser:
            return None
        if time.monotonic() - tab.touched >= SESSION_IDLE_S:
            return None
        return tab

    @staticmethod
    def touch(tab: Tab) -> None:
        tab.touched = tab.browser.touched = time.monotonic()

    def controls(self, tab: Tab) -> bool:
        return self.operator is tab and tab.sockets > 0

    def take(self, tab: Tab) -> bool:
        if not tab.sockets or (
            self.operator is not None and self.controls(self.operator) and self.operator is not tab
        ):
            return False
        self.operator = tab
        return True

    def clear(self) -> None:
        self.operator = None
        self.tabs.clear()
        self.browsers.clear()
        self.tickets.clear()
