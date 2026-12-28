"""Polite HTTP fetching: robots.txt, per-host delay, size and time limits."""
from __future__ import annotations

import logging
import re
import time
import urllib.error
import urllib.request
import urllib.robotparser
from urllib.parse import urlparse

log = logging.getLogger(__name__)

USER_AGENT = "coc-rewards-crawler/1.0 (+https://github.com/BilinP/coc-rewards)"
MAX_BYTES = 3_000_000


class FetchError(Exception):
    pass


def redact(url: str) -> str:
    """Hide API keys/tokens in URLs before they reach logs."""
    return re.sub(r"(?i)((?:key|token|secret)=)[^&]+", r"\1***", url)


class Fetcher:
    def __init__(self, user_agent: str = USER_AGENT, delay: float = 5.0, timeout: float = 30.0,
                 respect_robots: bool = True):
        self.user_agent = user_agent
        self.delay = delay
        self.timeout = timeout
        self.respect_robots = respect_robots
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._last: dict[str, float] = {}

    # -- robots -------------------------------------------------------------
    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        p = urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                body, status = self._raw(origin + "/robots.txt", allow_error=True)
                if status >= 400:
                    rp = None  # no robots.txt (or unreadable) -> allowed
                else:
                    rp.parse(body.decode("utf-8", "replace").splitlines())
            except FetchError:
                rp = None
            self._robots[origin] = rp
        rp = self._robots[origin]
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    # -- fetching -----------------------------------------------------------
    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            gap = time.monotonic() - last
            if gap < self.delay:
                time.sleep(self.delay - gap)
        self._last[host] = time.monotonic()

    def _raw(self, url: str, data: bytes | None = None, headers: dict | None = None,
             allow_error: bool = False, method: str | None = None) -> tuple[bytes, int]:
        self._wait(urlparse(url).netloc)
        h = {"User-Agent": self.user_agent, "Accept-Language": "en"}
        h.update(headers or {})
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read(MAX_BYTES), resp.status
        except urllib.error.HTTPError as e:
            if allow_error:
                return b"", e.code
            raise FetchError(f"HTTP {e.code} for {redact(url)}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise FetchError(f"{type(e).__name__} for {redact(url)}: {e}") from e

    def get(self, url: str, headers: dict | None = None, check_robots: bool = True) -> str:
        """GET a page. check_robots=False only for official APIs, not pages."""
        if check_robots and not self.allowed(url):
            raise FetchError(f"robots.txt disallows {url}")
        body, _ = self._raw(url, headers=headers)
        return body.decode("utf-8", "replace")

    def post(self, url: str, data: bytes, headers: dict | None = None) -> str:
        body, _ = self._raw(url, data=data, headers=headers, method="POST")
        return body.decode("utf-8", "replace")

