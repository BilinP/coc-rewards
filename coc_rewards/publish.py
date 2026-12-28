"""Build the rewards feed and commit the API files to a GitHub repo when they change."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
from datetime import date, timedelta
from urllib.parse import urlparse
import urllib.error
import urllib.request
from urllib.parse import quote

log = logging.getLogger(__name__)


def source_count(v: dict) -> int:
    """Number of different websites that list this link (www. ignored)."""
    hosts = {(urlparse(s["url"]).hostname or s["name"]).lower().removeprefix("www.")
             for s in v["sources"]}
    return len(hosts)


GONE_DAYS = 2  # a link no site has listed for this many days counts as removed


def link_status(v: dict, today: date) -> str:
    """'expired'  - a page marks it expired, or its end date has passed
    'removed'  - no source page has listed it for GONE_DAYS days (sites delete dead links;
                 every page is re-read each hour, so this is checked many times a day)
    'active'   - still listed and a page gives an end date that hasn't passed
    'listed'   - still listed, no end date known (Supercell's own pages don't say)"""
    try:
        if v.get("expired") or (v.get("expires") and date.fromisoformat(v["expires"]) < today):
            return "expired"
        if date.fromisoformat(v["last_seen"][:10]) < today - timedelta(days=GONE_DAYS):
            return "removed"
    except ValueError:
        pass
    return "active" if v.get("expires") else "listed"


def why_trusted(v: dict, min_sources: int, fresh_days: int, today: date) -> str | None:
    """Reason a link may be published, or None if it should be held back.

    - "official": seen on a Supercell-run source
    - "agreed":   listed by at least min_sources different websites
    - "fresh":    one site says it was added within the last fresh_days days, or the
                  crawler found it after its first run (so it is new) within fresh_days
    """
    if link_status(v, today) in ("expired", "removed"):
        return None
    if v["official"]:
        return "official"
    if v.get("expires"):
        return "end_date"  # a site gives an end date still in the future
    if source_count(v) >= min_sources:
        return "agreed"
    if fresh_days > 0:
        since = today - timedelta(days=fresh_days)
        try:
            if v.get("posted") and date.fromisoformat(v["posted"]) >= since:
                return "fresh"
            if not v.get("baseline", True) and date.fromisoformat(v["first_seen"][:10]) >= since:
                return "fresh"
        except ValueError:
            pass
    return None


def build_feed(vouchers: list[dict], min_sources: int = 1, fresh_days: int = 0,
               today: date | None = None, include_inactive: bool = False) -> str:
    """Deterministic JSON: same vouchers (and same day) -> byte-identical file."""
    today = today or date.today()
    items = []
    for v in vouchers:
        trusted = why_trusted(v, min_sources, fresh_days, today)
        if trusted is None and not include_inactive:
            continue
        items.append({
            "kind": v.get("kind", "voucher"),
            "code": v["code"],
            "url": v["url"],
            "label": v["label"],
            "official": v["official"],
            "posted": v.get("posted", ""),
            "expires": v.get("expires", ""),
            "status": link_status(v, today),
            "first_seen": v["first_seen"],
            "new_since_start": not v.get("baseline", True),
            "source_count": source_count(v),
            "trusted": trusted,
            "sources": sorted(v["sources"], key=lambda s: (s["name"], s["url"])),
        })
        if include_inactive:  # local file only: the published one stays the same hour to hour
            items[-1]["last_seen"] = v["last_seen"]
    # Links with a known "added" date first (newest first), then undated ones by first_seen.
    # (Undated links found on the first run may be old: first_seen is only when we saw them.)
    items.sort(key=lambda i: (bool(i["posted"]), i["posted"], i["first_seen"], i["code"]),
               reverse=True)
    feed = {
        "schema": 1,
        "about": "Clash of Clans reward (voucher) links found on public pages. "
                 "kind 'voucher' = link.clashofclans.com voucher link, 'store_gift' = Supercell "
                 "Store free-gift product. 'posted' = date the source page says it was added "
                 "(empty if unknown). 'expires' = end date a page gives (empty if none). "
                 "'status': 'active' (end date not passed), 'listed' (still on a site, no end "
                 "date known), 'expired' or 'removed' (no site has listed it for "
                 f"{GONE_DAYS} days); expired and removed links are never listed here. "
                 "Supercell has no public way to check a voucher, so a listed link may still "
                 "be used up or already claimed. A link is listed if a page gives a future end "
                 f"date ('end_date'), at least {min_sources} different websites list it "
                 f"('agreed'), or it was added in the last {fresh_days} days ('fresh'); see "
                 "'trusted'.",
        "min_sources": min_sources,
        "fresh_days": fresh_days,
        "count": len(items),
        "vouchers": items,
    }
    return json.dumps(feed, indent=2, ensure_ascii=False) + "\n"


def git_blob_sha(content: str) -> str:
    """The sha git gives a file with this content (to skip unchanged files)."""
    data = content.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class GitHubPublisher:
    """Commits all API files to a GitHub repo in ONE commit, only when something changed.

    Needs a fine-grained token with "Contents: Read and write" on that repo only."""

    def __init__(self, token: str, repo: str, branch: str = "main",
                 api: str = "https://api.github.com", purge_cdn: bool = True):
        self.token, self.repo, self.branch, self.api = token, repo, branch, api
        self.purge_cdn = purge_cdn

    def _req(self, method: str, url: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "coc-rewards-crawler",
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read() or b"{}")

    def _repo(self, path: str) -> str:
        return f"{self.api}/repos/{self.repo}/{path}"

    def _init_empty_repo(self, files: dict[str, str], message: str):
        """A brand-new repo has no commits, which the tree API can't build on: create the
        first file with the contents API, then the rest go in the next commit."""
        path = sorted(files)[0]
        self._req("PUT", self._repo(f"contents/{quote(path)}"), {
            "message": message, "branch": self.branch,
            "content": base64.b64encode(files[path].encode("utf-8")).decode()})

    def publish(self, files: dict[str, str], message: str) -> bool:
        """Commit every changed file in one commit. Returns True if a commit was made."""
        ref_url = self._repo(f"git/ref/heads/{quote(self.branch)}")
        try:
            head = self._req("GET", ref_url)["object"]["sha"]
        except urllib.error.HTTPError as e:
            if e.code not in (404, 409):  # 409: repository is empty
                raise
            self._init_empty_repo(files, message)
            head = self._req("GET", ref_url)["object"]["sha"]
        base_tree = self._req("GET", self._repo(f"git/commits/{head}"))["tree"]["sha"]
        tree = self._req("GET", self._repo(f"git/trees/{base_tree}?recursive=1"))
        have = {t["path"]: t["sha"] for t in tree.get("tree", []) if t.get("type") == "blob"}
        changed = {p: c for p, c in files.items() if have.get(p) != git_blob_sha(c)}
        if not changed:
            log.info("github: nothing changed, no commit")
            return False
        new_tree = self._req("POST", self._repo("git/trees"), {
            "base_tree": base_tree,
            "tree": [{"path": p, "mode": "100644", "type": "blob", "content": c}
                     for p, c in sorted(changed.items())]})
        commit = self._req("POST", self._repo("git/commits"), {
            "message": message, "tree": new_tree["sha"], "parents": [head]})
        self._req("PATCH", self._repo(f"git/refs/heads/{quote(self.branch)}"),
                  {"sha": commit["sha"]})
        log.info("github: committed %d file(s) to %s", len(changed), self.repo)
        if self.purge_cdn:
            self._purge(sorted(changed))
        return True

    def _purge(self, paths: list[str]):
        """Ask jsDelivr's free CDN to drop its cached copy, so readers see the update soon.
        Best effort: a failure here never matters."""
        for p in paths:
            url = f"https://purge.jsdelivr.net/gh/{self.repo}@{self.branch}/{p}"
            try:
                urllib.request.urlopen(urllib.request.Request(
                    url, headers={"User-Agent": "coc-rewards-crawler"}), timeout=15).read()
            except Exception as e:  # noqa: BLE001
                log.debug("jsdelivr purge %s: %s", p, e)
