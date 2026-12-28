"""Entry point: crawl all sources, save to SQLite + rewards.json, upload to GitHub."""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import time

from .extract import find_links
from .fetch import Fetcher, FetchError
from .api import build_api, data_hash
from .publish import GitHubPublisher, build_feed
from .store import now_iso
from .sources import DEFAULT_AGGREGATORS, Reddit, Source, WebPages
from .store import Store

log = logging.getLogger("coc_rewards")


def env_list(name: str, default: list[str], env=None) -> list[str]:
    raw = (os.environ if env is None else env).get(name, "").strip()
    return [x.strip() for x in raw.split(",") if x.strip()] if raw else list(default)


def build_sources(env=os.environ) -> list[Source]:
    # The Supercell blog and YouTube were removed: a scan of all 388 Clash of Clans blog
    # posts found no voucher links, and video descriptions didn't add any either.
    enabled = set(env_list("SOURCES", ["fansites", "reddit"], env))
    out: list[Source] = []
    if "fansites" in enabled:
        out.append(WebPages(urls=env_list("FANSITE_URLS", DEFAULT_AGGREGATORS, env)))
    if "reddit" in enabled and env.get("REDDIT_CLIENT_ID") and env.get("REDDIT_CLIENT_SECRET"):
        out.append(Reddit(client_id=env["REDDIT_CLIENT_ID"],
                          client_secret=env["REDDIT_CLIENT_SECRET"],
                          user_agent=env.get("REDDIT_USER_AGENT", "linux:coc-rewards:1.0"),
                          subreddits=env_list("REDDIT_SUBREDDITS", ["ClashOfClans"], env)))
    return out


def scan(source: Source, fetcher: Fetcher, store: Store) -> tuple[int, int]:
    """Scan one source. Returns (links seen, new links). Raises nothing per page."""
    seen = new = 0
    pages = source.pages(fetcher, store)
    while True:
        try:
            page_url, text = next(pages)
        except StopIteration:
            break
        except FetchError as e:
            log.warning("%s: %s", source.name, e)
            continue  # generator may be finished after an error; loop ends on StopIteration
        vouchers = find_links(text)
        page_new = 0
        page_added = 0  # links this page didn't list before (even if another site did)
        for v in vouchers:
            seen += 1
            page_added += not store.listed_on(v.code, page_url)
            page_new += store.add_voucher(v.code, v.url, v.label, source.name, page_url,
                                          source.official, posted=v.posted, kind=v.kind,
                                          expires=v.expires, expired=v.expired)
        new += page_new
        if isinstance(source, WebPages):
            # A page's own "new" only counts once the first run is over (before that,
            # everything looks new).
            store.record_check(page_url, ok=True, links=len(vouchers),
                               new=0 if store.first_run else page_added)
    return seen, new


def build_site(store: Store, min_sources: int, fresh_days: int, base_url: str = "") -> dict[str, str]:
    """All API files. 'updated' only moves when the data itself changes."""
    vouchers = store.vouchers()
    health = store.health()
    files = build_api(vouchers, min_sources, fresh_days, store.get_meta("updated"), base_url,
                      health=health)
    digest = data_hash(files)
    if digest != store.get_meta("data_hash"):
        store.set_meta("data_hash", digest)
        store.set_meta("updated", now_iso())
        files = build_api(vouchers, min_sources, fresh_days, store.get_meta("updated"), base_url,
                          health=health)
    return files


def _write(path: str, content: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)


def run_once(store: Store, fetcher: Fetcher, sources: list[Source], feed_path: str,
             publisher: GitHubPublisher | None, min_sources: int = 1, fresh_days: int = 0,
             base_url: str = "") -> dict:
    summary = {}
    for src in sources:
        try:
            seen, new = scan(src, fetcher, store)
            summary[src.name] = {"seen": seen, "new": new}
            log.info("%s: %d voucher links seen, %d new", src.name, seen, new)
        except Exception as e:  # one broken source must not stop the others
            summary[src.name] = {"error": str(e)}
            log.exception("%s failed", src.name)
    # The first run only counts as done once a source actually returned links, so a run
    # where every site failed doesn't make every later link look "new".
    if any(isinstance(s, dict) and s.get("seen") for s in summary.values()):
        store.finish_run()
    everything = build_feed(store.vouchers(), include_inactive=True)  # local only, for checking
    feed = build_feed(store.vouchers(), min_sources, fresh_days)
    _write(feed_path, feed)
    _write(feed_path.replace(".json", "_all.json"), everything)
    site = build_site(store, min_sources, fresh_days, base_url)
    out_dir = os.path.dirname(feed_path) or "."
    for path, content in site.items():  # same files as on GitHub, under data/site/
        _write(os.path.join(out_dir, "site", path), content)
    summary["published"] = json.loads(feed)["count"]
    summary["held_back"] = json.loads(everything)["count"] - summary["published"]
    total_new = sum(s.get("new", 0) for s in summary.values() if isinstance(s, dict))
    if publisher:
        try:
            msg = f"rewards: {total_new} new link(s)" if total_new else "rewards: update"
            summary["github"] = "committed" if publisher.publish(site, msg) else "unchanged"
        except Exception as e:
            summary["github"] = f"error: {e}"
            log.error("github upload failed: %s", e)
    else:
        summary["github"] = "dry-run (no GITHUB_TOKEN)"
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--once", action="store_true", help="run one crawl and exit")
    ap.add_argument("--data", default=os.environ.get("DATA_DIR", "/data"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    os.makedirs(args.data, exist_ok=True)
    interval = int(os.environ.get("INTERVAL_SECONDS", "3600"))
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    publisher = None
    if token and os.environ.get("GITHUB_REPO"):
        publisher = GitHubPublisher(token, os.environ["GITHUB_REPO"],
                                    os.environ.get("GITHUB_BRANCH", "main"))
    repo = os.environ.get("GITHUB_REPO", "").strip()
    branch = os.environ.get("GITHUB_BRANCH", "main")
    base_url = os.environ.get("API_BASE_URL", "").strip() or (
        f"https://raw.githubusercontent.com/{repo}/{branch}" if repo else "")
    fetcher = Fetcher(delay=float(os.environ.get("PER_HOST_DELAY", "5")))
    store = Store(os.path.join(args.data, "rewards.sqlite"))
    feed_path = os.path.join(args.data, "rewards.json")
    sources = build_sources()
    log.info("sources: %s; upload: %s", ", ".join(s.name for s in sources),
             os.environ.get("GITHUB_REPO") if publisher else "off (dry run)")

    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    while True:
        summary = run_once(store, fetcher, sources, feed_path, publisher,
                           int(os.environ.get("MIN_SOURCES", "3")),
                           int(os.environ.get("FRESH_DAYS", "7")), base_url)
        log.info("run done: %s", summary)
        if args.once or stop["flag"]:
            break
        for _ in range(interval):
            if stop["flag"]:
                break
            time.sleep(1)
        if stop["flag"]:
            break
    store.close()


if __name__ == "__main__":
    main()
