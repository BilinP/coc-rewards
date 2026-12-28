# coc-rewards

A small crawler that finds **Clash of Clans reward (voucher) links**, the official
`https://link.clashofclans.com/?action=voucher&code=…` links Supercell gives out for
free Magic Snacks, Clan Castle Cakes, chests, decorations and so on. It runs in Docker
(24/7 on a NAS is the intended setup), checks its sources every hour, and publishes a
small **read-only JSON API** to this GitHub repo that apps such as COCFARM can read.
No key or server is needed: see **[API.md](API.md)** for endpoints, fields and examples.

Quick start: `https://cdn.jsdelivr.net/gh/BilinP/coc-rewards@main/api/v1/rewards.json`

## Where it looks

| Source | Default | Notes |
|---|---|---|
| 4 fan sites that collect reward links | on | brawlnetwork.com (dates every link, "Added: …"), gamingonphone.com, shortandsweetinfo.com and keygold.gg. A check of archived copies (2025 to Dec 2026) showed the first three are the only long-running ones still adding links. keygold.gg was added after a sweep of 100 sites (151 pages) on 2026-12-28: it was the only other site with the Dec 25 Clashmas links. All four allow crawling. Override with `FANSITE_URLS`. |
| Reddit r/ClashOfClans | off until you add Reddit keys | Uses Reddit's official OAuth API. Reddit blocks requests without a login. |

Removed: the official Clash of Clans blog (none of its 388 posts, 2017 to Dec 2026, had a
voucher link) and YouTube video descriptions (no help finding links).

**Rules it follows**
- It only keeps links whose host is exactly `link.clashofclans.com` with `action=voucher`
  and a valid code, plus Supercell Store free-gift products
  (`store.supercell.com/clashofclans/product/free-gift…/<id>`). Look-alike hosts, paid
  offers and other shop links are dropped.
- When a page says when a link was added ("Added: December 25th, 2026"), that date is
  saved as `posted`.
- Links hidden behind buttons ("Claim Now", "Reward Link") are found because the raw HTML
  (`href` attributes) is scanned, not just the visible text.
- **Strict link filter.** A link is kept only if it is written out directly as
  `https://link.clashofclans.com/[xx/]?action=voucher&code=<UUID>` or
  `https://store.supercell.com/clashofclans/product/<name>/<id>`. Rejected:
  `http://`, a port, a `user@` part, sub-domains or look-alike hosts, `#fragments`, other
  paths, and any extra or repeated query parameter (`redirect=`, `url=`, a second `code=`).
  `utm_*` tags are ignored. Short links (`supr.cl`), redirects, and links URL-encoded inside
  another site's link are **not** followed or decoded; the crawler never follows a redirect.
  The published URL is always rebuilt from the code.
- **End dates and status.** If the text right after a link gives an end date
  ("[Expiring 6 June 2026 8am UTC]", "Ends: January 7th, 2027") it is saved as `expires`;
  "[Expired …]" marks it expired. Every page is re-read every hour, so each link's status
  is re-checked many times a day:
  - `active`: a page gives an end date that hasn't passed
  - `listed`: still on a site, no end date known
  - `expired`: marked expired, or its end date passed
  - `removed`: no site has listed it for 2 days (sites delete dead links)

  Expired and removed links are never published. Supercell has no public way to check a
  voucher (its link page looks the same for a real, old or made-up code), so `listed` can
  still mean used up; only the game knows.
- Links are de-duplicated by voucher code (`/en/` vs no `/en/`, upper or lower case, and so on).
- `robots.txt` is checked for every web page, there's a 5 s gap between requests to the
  same site, a clear User-Agent, one run per hour, and size and time limits.
- One broken source or page never stops the others.

## Which links get published

A link goes into `rewards.json` only if one of these is true (field `trusted`):

| `trusted` | Rule | Setting |
|---|---|---|
| `official` | Found on a Supercell-run page (no such source is enabled now) | always |
| `agreed` | Listed by at least `MIN_SOURCES` **different websites** (`source_count`) | `MIN_SOURCES=3` |
| `fresh` | One site dates it within the last `FRESH_DAYS` days, **or** the crawler first found it after its first run, less than `FRESH_DAYS` days ago (`new_since_start: true`). Checking hourly, the crawler notices a new link within about an hour of a site adding it. | `FRESH_DAYS=7` (`0` = strict, sites must agree) |

Everything else is held back and only written to `data/rewards_all.json` on the NAS, so you can check it.

Caveat: with only 3 sites when this was written, no link was on all three. The 25 links two of them share
are almost all from 2025 events. Fan sites copy each other and keep old links, while new
links usually appear on one site first. Agreement means a link is real and widely shared.
It doesn't mean it still works.

## Output: the API (`api/v1/`), see [API.md](API.md)

Each run builds `api/v1/index.json`, `rewards.json`, `active.json`, `vouchers.json`,
`store-gifts.json`, `history.json`, `schema.json` and `sources.json` (health of each source
site: working, broken, empty or stale, plus how many live links only it has). Every changed file goes to GitHub in
**one commit**, and only when the data really changed. After a commit the crawler asks
jsDelivr to refresh its cached copies. The same files are kept on the NAS under
`data/site/`. The root `rewards.json` below is the older single-file layout, kept for
early readers.

```json
{
  "schema": 1,
  "min_sources": 3,
  "fresh_days": 7,
  "count": 23,
  "vouchers": [
    {
      "kind": "voucher",
      "code": "35fdbf09-c8e1-445f-997f-37814ea5510d",
      "url": "https://link.clashofclans.com/en/?action=voucher&code=35fdbf09-c8e1-445f-997f-37814ea5510d",
      "label": "CLASHMAS 500,000 Elixir",
      "official": false,
      "posted": "2026-12-25",
      "expires": "",
      "status": "listed",
      "first_seen": "2026-12-28T05:52:39Z",
      "source_count": 1,
      "trusted": "fresh",
      "sources": [{"name": "fan-sites", "url": "https://brawlnetwork.com/coc-rewards/"}]
    },
    {
      "kind": "store_gift",
      "code": "store-a186bcda",
      "url": "https://store.supercell.com/clashofclans/product/free-gift-/a186bcda",
      "label": "1x Clan Castle Cake",
      "posted": "",
      "expires": "",
      "status": "listed",
      "…": "…"
    }
  ]
}
```

- Order: links with a `posted` date first (newest first), then undated links by `first_seen`.
- `posted` is empty when the page gives no date. `first_seen` is only when the crawler
  first saw a link. On the first run that's "today" even for old links, so an app showing
  "recent" links should use `posted`, or `first_seen` only for links found after the first run.
- `kind`: `voucher` opens in the game. `store_gift` is claimed in the Supercell Store with a Supercell ID.
- The file holds no run timestamps, so it only changes, and is only committed, when a
  link is added or changes.
- The crawler can't tell whether a link has expired or was already claimed. That's only
  known in the game. Use `first_seen`, `official` and `label` to decide what to show.

For an app, use the API: `https://cdn.jsdelivr.net/gh/BilinP/coc-rewards@main/api/v1/rewards.json`.
People can suggest a missing link with the repo's **Submit a reward link** issue form
(`.github/ISSUE_TEMPLATE/`); submissions are reviewed by hand.

## Run it on the NAS

```sh
git clone https://github.com/BilinP/coc-rewards.git ~/stacks/coc-rewards
cd ~/stacks/coc-rewards
cp .env.example .env        # then edit .env (see below)
mkdir -p data && chmod 777 data   # container runs as uid 1000
docker compose up -d --build
docker compose logs -f
```

On the Zettlab NAS, prefix the docker commands with `sg docker -c "…"` if plain `docker` is denied.

One test run without uploading anything: `docker compose run --rm coc-rewards python -m coc_rewards --once`

### `.env` settings

| Variable | What it does |
|---|---|
| `GITHUB_TOKEN` | Fine-grained GitHub token, **this repo only**, permission *Contents: Read and write*. Empty means a dry run: the file is only written to `./data/rewards.json`. |
| `GITHUB_REPO`, `GITHUB_BRANCH` | Where to upload (`BilinP/coc-rewards`, `main`). The files go to `api/v1/`. |
| `API_BASE_URL` | Base address used for the links inside `index.json`. Empty means `https://raw.githubusercontent.com/<repo>/<branch>`. |
| `INTERVAL_SECONDS` | Time between runs (default 3600 = 1 hour). |
| `SOURCES` | Which sources to use: `fansites,reddit`. |
| `FANSITE_URLS` | Comma-separated pages to scan instead of the built-in list. |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USER_AGENT` | Turns on Reddit. Create a "script" app at reddit.com/prefs/apps. |

Never commit `.env`; it's in `.gitignore`.

**GitHub token:** GitHub → Settings → Developer settings → Fine-grained tokens → Generate.
Under Repository access pick "Only select repositories" → `coc-rewards`. Under
Permissions → Contents pick "Read and write". Paste the token into `.env` on the NAS, not into a chat.

## Files

```
coc_rewards/extract.py   find + validate + de-duplicate voucher links
coc_rewards/fetch.py     polite HTTP (robots.txt, per-site delay, limits)
coc_rewards/sources.py   fan sites, Reddit API
coc_rewards/store.py     SQLite history (data/rewards.sqlite)
coc_rewards/publish.py   trust rules, status, one-commit upload via the GitHub Git Data API
coc_rewards/api.py       builds the api/v1/ files (index, endpoints, schema)
API.md                   API documentation for people using the data
.github/ISSUE_TEMPLATE/  "Submit a reward link" form
coc_rewards/main.py      hourly loop / --once
tests/                   unit tests with saved pages as fixtures
sample/                  output of the first sample run
```

Tests: `docker run --rm coc-rewards python -m unittest tests.test_crawler` (or `python -m unittest` with Python 3.10+).

## Sample run (2026-12-28, on the NAS, dry run, MIN_SOURCES=3, FRESH_DAYS=7)

```
sources: fan-sites; upload: off (dry run)
fan-sites: 93 voucher links seen, 68 new
run done: {'fan-sites': {'seen': 93, 'new': 68}, 'published': 13, 'held_back': 55, 'github': 'dry-run (no GITHUB_TOKEN)'}
```

68 unique rewards were found on the 3 sites: 43 are listed by one site, 25 by two, none by
all three. 13 were published, all `fresh`: the Clashmas links dated **2026-12-25**
(500K–700K Gold or Elixir, 6,000–7,000 Dark Elixir, 5 or 10 Gems, Study Soup, Builder Bite)
from brawlnetwork.com. Files: [`sample/rewards.json`](sample/rewards.json) (published) and
[`sample/rewards_all.json`](sample/rewards_all.json) (everything found).
