"""SQLite history of found vouchers and read pages."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


SCHEMA = """
CREATE TABLE IF NOT EXISTS vouchers (
  code TEXT PRIMARY KEY,
  url TEXT NOT NULL,
  label TEXT NOT NULL DEFAULT '',
  official INTEGER NOT NULL DEFAULT 0,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  sources TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS pages (url TEXT PRIMARY KEY, first_fetched TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(vouchers)")}
        if "posted" not in cols:  # migrate older databases
            self.db.execute("ALTER TABLE vouchers ADD COLUMN posted TEXT NOT NULL DEFAULT ''")
        if "kind" not in cols:
            self.db.execute("ALTER TABLE vouchers ADD COLUMN kind TEXT NOT NULL DEFAULT 'voucher'")
        if "expires" not in cols:  # end date a page gives, '' if none
            self.db.execute("ALTER TABLE vouchers ADD COLUMN expires TEXT NOT NULL DEFAULT ''")
        if "expired" not in cols:  # 1 = a page marks it expired
            self.db.execute("ALTER TABLE vouchers ADD COLUMN expired INTEGER NOT NULL DEFAULT 0")
        if "baseline" not in cols:  # 1 = already on the sites when the crawler first ran
            self.db.execute("ALTER TABLE vouchers ADD COLUMN baseline INTEGER NOT NULL DEFAULT 1")
        self.db.commit()

    def close(self):
        self.db.close()

    # vouchers
    def add_voucher(self, code, url, label, source_name, page_url, official, when=None,
                    posted: str = "", kind: str = "voucher", expires: str = "",
                    expired: bool = False) -> bool:
        """Insert or update; returns True if the code is new."""
        when = when or now_iso()
        row = self.db.execute("SELECT * FROM vouchers WHERE code=?", (code,)).fetchone()
        src = {"name": source_name, "url": page_url}
        if row is None:
            self.db.execute(
                "INSERT INTO vouchers (code, url, label, official, first_seen, last_seen, sources,"
                " posted, kind, baseline, expires, expired) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (code, url, label, int(official), when, when, json.dumps([src]), posted, kind,
                 int(self.first_run), expires, int(expired)))
            self.db.commit()
            return True
        sources = json.loads(row["sources"])
        if src not in sources:
            sources.append(src)
        new_label = row["label"] if row["label"] and not official else (label or row["label"])
        # keep the earliest date any page gives for when the link was added
        dates = [d for d in (row["posted"], posted) if d]
        # earliest end date any page gives; once any page marks it expired, it stays expired
        ends = [d for d in (row["expires"], expires) if d]
        self.db.execute(
            "UPDATE vouchers SET last_seen=?, sources=?, official=?, label=?, posted=?, expires=?,"
            " expired=? WHERE code=?",
            (when, json.dumps(sources), int(official or row["official"]), new_label,
             min(dates) if dates else "", min(ends) if ends else "",
             int(expired or row["expired"]), code))
        self.db.commit()
        return False

    def vouchers(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM vouchers").fetchall()
        return [{**dict(r), "official": bool(r["official"]), "baseline": bool(r["baseline"]),
                 "expired": bool(r["expired"]),
                 "sources": json.loads(r["sources"])} for r in rows]

    # runs: links found on the first complete run are "baseline" (age unknown); links that
    # appear later were added to a site since then, so first_seen is a real "added" time.
    @property
    def first_run(self) -> bool:
        return self.db.execute("SELECT 1 FROM meta WHERE key='runs'").fetchone() is None

    def finish_run(self):
        row = self.db.execute("SELECT value FROM meta WHERE key='runs'").fetchone()
        n = int(row[0]) + 1 if row else 1
        self.db.execute("INSERT OR REPLACE INTO meta VALUES ('runs', ?)", (str(n),))
        self.db.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))
        self.db.commit()

    # pages
    def page_is_settled(self, url: str, recheck_days: float) -> bool:
        row = self.db.execute("SELECT first_fetched FROM pages WHERE url=?", (url,)).fetchone()
        if row is None:
            return False
        first = datetime.fromisoformat(row[0].replace("Z", "+00:00"))
        return datetime.now(timezone.utc) - first > timedelta(days=recheck_days)

    def mark_page(self, url: str):
        self.db.execute("INSERT OR IGNORE INTO pages VALUES (?,?)", (url, now_iso()))
        self.db.commit()

    # short links
