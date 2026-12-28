# Clash of Clans reward links: API

A free, read-only JSON API of Clash of Clans reward links (voucher links and Supercell
Store gifts). There's no key, no sign-up and no server: the files live in this GitHub repo
and are refreshed every hour by a crawler. They can be read from any app, script or
browser page (CORS is open).

## Base URLs

Use any of these. The paths are the same.

| Base URL | Notes |
|---|---|
| `https://raw.githubusercontent.com/BilinP/coc-rewards/main` | Straight from GitHub; updates within ~5 minutes |
| `https://cdn.jsdelivr.net/gh/BilinP/coc-rewards@main` | Free global CDN; best for apps with many users. The crawler clears its cache after each update |
| `https://bilinp.github.io/coc-rewards` | Only if GitHub Pages is turned on for the repo |

## Endpoints

All live under `/api/v1/`.

| Endpoint | What it returns |
|---|---|
| `index.json` | Start here: endpoint list, counts, last update time |
| `rewards.json` | Every live, trusted reward link (vouchers + store gifts), newest first |
| `active.json` | Live links with a known end date, ending soonest first |
| `vouchers.json` | Live voucher links only (they open in the game) |
| `store-gifts.json` | Live Supercell Store gifts only (claimed with a Supercell ID) |
| `history.json` | Every link ever found, including expired and removed ones |
| `schema.json` | JSON Schema for one reward item |
| `sources.json` | Health of each source site: working, broken, stale, and how useful it is |

Each list endpoint has the same layout:

```json
{
  "api_version": 1,
  "endpoint": "active",
  "description": "Live links with a known end date that hasn't passed, ending soonest first.",
  "updated": "2026-12-28T09:58:56Z",
  "count": 2,
  "data": [
    {
      "kind": "store_gift",
      "code": "store-5aad583c",
      "url": "https://store.supercell.com/clashofclans/product/free-gift-/5aad583c",
      "label": "x200000 Elixir",
      "official": false,
      "posted": "2026-12-28",
      "expires": "2026-12-29",
      "status": "active",
      "first_seen": "2026-12-28T09:51:51Z",
      "new_since_start": true,
      "source_count": 1,
      "trusted": "end_date",
      "sources": [{ "name": "fan-sites", "url": "https://clashloot.gg/coc/codes" }]
    }
  ]
}
```

`updated` only changes when the data changes, so you can compare it to skip work.

## Fields

| Field | Meaning |
|---|---|
| `kind` | `voucher` = opens in the game. `store_gift` = item on the Supercell Store |
| `code` | Stable id: the voucher UUID, or `store-<id>` for a store gift. Use it to remember what a player already claimed |
| `url` | The link to open. Always a clean official link (`https://link.clashofclans.com/…` or `https://store.supercell.com/clashofclans/…`), rebuilt from the code |
| `label` | The reward, as the source site describes it |
| `posted` | `YYYY-MM-DD` a site says it was added, or `""` |
| `expires` | `YYYY-MM-DD` end date a site gives, or `""` if unknown |
| `status` | `active` (end date not passed), `listed` (on a site, no end date), `expired`, `removed` (no site has listed it for 2 days). Only `history.json` has the last two |
| `trusted` | Why it's listed: `end_date` (future end date), `fresh` (added in the last 7 days), `agreed` (3+ websites list it), `official`. `null` in `history.json` for dead links |
| `source_count`, `sources` | How many different websites list it, and which pages |
| `first_seen` | When the crawler first found it (UTC) |
| `new_since_start` | The crawler saw it appear, so it's genuinely new |
| `last_seen` | `history.json` only: last day any site listed it |

**Important:** Supercell has no public way to check a voucher, so a listed link can already be
used up or already claimed by the player. Only the game knows.

## Source health (`sources.json`)

One entry per source page, so you can see when a site stops working or stops adding links:

```json
{
  "url": "https://brawlnetwork.com/coc-rewards/",
  "site": "brawlnetwork.com",
  "status": "ok",
  "last_check": "2026-12-28",
  "last_ok": "2026-12-28",
  "last_error": "",
  "fails_in_a_row": 0,
  "watched_since": "2026-12-28",
  "links_on_page": 14,
  "links_ever": 14,
  "live_links": 14,
  "only_here": 0,
  "with_end_date": 0,
  "last_new_link": "",
  "newest_posted": "2026-12-25",
  "notes": []
}
```

| `status` | Meaning |
|---|---|
| `ok` | Loads, has links, added something in the last 60 days |
| `failing` | The last check failed (site down, 403, robots.txt block…); see `last_error` |
| `broken` | Failed 6 checks in a row (6 hours) |
| `empty` | Loads, but lists no official links any more |
| `stale` | No new link for 60 days: the site has probably stopped updating |

How useful a source is: `live_links` (links it lists that are published now), `only_here`
(live links no other source has, so losing this site would lose them) and `with_end_date`.
`last_new_link` is the last time the page listed a link it hadn't listed before. The file
also has a `summary` with a count per status.

## Examples

```bash
curl -s https://cdn.jsdelivr.net/gh/BilinP/coc-rewards@main/api/v1/rewards.json
```

```js
const res = await fetch("https://cdn.jsdelivr.net/gh/BilinP/coc-rewards@main/api/v1/rewards.json");
const { data } = await res.json();
for (const r of data) console.log(r.label, r.expires || "no end date", r.url);
```

```python
import json, urllib.request
url = "https://cdn.jsdelivr.net/gh/BilinP/coc-rewards@main/api/v1/active.json"
for r in json.load(urllib.request.urlopen(url))["data"]:
    print(r["label"], "ends", r["expires"], r["url"])
```

## Polite use

- The data changes at most once an hour. Please don't fetch more often than every 15
  minutes, and cache the response in your app.
- For many users, use the jsDelivr URL, not raw.githubusercontent.com.

## Versioning

`v1` will only ever gain fields, never lose or rename them. A breaking change would go to
`/api/v2/` while `v1` keeps working. The old root `rewards.json` is kept for early readers.

## Found a link that's missing?

Open the repo's **Issues → New issue → Submit a reward link** form. Submissions are reviewed
by hand. Nothing is added automatically.
