"""Find official Clash of Clans reward (voucher) links in fetched text.

Only links whose *hostname* is exactly an official Supercell/Clash host are
kept. Links are de-duplicated by voucher code, because the same code appears
with and without a language prefix (/en/), with different query order, etc.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qsl, unquote, urlparse

# Hosts whose voucher links we accept.
VOUCHER_HOSTS = {"link.clashofclans.com"}

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I
)
URL_RE = re.compile(r"https?://[^\s\"'<>()\[\]{}\\]+", re.I)
TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1>", re.I | re.S)
WS_RE = re.compile(r"\s+")
GENERIC_ANCHORS = {"click here", "here", "link", "claim", "claim here", "reward link",
                   "claim reward", "claim now", "redeem", "redeem here", "get it", "reward",
                   "redeem now", "claim it", "open link", "free gift"}


@dataclass(frozen=True)
class Voucher:
    code: str  # voucher UUID, or "store-<id>" for a Supercell Store gift
    url: str  # canonical claim URL
    label: str  # nearby text, best-effort description of the reward
    posted: str = ""  # YYYY-MM-DD if the page says when the link was added
    kind: str = "voucher"  # "voucher" or "store_gift"
    expires: str = ""  # YYYY-MM-DD if the page gives an end date ("Expiring 6 June 2026")
    expired: bool = False  # the page marks the link as expired


def normalize_text(text: str) -> str:
    """Undo HTML entity and JSON escaping so URLs appear in plain form."""
    text = text.replace("\\u0026", "&").replace("\\u002F", "/").replace("\\/", "/")
    # Unescape twice: some pages double-escape (&amp;amp;).
    return html.unescape(html.unescape(text))


def canonical_url(code: str) -> str:
    return f"https://link.clashofclans.com/en/?action=voucher&code={code}"


def hostname(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


# Strict link filter. A link is only accepted when all of these hold:
# - https only, no "user@host" part, no port, no #fragment
# - the hostname is exactly one of the allowed hosts (no look-alikes or subdomains)
# - only the expected query parameters, each once; utm_* tracking tags are tolerated
#   (the published URL is rebuilt from the code anyway), anything else, such as
#   redirect=, url=, next= or a second code=, rejects the link
VOUCHER_PATH_RE = re.compile(r"^/(?:[a-z]{2}(?:-[a-z]{2})?/)?$", re.I)


def _strict(url: str, hosts: set[str]):
    """Parsed URL if it passes the strict checks above, else None."""
    try:
        u = urlparse(url)
        port = u.port
    except ValueError:
        return None
    if u.scheme.lower() != "https" or u.username is not None or u.password is not None:
        return None
    if port is not None or u.fragment or "@" in u.netloc or "\\" in url:
        return None
    if (u.hostname or "").lower() not in hosts or u.netloc.lower() not in hosts:
        return None
    return u


def _query(u, allowed: set[str]) -> dict | None:
    """Query parameters, or None if any unexpected or repeated parameter is present."""
    try:
        pairs = parse_qsl(u.query, keep_blank_values=True, strict_parsing=bool(u.query))
    except ValueError:
        return None
    out: dict = {}
    for k, v in pairs:
        k = k.lower()
        if k.startswith("utm_"):
            continue
        if k not in allowed or k in out:
            return None
        out[k] = v
    return out


def voucher_code(url: str) -> str | None:
    """Return the voucher code if url is an official voucher link that passes the strict filter."""
    u = _strict(url, VOUCHER_HOSTS)
    if u is None or not VOUCHER_PATH_RE.match(u.path or "/"):
        return None
    q = _query(u, {"action", "code"})
    if q is None or q.get("action", "").lower() != "voucher":
        return None
    code = q.get("code", "").strip().lower()
    return code if UUID_RE.match(code) else None


STORE_HOSTS = {"store.supercell.com"}
# Any Clash of Clans product page on the official Store counts (the fan sites only link the
# free ones). The name part can be anything, e.g. "free-gift-" or "merry-clashmas-".
STORE_GIFT_RE = re.compile(r"^/clashofclans/product/([a-z0-9-]+)/([a-z0-9]+)/?$", re.I)


def store_gift(url: str) -> tuple[str, str] | None:
    """(key, canonical url) for an official Supercell Store free-gift product link."""
    u = _strict(url, STORE_HOSTS)
    if u is None or _query(u, set()) is None:
        return None
    m = STORE_GIFT_RE.match(u.path)
    if not m:
        return None
    slug, pid = m.group(1).lower(), m.group(2).lower()
    return f"store-{pid}", f"https://store.supercell.com/clashofclans/product/{slug}/{pid}"


def _clean_url(url: str) -> str:
    # Trailing punctuation from prose ("...code=abc." or "abc,")
    return url.rstrip(".,;:!?*")


DATE_RE = re.compile(
    r"\b(?:Added|Posted|Published|Released|Updated)(?: on)?\s*:?\s*"
    r"([A-Z][a-z]{2,8})\.? (\d{1,2})(?:st|nd|rd|th)?,? (20\d\d)")
NOISE_RE = re.compile(r"(?i)loading claims\.*|claim now\W*|reward link|qr code")


_MONTHS = "January February March April May June July August September October November December".split()
EXPIRY_RE = re.compile(
    r"\b(expir(?:ing|es|ed|y)|ends?|ending)\b\s*(?:on\s*)?:?\s*"
    r"(?:(\d{1,2})(?:st|nd|rd|th)?\s+([A-Z][a-z]{2,8})\.?,?\s+(20\d\d)"
    r"|([A-Z][a-z]{2,8})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d))", re.I)
EXPIRED_WORD_RE = re.compile(r"(?i)^\W*(?:\[|\()?\s*expired\b")


def _ymd(mon: str, day: str, year: str) -> str:
    for fmt in ("%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(f"{mon.title()} {day} {year}", fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def parse_expiry(after_link: str) -> tuple[str, bool]:
    """(end date YYYY-MM-DD or '', marked expired) from the text right after a link,
    e.g. "1 x Chest Box [Expiring 6 June 2026 8am UTC]" or "[Expired 8 May 2026 UTC]"."""
    m = EXPIRY_RE.search(after_link)
    expires = ""
    if m:
        d1, m1, y1, m2, d2, y2 = m.group(2, 3, 4, 5, 6, 7)
        expires = _ymd(m1, d1, y1) if d1 else _ymd(m2, d2, y2)
    expired = bool(m and m.group(1).lower() == "expired") or bool(EXPIRED_WORD_RE.match(after_link))
    return expires, expired


def _after_link(text: str, end: int) -> str:
    """Plain text from the end of a link up to the next link (max ~300 chars)."""
    close = text.find("</a>", end, end + 600)
    start = close + 4 if close != -1 else end
    nxt = text.find("<a ", start, start + 600)
    seg = text[start:nxt if nxt != -1 else start + 600]
    return _plain(seg)[:300]


def parse_posted(snippet: str) -> str:
    """Return YYYY-MM-DD for the last 'Added: December 25th, 2026'-style date, else ''."""
    found = ""
    for mon, day, year in DATE_RE.findall(snippet):
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                found = datetime.strptime(f"{mon} {day} {year}", fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue
    return found


def _plain(html_text: str) -> str:
    return WS_RE.sub(" ", TAG_RE.sub(" ", html_text)).strip()


def _block_before(text: str, start: int) -> str:
    """Text from the start of the enclosing card/row/list item up to the link."""
    lo = max(0, start - 1500)
    for tag in ("article", "tr", "li"):
        pos = text.rfind(f"<{tag}", lo, start)
        if pos != -1 and text.find(f"</{tag}>", pos, start) == -1:
            return text[pos:start]
    return text[max(0, start - 600):start]


def _context(text: str, start: int, end: int) -> tuple[str, str]:
    """Best-effort (label, posted date) for a link at text[start:end]."""
    block = _block_before(text, start)
    posted = parse_posted(_plain(block))
    after = text[end:end + 400]
    m = re.match(r"[^>]*>(.*?)</a>", after, re.S | re.I)
    anchor = _plain(m.group(1)) if m else ""
    anchor_key = re.sub(r"[^a-z ]", "", anchor.lower()).strip()
    if anchor and not URL_RE.search(anchor) and len(anchor) > 3 and anchor_key not in GENERIC_ANCHORS:
        return anchor[:160], posted
    # Link inside a table row ("Reward Link | event | reward"): use the other cells.
    row_start = text.rfind("<tr", max(0, start - 1500), start)
    row_end = text.find("</tr>", end, end + 1500)
    if row_start != -1 and row_end != -1 and text.rfind("</tr>", row_start, start) == -1:
        cells = [_plain(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", text[row_start:row_end], re.S | re.I)]
        cells = [c for c in cells if c and re.sub(r"[^a-z ]", "", c.lower()).strip() not in GENERIC_ANCHORS
                 and c.upper() != "NA" and c != anchor]
        if cells:
            return " | ".join(cells)[:160], posted or parse_posted(" ".join(cells))
    before = re.sub(r"<[^>]*$", "", _plain(block))
    before = DATE_RE.sub(" ", before)
    before = WS_RE.sub(" ", NOISE_RE.sub(" ", before)).strip(" :-–|")
    return before[-160:].strip(), posted


DATA_DATE_RE = re.compile(
    r'"(expires_at|expiresAt|expires|expiry|end_date|endDate|ends_at|created_at|createdAt|'
    r'added_at|addedAt|published_at|publishedAt)"\s*:\s*"(20\d\d-\d\d-\d\d)', re.I)
DATA_LABEL_RE = re.compile(r'"(title|name|reward|label)"\s*:\s*"([^"]{3,160})"', re.I)
_END_KEYS = {"expires_at", "expiresat", "expires", "expiry", "end_date", "enddate", "ends_at"}


def _enclosing_object(text: str, start: int, end: int, limit: int = 2000) -> str:
    """The innermost {...} around text[start:end], or '' if there is none nearby."""
    depth, lo = 0, -1
    for i in range(start - 1, max(-1, start - limit), -1):
        c = text[i]
        if c == "}":
            depth += 1
        elif c == "{":
            if depth == 0:
                lo = i
                break
            depth -= 1
    if lo == -1:
        return ""
    depth = 0
    for j in range(end, min(len(text), end + limit)):
        c = text[j]
        if c == "{":
            depth += 1
        elif c == "}":
            if depth == 0:
                return text[lo:j + 1]
            depth -= 1
    return ""


def data_records(raw: str) -> dict[str, tuple[str, str, str, str]]:
    """Dates from page data (JSON, also inside <script>): {key: (expires, posted, label, url)}.

    Some sites (clashloot.gg) keep each reward as a record like
    {"url": "https://link.clashofclans.com/...", "created_at": "2026-12-23...",
     "expires_at": "2027-01-07..."}. Only official links that pass the strict filter count."""
    text = normalize_text(raw).replace('\\"', '"')
    out: dict[str, tuple[str, str, str, str]] = {}
    for m in URL_RE.finditer(text):
        url = _clean_url(m.group(0))
        code = voucher_code(url)
        gift = None if code else store_gift(url)
        if not (code or gift):
            continue
        key = code or gift[0]
        obj = _enclosing_object(text, m.start(), m.end())
        if not obj:
            continue
        expires = posted = ""
        for k, d in DATA_DATE_RE.findall(obj):
            if k.lower() in _END_KEYS:
                expires = expires or d
            else:
                posted = posted or d
        lab = DATA_LABEL_RE.search(obj)
        if expires or posted:
            canon = canonical_url(code) if code else gift[1]
            old = out.get(key, ("", "", "", canon))
            out[key] = (old[0] or expires, old[1] or posted, old[2] or (lab.group(2) if lab else ""),
                        old[3])
    return out


def find_links(raw: str) -> list[Voucher]:
    """Vouchers and store gifts written directly as official links in raw HTML/XML/JSON/text.

    Only links spelled out on the exact official address count. Short links (supr.cl),
    redirects and links URL-encoded inside another site's link are ignored, and the
    crawler never follows a redirect."""
    text = SCRIPT_RE.sub(" ", normalize_text(raw)) if "<" in raw else normalize_text(raw)
    found: dict[str, Voucher] = {}
    for m in URL_RE.finditer(text):
        url = _clean_url(m.group(0))
        code = voucher_code(url)
        gift = None if code else store_gift(url)
        if code or gift:
            key, canon, kind = (code, canonical_url(code), "voucher") if code else (gift[0], gift[1], "store_gift")
            if key not in found:
                label, posted = _context(text, m.start(), m.end())
                expires, expired = parse_expiry(_after_link(text, m.end()))
                found[key] = Voucher(key, canon, label, posted, kind, expires, expired)
    # Dates (and links) kept in the page's data records, e.g. clashloot.gg's expires_at.
    for key, (expires, posted, label, canon) in data_records(raw).items():
        v = found.get(key)
        if v is None:
            kind = "store_gift" if key.startswith("store-") else "voucher"
            found[key] = Voucher(key, canon, label, posted, kind, expires, False)
        else:
            found[key] = Voucher(v.code, v.url, v.label or label, v.posted or posted, v.kind,
                                 v.expires or expires, v.expired)
    return list(found.values())
