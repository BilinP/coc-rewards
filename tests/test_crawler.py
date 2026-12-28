import base64
import json
import os
import tempfile
import unittest
from unittest import mock

from coc_rewards import extract, main, publish, sources
from coc_rewards.fetch import FetchError, redact
from coc_rewards.store import Store

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
CODE = "105ec54e-5e80-40aa-8e5e-4c6fb8b37231"


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


class ExtractTests(unittest.TestCase):
    def test_html_escaped_link(self):
        html = f'<a href="https://link.clashofclans.com/?action=voucher&amp;code={CODE}">300 Ice Cubes</a>'
        vs = extract.find_links(html)
        self.assertEqual(len(vs), 1)
        self.assertEqual(vs[0].code, CODE)
        self.assertEqual(vs[0].url, extract.canonical_url(CODE))
        self.assertEqual(vs[0].label, "300 Ice Cubes")

    def test_unicode_escaped_slashes(self):
        raw = r'"\u003Ca href=\"https:\u002F\u002Flink.clashofclans.com\u002Fen\u002F?action=voucher\u0026code=%s\">' % CODE
        vouchers = extract.find_links(raw)
        self.assertEqual([v.code for v in vouchers], [CODE])

    def test_json_escaped_link(self):
        text = '{"body":"https:\\/\\/link.clashofclans.com\\/en\\/?action=voucher\\u0026code=%s"}' % CODE
        vs = extract.find_links(text)
        self.assertEqual([v.code for v in vs], [CODE])

    def test_wrapped_and_short_links_are_ignored(self):
        enc = "https%3A%2F%2Flink.clashofclans.com%2F%3Faction%3Dvoucher%26code%3D" + CODE
        self.assertEqual(extract.find_links(f'<a href="/go?url={enc}">x</a>'), [])
        self.assertEqual(extract.find_links('see https://supr.cl/abc123'), [])

    def test_reads_end_dates_after_link(self):
        page = (f'<a href="https://link.clashofclans.com/en/?action=voucher&code={CODE}">1 x Chest</a>'
                ' [Expiring 6 June 2026 8am UTC] <a href="https://x.com/">next</a>')
        [v] = extract.find_links(page)
        self.assertEqual((v.expires, v.expired), ("2026-06-06", False))
        self.assertEqual(extract.parse_expiry("1 x Clan Castle Cake [Expired 8 May 2026 UTC]"), ("2026-05-08", True))
        self.assertEqual(extract.parse_expiry("Ends: January 7th, 2027"), ("2027-01-07", False))
        self.assertEqual(extract.parse_expiry("[In App Shop free until 5 May 2026]"), ("", False))
        self.assertEqual(extract.parse_expiry("(expiring TH19 updates)"), ("", False))

    def test_dates_from_page_data_records(self):
        gift = "https://store.supercell.com/clashofclans/product/free-gift-/5aad583c"
        plain = ('<div>x</div><script>window.d=[{"title":"Study Soup","url":"https://link.clashofclans.com/en/'
                 f'?action=voucher&code={CODE}","created_at":"2026-12-23T10:00:00Z","expires_at":"2027-01-07T08:00:00Z"}},'
                 f'{{"title":"200K Elixir","url":"{gift}","expires_at":"2026-12-29T08:00:00Z"}}]</script>')
        nextjs = plain.replace('"', '\\"').replace("/", "\\/")
        for page in (plain, nextjs):
            got = {v.code: (v.expires, v.posted, v.label, v.kind) for v in extract.find_links(page)}
            self.assertEqual(got[CODE], ("2027-01-07", "2026-12-23", "Study Soup", "voucher"))
            self.assertEqual(got["store-5aad583c"], ("2026-12-29", "", "200K Elixir", "store_gift"))
        # a date in a neighbouring record is not taken
        two = (f'[{{"url":"https://link.clashofclans.com/?action=voucher&code={CODE}"}},'
               '{"url":"x","expires_at":"2027-01-01"}]')
        [v] = extract.find_links(two)
        self.assertEqual(v.expires, "")

    def test_strict_filter_rejects_tricks(self):
        ok = f"https://link.clashofclans.com/en/?action=voucher&code={CODE}"
        self.assertEqual(extract.voucher_code(ok), CODE)
        self.assertEqual(extract.voucher_code(ok + "&utm_source=x"), CODE)
        bad = [
            f"http://link.clashofclans.com/?action=voucher&code={CODE}",            # not https
            f"https://link.clashofclans.com:8443/?action=voucher&code={CODE}",      # port
            f"https://evil.com@link.clashofclans.com/?action=voucher&code={CODE}",  # login part
            f"https://link.clashofclans.com/?action=voucher&code={CODE}&redirect=https://evil.com",
            f"https://link.clashofclans.com/?action=voucher&code={CODE}&url=x",
            f"https://link.clashofclans.com/?action=voucher&code={CODE}&code={CODE}",  # repeated
            f"https://link.clashofclans.com/out/?action=voucher&code={CODE}",       # odd path
            f"https://link.clashofclans.com/?action=voucher&code={CODE}#x",         # fragment
            f"https://sub.link.clashofclans.com/?action=voucher&code={CODE}",       # subdomain
        ]
        for url in bad:
            self.assertIsNone(extract.voucher_code(url), url)
        self.assertIsNone(extract.store_gift("https://store.supercell.com/clashofclans/product/free-gift/ab12?next=https://evil.com"))
        self.assertIsNotNone(extract.store_gift("https://store.supercell.com/clashofclans/product/free-gift/ab12"))

    def test_dedupe_by_code_across_variants(self):
        text = (f"https://link.clashofclans.com/?action=voucher&code={CODE} "
                f"https://link.clashofclans.com/en/?code={CODE.upper()}&action=Voucher.")
        vs = extract.find_links(text)
        self.assertEqual(len(vs), 1)

    def test_rejects_lookalike_hosts(self):
        for url in [
            f"https://link.clashofclans.com.evil.com/?action=voucher&code={CODE}",
            f"https://evil.com/?u=link.clashofclans.com&action=voucher&code={CODE}",
            f"https://evil.com/link.clashofclans.com/?action=voucher&code={CODE}",
            f"https://notlink.clashofclans.com/?action=voucher&code={CODE}",
            f"https://user@evil.com/?action=voucher&code={CODE}",
        ]:
            self.assertIsNone(extract.voucher_code(url), url)
            self.assertEqual(extract.find_links(url), [], url)

    def test_rejects_non_voucher_actions_and_bad_codes(self):
        self.assertIsNone(extract.voucher_code("https://link.clashofclans.com/en/?action=OpenShopOfferBundle"))
        self.assertIsNone(extract.voucher_code("https://link.clashofclans.com/?action=voucher&code=abc"))
        self.assertIsNone(extract.voucher_code("https://store.supercell.com/clashofclans"))

    def test_table_row_label(self):
        html = (f'<tr><td><a href="https://link.clashofclans.com/?action=voucher&amp;code={CODE}">Reward Link</a></td>'
                '<td>Builder Event</td><td>NA</td><td>1x Clan Castle Cake</td></tr>')
        [v] = extract.find_links(html)
        self.assertEqual(v.label, "Builder Event | 1x Clan Castle Cake")

    def test_card_label_and_added_date(self):
        vs = extract.find_links(fixture("brawlnetwork.html"))
        self.assertEqual(len(vs), 4)
        v = vs[0]
        self.assertEqual(v.code, "35fdbf09-c8e1-445f-997f-37814ea5510d")
        self.assertEqual(v.posted, "2026-12-25")
        self.assertIn("500,000 Elixir", v.label)
        self.assertNotIn("Loading", v.label)
        self.assertNotIn("Added", v.label)

    def test_parse_posted_formats(self):
        self.assertEqual(extract.parse_posted("Added: December 25th, 2026"), "2026-12-25")
        self.assertEqual(extract.parse_posted("Posted on Dec 1, 2026"), "2026-12-01")
        self.assertEqual(extract.parse_posted("no date here"), "")

    def test_store_gift_links(self):
        vs = extract.find_links(fixture("store_gift_rows.html"))
        gifts = [v for v in vs if v.kind == "store_gift"]
        self.assertEqual({g.code for g in gifts}, {"store-8cc1bebc", "store-a186bcda", "store-369abb3e"})
        for g in gifts:
            self.assertTrue(g.url.startswith("https://store.supercell.com/clashofclans/product/"))
        # paid/other store pages and look-alikes are not gifts
        self.assertIsNone(extract.store_gift("https://store.supercell.com/clashofclans"))
        self.assertEqual(extract.store_gift("https://store.supercell.com/clashofclans/product/merry-clashmas-/f751e9f8"),
                         ("store-f751e9f8", "https://store.supercell.com/clashofclans/product/merry-clashmas-/f751e9f8"))
        self.assertIsNone(extract.store_gift("https://store.supercell.com/brawlstars/product/free-gift-/a1"))
        self.assertIsNone(extract.store_gift("https://store.supercell.com/clashofclans/product/x/y/z"))
        self.assertIsNone(extract.store_gift("https://store.supercell.com.evil.io/clashofclans/product/free-gift-/a1"))

    def test_aggregator_fixture(self):
        vs = extract.find_links(fixture("aggregator.html"))
        labels = {v.code: v.label for v in vs}
        self.assertIn("Builder", labels[CODE])
        self.assertGreater(len(vs), 10)
        self.assertEqual(len({v.code for v in vs}), len(vs))
        for v in vs:
            self.assertTrue(v.url.startswith("https://link.clashofclans.com/en/?action=voucher&code="))


class StoreAndFeedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.tmp.name, "db.sqlite"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_new_then_seen_again_merges_sources(self):
        self.assertTrue(self.store.add_voucher(CODE, "u", "fan label", "fan-sites", "p1", False, "2026-01-01T00:00:00Z"))
        self.assertFalse(self.store.add_voucher(CODE, "u", "Official label", "supercell-blog", "p2", True, "2026-01-02T00:00:00Z"))
        [v] = self.store.vouchers()
        self.assertTrue(v["official"])
        self.assertEqual(v["label"], "Official label")
        self.assertEqual(v["first_seen"], "2026-01-01T00:00:00Z")
        self.assertEqual(len(v["sources"]), 2)

    def test_dated_links_sort_first_and_earliest_date_kept(self):
        self.store.add_voucher("a", "u", "", "s", "p", False, "2026-12-28T00:00:00Z")
        self.store.add_voucher("b", "u", "", "s", "p", False, "2026-12-27T00:00:00Z", posted="2026-12-25")
        self.store.add_voucher("b", "u", "", "s2", "p2", False, "2026-12-28T00:00:00Z", posted="2026-12-26")
        feed = json.loads(publish.build_feed(self.store.vouchers()))
        self.assertEqual([v["code"] for v in feed["vouchers"]], ["b", "a"])
        self.assertEqual(feed["vouchers"][0]["posted"], "2026-12-25")

    def test_agreement_rule(self):
        from datetime import date
        today = date(2026, 12, 28)
        add = self.store.add_voucher
        # 3 different websites (www. and a second page on the same site don't count twice)
        for url in ["https://www.a.com/x", "https://a.com/y", "https://b.com/", "https://c.com/"]:
            add("agreed", "u", "", "fan-sites", url, False, "2026-12-27T00:00:00Z")
        # 2 websites only, no date -> held back
        for url in ["https://a.com/x", "https://b.com/"]:
            add("two", "u", "", "fan-sites", url, False, "2026-12-27T00:00:00Z")
        # 1 website, dated 3 days ago -> fresh; dated 20 days ago -> held back
        add("fresh", "u", "", "fan-sites", "https://a.com/", False, "2026-12-27T00:00:00Z", posted="2026-12-25")
        add("stale", "u", "", "fan-sites", "https://a.com/", False, "2026-12-27T00:00:00Z", posted="2026-12-08")
        # official source -> always
        add("off", "u", "", "supercell-blog", "https://supercell.com/b", True, "2026-12-27T00:00:00Z")
        feed = json.loads(publish.build_feed(self.store.vouchers(), 3, 7, today))
        got = {v["code"]: v["trusted"] for v in feed["vouchers"]}
        self.assertEqual(got, {"agreed": "agreed", "fresh": "fresh", "off": "official"})
        counts = {v["code"]: v["source_count"] for v in feed["vouchers"]}
        self.assertEqual(counts["agreed"], 3)
        strict = json.loads(publish.build_feed(self.store.vouchers(), 3, 0, today))
        self.assertEqual({v["code"] for v in strict["vouchers"]}, {"agreed", "off"})

    def test_links_found_after_first_run_are_fresh(self):
        from datetime import date
        add = self.store.add_voucher
        add("old", "u", "", "fan-sites", "https://a.com/", False, "2026-12-28T00:00:00Z")
        self.store.finish_run()  # first run done: "old" is baseline
        add("new", "u", "", "fan-sites", "https://a.com/", False, "2026-12-29T00:00:00Z")
        add("new-but-old", "u", "", "fan-sites", "https://a.com/", False, "2026-12-01T00:00:00Z")
        feed = json.loads(publish.build_feed(self.store.vouchers(), 3, 7, date(2026, 12, 30)))
        self.assertEqual({v["code"]: v["trusted"] for v in feed["vouchers"]}, {"new": "fresh"})
        self.assertTrue(feed["vouchers"][0]["new_since_start"])

    def test_failed_first_run_does_not_end_baseline(self):
        src = sources.WebPages(urls=["https://bad.example/"])
        with tempfile.TemporaryDirectory() as d:
            store = Store(os.path.join(d, "db"))
            main.run_once(store, FakeFetcher({}, fail=["https://bad.example/"]), [src],
                          os.path.join(d, "rewards.json"), None)
            self.assertTrue(store.first_run)
            store.close()

    def test_expired_and_removed_links_are_not_published(self):
        from datetime import date
        add = self.store.add_voucher
        t = "2026-12-28T00:00:00Z"
        add("dead", "u", "", "fan-sites", "https://a.com/", False, t, expired=True)
        add("ended", "u", "", "fan-sites", "https://a.com/", False, t, expires="2026-12-27")
        add("ending", "u", "", "fan-sites", "https://a.com/", False, t, expires="2027-01-05")
        add("gone", "u", "", "fan-sites", "https://a.com/", False, "2026-12-20T00:00:00Z",
            posted="2026-12-27")
        add("listed", "u", "", "fan-sites", "https://a.com/", False, t, posted="2026-12-27")
        feed = json.loads(publish.build_feed(self.store.vouchers(), 3, 7, date(2026, 12, 28)))
        got = {v["code"]: (v["status"], v["trusted"]) for v in feed["vouchers"]}
        self.assertEqual(got, {"ending": ("active", "end_date"), "listed": ("listed", "fresh")})
        allfeed = json.loads(publish.build_feed(self.store.vouchers(), 3, 7, date(2026, 12, 28),
                                                include_inactive=True))
        st = {v["code"]: v["status"] for v in allfeed["vouchers"]}
        self.assertEqual((st["dead"], st["ended"], st["gone"]), ("expired", "expired", "removed"))

    def test_end_date_merge_keeps_earliest_and_expired_sticks(self):
        add = self.store.add_voucher
        add("x", "u", "", "fan-sites", "https://a.com/", False, "2026-12-28T00:00:00Z", expires="2027-01-09")
        add("x", "u", "", "fan-sites", "https://b.com/", False, "2026-12-28T01:00:00Z", expires="2027-01-07")
        add("x", "u", "", "fan-sites", "https://c.com/", False, "2026-12-28T02:00:00Z", expired=True)
        add("x", "u", "", "fan-sites", "https://a.com/", False, "2026-12-28T03:00:00Z")
        [v] = self.store.vouchers()
        self.assertEqual((v["expires"], v["expired"]), ("2027-01-07", True))

    def test_migrates_old_database(self):
        path = os.path.join(self.tmp.name, "old.sqlite")
        import sqlite3
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE vouchers (code TEXT PRIMARY KEY, url TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',"
                         " official INTEGER NOT NULL DEFAULT 0, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,"
                         " sources TEXT NOT NULL DEFAULT '[]');"
                         "INSERT INTO vouchers VALUES ('x','u','l',0,'t','t','[]');")
        db.commit(); db.close()
        st = Store(path)
        [v] = st.vouchers()
        self.assertEqual((v["posted"], v["kind"]), ("", "voucher"))
        st.close()

    def test_feed_is_deterministic(self):
        from datetime import date
        day = date(2026, 3, 1)
        self.store.add_voucher(CODE, "u", "x", "s", "p", False, "2026-03-01T00:00:00Z")
        a = publish.build_feed(self.store.vouchers(), today=day)
        self.store.add_voucher(CODE, "u", "x", "s", "p", False, "2026-03-01T05:00:00Z")  # only last_seen changes
        b = publish.build_feed(self.store.vouchers(), today=day)
        self.assertEqual(a, b)
        self.assertEqual(json.loads(a)["count"], 1)


class FakeFetcher:
    def __init__(self, pages, fail=()):
        self.pages, self.fail = pages, set(fail)

    def get(self, url, headers=None, check_robots=True):
        if url in self.fail or url not in self.pages:
            raise FetchError(f"HTTP 403 for {url}")
        return self.pages[url]


class RunTests(unittest.TestCase):
    def test_failing_page_does_not_stop_others(self):
        good = "https://good.example/"
        src = sources.WebPages(urls=["https://bad.example/", good])
        fetcher = FakeFetcher({good: f"https://link.clashofclans.com/?action=voucher&code={CODE}"},
                              fail=["https://bad.example/"])
        with tempfile.TemporaryDirectory() as d:
            store = Store(os.path.join(d, "db"))
            out = main.run_once(store, fetcher, [src], os.path.join(d, "rewards.json"), None)
            self.assertEqual(out["fan-sites"], {"seen": 1, "new": 1})
            self.assertTrue(out["github"].startswith("dry-run"))
            with open(os.path.join(d, "rewards.json")) as f:
                self.assertEqual(json.load(f)["vouchers"][0]["code"], CODE)
            store.close()

    def test_optional_sources_need_keys(self):
        names = [s.name for s in main.build_sources({})]
        self.assertEqual(names, ["fan-sites"])
        names = [s.name for s in main.build_sources({"REDDIT_CLIENT_ID": "a", "REDDIT_CLIENT_SECRET": "b"})]
        self.assertEqual(names, ["fan-sites", "reddit"])
        names = [s.name for s in main.build_sources({"SOURCES": "reddit"})]
        self.assertEqual(names, [])  # reddit without keys is skipped

    def test_reddit_posts(self):
        listing = {"data": {"children": [{"data": {"title": "free", "selftext":
                   f"https://link.clashofclans.com/?action=voucher&code={CODE}", "url": "", "permalink": "/r/x/1"}}]}}
        [(url, text)] = sources.reddit_posts(listing)
        self.assertEqual(url, "https://www.reddit.com/r/x/1")
        self.assertEqual(extract.find_links(text)[0].code, CODE)

    def test_redact(self):
        self.assertEqual(redact("https://x/?a=1&key=SECRET&b=2"), "https://x/?a=1&key=***&b=2")


class PublisherTests(unittest.TestCase):
    def _fake(self, have: dict):
        """Fake GitHub API: repo already holds `have` {path: content}. Records calls."""
        calls = []

        def urlopen(req, timeout=None):
            method, url = req.get_method(), req.full_url
            calls.append((method, url, json.loads(req.data) if req.data else None))
            if url.endswith("/git/ref/heads/main"):
                body = {"object": {"sha": "c1"}}
            elif "/git/commits/c1" in url:
                body = {"tree": {"sha": "t1"}}
            elif "/git/trees/t1" in url:
                body = {"tree": [{"path": p, "type": "blob", "sha": publish.git_blob_sha(c)}
                                 for p, c in have.items()]}
            elif url.endswith("/git/trees"):
                body = {"sha": "t2"}
            elif url.endswith("/git/commits"):
                body = {"sha": "c2"}
            else:
                body = {}
            m = mock.MagicMock()
            m.__enter__.return_value.read.return_value = json.dumps(body).encode()
            return m
        return calls, urlopen

    def test_one_commit_with_only_changed_files(self):
        pub = publish.GitHubPublisher("t", "o/r", purge_cdn=False)
        calls, fake = self._fake({"api/v1/a.json": "same\n", "api/v1/b.json": "old\n"})
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            self.assertTrue(pub.publish({"api/v1/a.json": "same\n", "api/v1/b.json": "new\n",
                                         "api/v1/c.json": "x\n"}, "m"))
        [tree] = [b for m, u, b in calls if m == "POST" and u.endswith("/git/trees")]
        self.assertEqual([t["path"] for t in tree["tree"]], ["api/v1/b.json", "api/v1/c.json"])
        self.assertEqual(tree["base_tree"], "t1")
        [commit] = [b for m, u, b in calls if m == "POST" and u.endswith("/git/commits")]
        self.assertEqual(commit["parents"], ["c1"])
        self.assertIn(("PATCH", "https://api.github.com/repos/o/r/git/refs/heads/main", {"sha": "c2"}),
                      calls)

    def test_no_commit_when_nothing_changed(self):
        pub = publish.GitHubPublisher("t", "o/r", purge_cdn=False)
        calls, fake = self._fake({"a.json": "same\n"})
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            self.assertFalse(pub.publish({"a.json": "same\n"}, "m"))
        self.assertFalse([c for c in calls if c[0] != "GET"])


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.d.name, "db"))
        add = self.store.add_voucher
        t = "2026-12-28T00:00:00Z"
        add(CODE, "u", "Study Soup", "fan-sites", "https://a.com/", False, t, posted="2026-12-27")
        add("store-f751e9f8", "https://store.supercell.com/clashofclans/product/merry-clashmas-/f751e9f8",
            "Bundle", "fan-sites", "https://b.com/", False, t, kind="store_gift", expires="2027-01-07")
        add("store-5aad583c", "https://store.supercell.com/clashofclans/product/free-gift-/5aad583c",
            "Elixir", "fan-sites", "https://b.com/", False, t, kind="store_gift", expires="2026-12-29")
        add("old", "u", "Old", "fan-sites", "https://a.com/", False, t, expired=True)

    def tearDown(self):
        self.store.close()
        self.d.cleanup()

    def test_endpoints(self):
        from datetime import date
        from coc_rewards import api
        files = api.build_api(self.store.vouchers(), 3, 7, "2026-12-28T01:00:00Z",
                              "https://raw.githubusercontent.com/o/r/main", date(2026, 12, 28))
        self.assertEqual(sorted(files), ["api/v1/active.json", "api/v1/history.json",
                                         "api/v1/index.json", "api/v1/rewards.json",
                                         "api/v1/schema.json", "api/v1/sources.json",
                                         "api/v1/store-gifts.json",
                                         "api/v1/vouchers.json", "rewards.json"])
        get = lambda n: json.loads(files[f"api/v1/{n}.json"])
        self.assertEqual(get("rewards")["count"], 3)
        self.assertEqual([v["code"] for v in get("active")["data"]], ["store-5aad583c", "store-f751e9f8"])
        self.assertEqual([v["code"] for v in get("vouchers")["data"]], [CODE])
        self.assertEqual(get("store-gifts")["count"], 2)
        hist = {v["code"]: v for v in get("history")["data"]}
        self.assertEqual((hist["old"]["status"], hist["old"]["trusted"]), ("expired", None))
        self.assertEqual(hist["old"]["last_seen"], "2026-12-28")
        idx = get("index")
        self.assertEqual(idx["endpoints"]["active"]["url"],
                         "https://raw.githubusercontent.com/o/r/main/api/v1/active.json")
        self.assertEqual(idx["counts"]["history"], 4)
        self.assertEqual(get("rewards")["updated"], "2026-12-28T01:00:00Z")

    def test_source_health_report(self):
        from datetime import date
        from coc_rewards import api
        rec = self.store.record_check
        rec("https://a.com/", ok=True, links=5, new=1, when="2026-12-28T00:00:00Z")
        for _ in range(6):
            rec("https://dead.com/", ok=False, error="HTTP 403 for https://dead.com/",
                when="2026-12-28T00:00:00Z")
        rec("https://empty.com/", ok=True, links=0, when="2026-12-28T00:00:00Z")
        rec("https://flaky.com/", ok=True, links=3, when="2026-12-27T00:00:00Z")
        rec("https://flaky.com/", ok=False, error="timed out", when="2026-12-28T00:00:00Z")
        rec("https://old.com/", ok=True, links=2, when="2026-09-01T00:00:00Z")
        rec("https://old.com/", ok=True, links=2, when="2026-12-28T00:00:00Z")
        files = api.build_api(self.store.vouchers(), 3, 7, "x", today=date(2026, 12, 28),
                              health=self.store.health())
        rep = json.loads(files["api/v1/sources.json"])
        st = {r["site"]: r for r in rep["data"]}
        self.assertEqual({k: v["status"] for k, v in st.items()},
                         {"a.com": "ok", "dead.com": "broken", "empty.com": "empty",
                          "flaky.com": "failing", "old.com": "stale"})
        self.assertEqual(st["dead.com"]["last_error"], "HTTP 403 for https://dead.com/")
        self.assertEqual(st["flaky.com"]["last_ok"], "2026-12-27")
        # a.com lists the Study Soup link (only there, and live)
        self.assertEqual((st["a.com"]["live_links"], st["a.com"]["only_here"]), (1, 1))
        self.assertEqual(rep["summary"]["broken"], 1)

    def test_failed_fetch_is_recorded(self):
        src = sources.WebPages(urls=["https://bad.example/"])
        with tempfile.TemporaryDirectory() as d:
            store = Store(os.path.join(d, "db"))
            main.run_once(store, FakeFetcher({}, fail=["https://bad.example/"]), [src],
                          os.path.join(d, "rewards.json"), None)
            [h] = store.health()
            self.assertEqual((h["url"], h["fails_in_a_row"]), ("https://bad.example/", 1))
            self.assertTrue(os.path.exists(os.path.join(d, "site", "api", "v1", "sources.json")))
            store.close()

    def test_page_new_link_counts_links_new_to_that_page(self):
        good = "https://good.example/"
        other = "https://other.example/"
        link = f"https://link.clashofclans.com/?action=voucher&code={CODE}"
        with tempfile.TemporaryDirectory() as d:
            store = Store(os.path.join(d, "db"))
            run = lambda pages, urls: main.run_once(store, FakeFetcher(pages), [sources.WebPages(urls=urls)],
                                                    os.path.join(d, "rewards.json"), None)
            run({other: "nothing"}, [other])          # first run: baseline
            run({other: link}, [other])               # other site adds it
            run({good: link, other: link}, [good, other])  # good adds it later: new to good
            h = {r["url"]: r for r in store.health()}
            self.assertTrue(h[good]["last_new_link"])
            store.close()

    def test_updated_only_moves_when_data_changes(self):
        a = main.build_site(self.store, 3, 7)
        stamp = self.store.get_meta("updated")
        self.assertTrue(stamp)
        b = main.build_site(self.store, 3, 7)
        self.assertEqual(a, b)
        self.assertEqual(self.store.get_meta("updated"), stamp)
        self.store.add_voucher("new-one", "u", "New", "fan-sites", "https://c.com/", False,
                               "2026-12-28T05:00:00Z", expires="2027-02-01")
        main.build_site(self.store, 3, 7)
        self.assertNotEqual(self.store.get_meta("data_hash"), "")


if __name__ == "__main__":
    unittest.main()
