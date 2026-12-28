"""Static JSON API: the files the crawler publishes under api/v1/ in the GitHub repo.

Every file is deterministic (same data on the same day -> byte-identical file), so the
crawler only commits when something really changed.

    api/v1/index.json        what's here, counts, when the data last changed
    api/v1/rewards.json      every live, trusted link (vouchers + store gifts), newest first
    api/v1/active.json       live links with a known end date, ending soonest first
    api/v1/vouchers.json     live voucher links only
    api/v1/store-gifts.json  live Supercell Store gifts only
    api/v1/history.json      every link ever found, with status (expired/removed too)
    api/v1/schema.json       JSON Schema for one reward item
"""
from __future__ import annotations

import hashlib
import json
from datetime import date

from .publish import build_feed

API_VERSION = 1
PREFIX = f"api/v{API_VERSION}"
ENDPOINTS = {
    "rewards": "Every live, trusted reward link (vouchers and store gifts), newest first.",
    "active": "Live links with a known end date that hasn't passed, ending soonest first.",
    "vouchers": "Live voucher links only (open in the game).",
    "store-gifts": "Live Supercell Store gifts only (claim with a Supercell ID).",
    "history": "Every link ever found, including expired and removed ones.",
}

ITEM_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "schema.json",
    "title": "Clash of Clans reward link",
    "type": "object",
    "required": ["kind", "code", "url", "label", "posted", "expires", "status",
                 "first_seen", "source_count", "trusted", "sources"],
    "properties": {
        "kind": {"enum": ["voucher", "store_gift"],
                 "description": "voucher = opens in the game; store_gift = Supercell Store item"},
        "code": {"type": "string",
                 "description": "Stable id: voucher UUID, or 'store-<id>' for a store gift"},
        "url": {"type": "string", "format": "uri",
                "description": "Clean official link, rebuilt from the code"},
        "label": {"type": "string", "description": "Reward as the source site describes it"},
        "official": {"type": "boolean"},
        "posted": {"type": "string", "description": "YYYY-MM-DD a site says it was added, or ''"},
        "expires": {"type": "string", "description": "YYYY-MM-DD end date a site gives, or ''"},
        "status": {"enum": ["active", "listed", "expired", "removed"],
                   "description": "active = end date not passed; listed = on a site, no end "
                                  "date; expired = marked expired or end date passed; "
                                  "removed = no site has listed it for 2 days"},
        "first_seen": {"type": "string", "description": "When the crawler first found it (UTC)"},
        "last_seen": {"type": "string",
                      "description": "history.json only: last day a site listed it (YYYY-MM-DD)"},
        "new_since_start": {"type": "boolean"},
        "source_count": {"type": "integer", "description": "Number of different websites"},
        "trusted": {"enum": ["official", "end_date", "agreed", "fresh", None],
                    "description": "Why it is listed; null in history.json when it isn't"},
        "sources": {"type": "array", "items": {
            "type": "object", "properties": {"name": {"type": "string"},
                                             "url": {"type": "string"}}}},
    },
}


def _dump(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def _wrap(name: str, items: list[dict], updated: str) -> str:
    return _dump({
        "api_version": API_VERSION,
        "endpoint": name,
        "description": ENDPOINTS[name],
        "updated": updated,
        "count": len(items),
        "data": items,
    })


def build_api(vouchers: list[dict], min_sources: int, fresh_days: int, updated: str,
              base_url: str = "", today: date | None = None) -> dict[str, str]:
    """{repo path: file content} for every API file. `updated` = when the data last changed."""
    today = today or date.today()
    live = json.loads(build_feed(vouchers, min_sources, fresh_days, today))["vouchers"]
    hist = json.loads(build_feed(vouchers, today=today, include_inactive=True))["vouchers"]
    for v in hist:  # date only, so history.json changes at most once a day per link
        v["last_seen"] = v.get("last_seen", "")[:10]
        if v["status"] in ("expired", "removed"):
            v["trusted"] = None
    active = sorted((v for v in live if v["status"] == "active"),
                    key=lambda v: (v["expires"], v["code"]))
    lists = {
        "rewards": live,
        "active": active,
        "vouchers": [v for v in live if v["kind"] == "voucher"],
        "store-gifts": [v for v in live if v["kind"] == "store_gift"],
        "history": hist,
    }
    files = {f"{PREFIX}/{name}.json": _wrap(name, items, updated) for name, items in lists.items()}
    files[f"{PREFIX}/schema.json"] = _dump(ITEM_SCHEMA)
    base = base_url.rstrip("/")
    files[f"{PREFIX}/index.json"] = _dump({
        "api_version": API_VERSION,
        "name": "Clash of Clans reward links",
        "updated": updated,
        "rules": {"min_sources": min_sources, "fresh_days": fresh_days},
        "counts": {name: len(items) for name, items in lists.items()},
        "endpoints": {name: {"url": f"{base}/{PREFIX}/{name}.json" if base else f"{name}.json",
                             "description": desc} for name, desc in ENDPOINTS.items()},
        "schema": f"{base}/{PREFIX}/schema.json" if base else "schema.json",
        "docs": f"{base}/API.md" if base else "../../API.md",
        "note": "Supercell has no public way to check a voucher: a listed link may already be "
                "used up. Only the game can tell.",
    })
    # Kept for older readers of the first layout.
    files["rewards.json"] = build_feed(vouchers, min_sources, fresh_days, today)
    return files


def data_hash(files: dict[str, str]) -> str:
    """Hash of the data (ignores the 'updated' stamp), to tell if anything changed."""
    h = hashlib.sha256()
    for path in sorted(files):
        body = files[path]
        try:
            obj = json.loads(body)
            if isinstance(obj, dict):
                obj.pop("updated", None)
            body = json.dumps(obj, sort_keys=True)
        except ValueError:
            pass
        h.update(path.encode() + b"\0" + body.encode() + b"\0")
    return h.hexdigest()
