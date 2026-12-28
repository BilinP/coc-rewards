"""Sources the crawler reads. Each yields (page_url, text) pairs to scan."""
from __future__ import annotations

import base64
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Iterable
from urllib.parse import quote

from .fetch import Fetcher, FetchError

log = logging.getLogger(__name__)

Page = tuple[str, str]


def _get_or_skip(fetcher, url: str, source: str, store=None):
    """Fetch one page; on failure log (and record in the health report) and return None so
    other pages still run."""
    try:
        return fetcher.get(url)
    except FetchError as e:
        log.warning("%s: skipped %s", source, e)
        if store is not None and hasattr(store, "record_check"):
            store.record_check(url, ok=False, error=str(e))
        return None


@dataclass
class Source:
    name: str
    official: bool

    def pages(self, fetcher: Fetcher, store) -> Iterable[Page]:  # pragma: no cover
        raise NotImplementedError


# --- Fan sites that collect reward links -------------------------------------
# The only fan sites that still add new voucher links (Wayback history check, 2025 to
# Dec 2026). Six others (buffbuff, 360-reader, oyungunlugu, ldplayer, sportsdunia,
# allthings.how) stopped adding links by mid-2026 and were dropped. All of them allow
# crawling in robots.txt. Each different website counts as one vote towards MIN_SOURCES.
DEFAULT_AGGREGATORS = [
    "https://brawlnetwork.com/coc-rewards/",  # dates each link ("Added: ..."); 13 new in Dec 2026
    "https://gamingonphone.com/guides/clash-of-clans-free-rewards-and-how-to-claim-them/",  # steady since 2025
    "https://shortandsweetinfo.com/clash-of-clans/claim-a-reward-in-clash-of-clans",  # steady since 2025
    # Added after a 100-site sweep (2026-12-28): updated Dec 26, the only other site with all
    # 13 Clashmas links, plus a Villager's Gift Study Soup. robots.txt allows crawling.
    "https://keygold.gg/blog/detail/clash-of-clans-codes",
    # Added 2026-12-28 at the user's request: its page data gives each reward an end date
    # (expires_at) and an added date (created_at). robots.txt allows User-agent: *.
    "https://clashloot.gg/coc/codes",
]


@dataclass
class WebPages(Source):
    name: str = "fan-sites"
    official: bool = False
    urls: list[str] = field(default_factory=lambda: list(DEFAULT_AGGREGATORS))

    def pages(self, fetcher, store):
        for url in self.urls:
            text = _get_or_skip(fetcher, url, self.name, store)
            if text is not None:
                yield url, text


# --- Reddit official API (optional, needs a script app) ----------------------
@dataclass
class Reddit(Source):
    client_id: str = ""
    client_secret: str = ""
    user_agent: str = "linux:coc-rewards:1.0"
    subreddits: list[str] = field(default_factory=lambda: ["ClashOfClans"])
    name: str = "reddit"
    official: bool = False

    def _token(self, fetcher) -> str:
        auth = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        body = fetcher.post("https://www.reddit.com/api/v1/access_token",
                            b"grant_type=client_credentials",
                            {"Authorization": f"Basic {auth}", "User-Agent": self.user_agent,
                             "Content-Type": "application/x-www-form-urlencoded"})
        return json.loads(body)["access_token"]

    def pages(self, fetcher, store):
        headers = {"Authorization": f"bearer {self._token(fetcher)}", "User-Agent": self.user_agent}
        q = quote('"link.clashofclans.com" OR "action=voucher"')
        for sub in self.subreddits:
            for path in (f"r/{sub}/new?limit=100",
                         f"r/{sub}/search?q={q}&restrict_sr=1&sort=new&limit=50"):
                data = json.loads(fetcher.get(f"https://oauth.reddit.com/{path}&raw_json=1",
                                              headers=headers, check_robots=False))
                yield from reddit_posts(data)


def reddit_posts(listing: dict) -> list[Page]:
    out = []
    for child in listing.get("data", {}).get("children", []):
        d = child.get("data", {})
        text = "\n".join(str(d.get(k, "")) for k in ("title", "selftext", "url"))
        out.append((f"https://www.reddit.com{d.get('permalink', '')}", text))
    return out
