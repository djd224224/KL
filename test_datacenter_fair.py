#!/usr/bin/env python3
"""Unit tests for datacenter_fair.py -- run: python -m unittest test_datacenter_fair"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

import datacenter_fair as dcf

NEXT = ('<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":'
        '{"pageTitle":"Texas Data Centers - 537 Facilities from 197 Operators",'
        '"mapdata":{"geos":[{"properties":{"link":"dallas","datacenters":199}},'
        '{"properties":{"link":"austin","datacenters":66}}]},'
        '"geodata":{"meta_stats":{"dcs":{"operators":158,"mw_pipeline":42629.45}}}}}}'
        '</script>')


def page(count=537, visible=True, title=True):
    body = '<h1 class="ui header">Texas Data Centers</h1>'
    if visible:
        body += f"<p>We currently have <b>{count}</b> data centers listed, from 44 markets.</p>"
    nd = NEXT.replace("537 Facilities", f"{count} Facilities")
    if not title:
        nd = nd.replace(f"Texas Data Centers - {count} Facilities from 197 Operators", "Texas")
    return f"<html><body>{body}{nd}</body></html>"


class TestParse(unittest.TestCase):
    def test_full_page(self):
        p = dcf.parse_page(page())
        self.assertEqual((p["count"], p["title_count"], p["operators"]), (537, 537, 197))
        self.assertEqual((p["markets"], p["geo_sum"]), (2, 265))
        self.assertEqual(p["geos"], {"dallas": 199, "austin": 66})
        self.assertEqual(p["stats"], {"operators": 158, "mw_pipeline": 42629.45})

    def test_title_without_operators(self):
        html = page().replace(" from 197 Operators", "")
        self.assertEqual(dcf.parse_page(html)["operators"], None)
        self.assertEqual(dcf.parse_page(html)["count"], 537)

    def test_title_stands_in_for_the_line(self):
        self.assertEqual(dcf.parse_page(page(visible=False))["count"], 537)

    def test_no_count_raises(self):
        with self.assertRaises(ValueError):
            dcf.parse_page(page(visible=False, title=False))

    def test_slugs(self):
        self.assertEqual(dcf.STATE_SLUGS["TX"], "texas")
        self.assertEqual(dcf.STATE_SLUGS["NY"], "new-york")
        self.assertNotIn("DC", dcf.STATE_SLUGS)

    def test_page_paths(self):
        """A state's page is under usa/, a listed country's is its own; no
        country code may shadow a state's."""
        self.assertEqual(dcf.page_path("TX"), "usa/texas")
        self.assertEqual(dcf.page_path("NM"), "usa/new-mexico")
        self.assertEqual(dcf.page_path("MX"), "mexico")
        self.assertIsNone(dcf.page_path("DC"))
        self.assertFalse(set(dcf.COUNTRY_PATHS) & set(dcf.STATE_SLUGS))
        self.assertEqual(dcf.BASE.format(path=dcf.page_path("MX")),
                         "https://www.datacentermap.com/mexico/")


class TestWriteFairFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "datacenter_fair.json")
        self.counts = {"usa/texas": 537}
        self.calls = []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def fetch(self, slug):
        self.calls.append(slug)
        n = self.counts.get(slug)
        if n is None:
            raise OSError("503")
        return page(n)

    def rows(self):
        out = []
        for name in sorted(os.listdir(self.dir)):
            if name.startswith("datacenter_counts_"):
                with open(os.path.join(self.dir, name), encoding="utf-8") as f:
                    out += [json.loads(line) for line in f]
        return out

    def entry(self, st="TX"):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)["states"][st]

    def test_change_tracking_and_log(self):
        t0 = 1790000000.0
        ok, failed, changes = dcf.write_fair_file(self.path, self.dir, ["TX"], now=t0,
                                                  fetch=self.fetch, pause=0)
        self.assertEqual((ok, failed, changes), (1, [], []))
        e = self.entry()
        self.assertEqual((e["count"], e["changed_at"], e["prev_count"]), (537, None, None))
        self.assertEqual([r["kind"] for r in self.rows()], ["read", "detail"])
        # same count, same breakdown, same day: a read row only
        dcf.write_fair_file(self.path, self.dir, ["TX"], now=t0 + 180,
                            fetch=self.fetch, pause=0)
        self.assertIsNone(self.entry()["changed_at"])
        self.assertEqual([r["kind"] for r in self.rows()], ["read", "detail", "read"])
        # a new listing: changed_at is the first read that saw it
        self.counts["usa/texas"] = 538
        _ok, _f, changes = dcf.write_fair_file(self.path, self.dir, ["TX"], now=t0 + 360,
                                               fetch=self.fetch, pause=0)
        self.assertEqual(changes, ["TX 537 -> 538"])
        e = self.entry()
        self.assertEqual((e["count"], e["prev_count"]), (538, 537))
        self.assertEqual(e["changed_at"], dcf._iso(t0 + 360))
        self.assertEqual(self.rows()[-1]["kind"], "detail")
        # a later read keeps the change time
        dcf.write_fair_file(self.path, self.dir, ["TX"], now=t0 + 540,
                            fetch=self.fetch, pause=0)
        self.assertEqual(self.entry()["changed_at"], dcf._iso(t0 + 360))

    def test_failed_read_keeps_the_old_entry(self):
        t0 = 1790000000.0
        dcf.write_fair_file(self.path, self.dir, ["TX"], now=t0, fetch=self.fetch, pause=0)
        del self.counts["usa/texas"]
        ok, failed, _c = dcf.write_fair_file(self.path, self.dir, ["TX"], now=t0 + 180,
                                             fetch=self.fetch, pause=0)
        self.assertEqual((ok, failed), (0, ["TX"]))
        self.assertEqual(self.entry()["read_at"], dcf._iso(t0))      # ages out in the gate
        self.assertEqual(self.rows()[-1]["kind"], "error")

    def test_a_country_is_read_off_its_own_page(self):
        self.counts["mexico"] = 73
        ok, failed, _c = dcf.write_fair_file(self.path, self.dir, ["MX", "TX"],
                                             now=1790000000.0, fetch=self.fetch, pause=0)
        self.assertEqual((ok, failed, self.calls), (2, [], ["mexico", "usa/texas"]))
        self.assertEqual(self.entry("MX")["count"], 73)

    def test_the_strikes_are_priced_off_the_counts_just_read(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"states": {"TX": {"count": 600, "read_at": dcf._iso(NOW - 180)}}}, f)
        self.counts["usa/texas"] = 700
        ms = [market("TX", n) for n in (800, 1000)] + [dict(market("TX", 900), rules_primary="New words.")]
        dcf.write_fair_file(self.path, self.dir, ["TX"], now=NOW, fetch=self.fetch, pause=0, markets=ms)
        with open(self.path, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(sorted(d["markets"]), ["KXTXDATACENTERS-27DEC31-T1000", "KXTXDATACENTERS-27DEC31-T800"])
        e = d["markets"]["KXTXDATACENTERS-27DEC31-T800"]
        self.assertEqual((e["count"], e["need"], e["decided"], e["fetched_at"]), (700, 800, False, dcf._iso(NOW)))
        self.assertGreater(e["p"], d["markets"]["KXTXDATACENTERS-27DEC31-T1000"]["p"])
        self.assertEqual(d["unpriced"], {"KXTXDATACENTERS-27DEC31-T900": "rules wording"})
        self.assertEqual(d["highs"], {"TX": [[NOW, 700]]})
        # a failed read: the price keeps the old read's time, so the gate ages it out
        del self.counts["usa/texas"]
        dcf.write_fair_file(self.path, self.dir, ["TX"], now=NOW + 180, fetch=self.fetch, pause=0, markets=ms)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["markets"][e["event"] + "-T800"]["fetched_at"], dcf._iso(NOW))

    def test_state_without_a_slug_is_not_fetched(self):
        ok, failed, _c = dcf.write_fair_file(self.path, self.dir, ["DC"], now=1790000000.0,
                                             fetch=self.fetch, pause=0)
        self.assertEqual((ok, failed, self.calls), (0, ["DC"], []))


NOW = datetime(2026, 12, 27, tzinfo=timezone.utc).timestamp()
DAY = 86400.0


def market(st, n, rule="during 2027 is at least", stype="greater_or_equal", ev="27DEC31",
           opened="2026-12-22T15:00:00Z", place=None):
    place = place or {"TX": "Texas", "NY": "New York", "MX": "Mexico"}[st]
    return {"ticker": f"KX{st}DATACENTERS-{ev}-T{n}", "event_ticker": f"KX{st}DATACENTERS-{ev}",
            "open_time": opened, "strike_type": stype,
            "rules_primary": f"If the number of data centers listed by Data Center Map in {place} {rule} "
                             f"{n:,}, then the market resolves to Yes."}


class TestParseMarket(unittest.TestCase):
    """The five wordings on Kalshi's data center markets, 2026-12-26."""

    def test_each_wording(self):
        eve = "at the end of December 31, 2026 at 11:59 PM ET is"
        y27, y28 = (datetime(y, 1, 1, 5, tzinfo=timezone.utc).timestamp() for y in (2027, 2028))
        opened = datetime(2026, 12, 22, 15, tzinfo=timezone.utc).timestamp()
        for m, need, start, end in (
                (market("TX", 1000), 1000, y27, y28),                      # "during": from January 1
                (market("MX", 95), 95, y27, y28),
                (market("NY", 160, f"{eve} at least"), 160, opened, y27),
                (market("TX", 640, f"{eve} above", "greater"), 641, opened, y27),
                (market("TX", 265, "at the end of 2026 is above", "greater", ev="26DEC31B"), 266, opened, y27),
                (market("TX", 640, "before the end of 2026 is At least"), 640, opened, y27)):
            spec, why = dcf.parse_market(m)
            self.assertEqual(why, "", m["rules_primary"])
            self.assertEqual((spec["need"], spec["start"], spec["end"]), (need, start, end))

    def test_anything_else_is_not_priced(self):
        good = market("TX", 800)
        for bad, why in ((dict(good, ticker="KXTXDATACENTERS-27DEC31-B800"), "ticker"),
                         (dict(good, rules_primary=good["rules_primary"] + " Unless revised."), "rules wording"),
                         (dict(good, rules_primary=None), "rules wording"),
                         (market("TX", 800, place="Ohio"), "rules name Ohio"),
                         (dict(good, strike_type="greater"), "strike and rules differ"),
                         (dict(good, ticker="KXTXDATACENTERS-27DEC31-T801"), "strike and rules differ"),
                         (dict(good, open_time=None), "no open time")):
            self.assertEqual(dcf.parse_market(bad), (None, why))


class TestFairValue(unittest.TestCase):
    def test_touch_prob_shape(self):
        ps = [dcf.touch_prob(500, k, .2, 1.0) for k in range(501, 900, 10)]
        self.assertEqual(ps, sorted(ps, reverse=True))
        self.assertGreater(dcf.touch_prob(500, 600, .3, 1.0), dcf.touch_prob(500, 600, 0.0, 1.0))
        self.assertGreater(dcf.touch_prob(500, 550, .2, 1.0), dcf.touch_prob(500, 550, .2, .25))
        self.assertEqual(dcf.touch_prob(500, 500, .2, 1.0), 1 - dcf.P_EDGE)     # there already
        self.assertEqual(dcf.touch_prob(500, 501, .2, 0.0), dcf.P_EDGE)         # no time left
        self.assertEqual(dcf.touch_prob(500, 700, 5.0, 1.0), dcf.touch_prob(500, 700, dcf.R_CAP, 1.0))

    def test_no_strike_is_likelier_than_the_count_moving_at_all(self):
        """5 days out our log's next strike up happened about a fifth of the time."""
        self.assertLess(dcf.touch_prob(287, 288, .1, 5 / 365), .3)

    def test_growth_needs_a_spring_2025_count(self):
        a = dcf.ANCHOR.timestamp()
        year = dcf.YEAR_S
        self.assertAlmostEqual(dcf.growth([(a, 100)], 200, a + year), 0.6931, places=3)
        self.assertIsNone(dcf.growth([(a - 200 * DAY, 100)], 200, a + year))
        self.assertIsNone(dcf.growth([], 200, a + year))

    def test_every_listed_page_has_its_spring_2025_count(self):
        """The shipped history must carry growth for each place Kalshi lists."""
        hist = dcf.load_history()
        for st in ("AZ", "CA", "FL", "GA", "NY", "OH", "PA", "TX", "VA"):
            r = dcf.growth(hist[st], hist[st][-1][1], NOW)
            self.assertTrue(-.2 < r < 1.0, (st, r))

    def test_a_touch_stays_a_touch(self):
        """Kalshi settles on the highest figure shown: a listing taken off the
        page does not undo it, one from before the period does not count."""
        highs = []
        for i, c in enumerate((280, 291, 287, 288)):
            highs = dcf.add_high(highs, NOW + i, c)
        self.assertEqual(highs, [[NOW + 1, 291], [NOW + 3, 288]])
        self.assertEqual(dcf.highest_since(highs, NOW), 291)
        self.assertEqual(dcf.highest_since(highs, NOW + 2), 288)
        self.assertIsNone(dcf.highest_since(highs, NOW + 9))
        eve = "at the end of December 31, 2026 at 11:59 PM ET is at least"
        ms = [market("TX", n, eve, ev="26DEC31") for n in (290, 295)]
        priced, unpriced = dcf.price_markets(ms, {"TX": {"count": 288, "read_at": dcf._iso(NOW + 3)}},
                                             {"TX": highs}, {"TX": [(dcf.ANCHOR.timestamp(), 250)]}, NOW + 3)
        self.assertEqual(unpriced, {})
        a, b = (priced[m["ticker"]] for m in ms)
        self.assertEqual((a["decided"], a["p"], a["high"]), (True, 1 - dcf.P_EDGE, 291))
        self.assertFalse(b["decided"])

    def test_what_is_not_priced(self):
        hist = {"TX": [(dcf.ANCHOR.timestamp(), 400)], "MX": [(dcf.ANCHOR.timestamp(), 30)]}
        read = {"count": 700, "read_at": dcf._iso(NOW)}
        for m, states, now, why in (
                (market("TX", 800), {}, NOW, "no count"),
                (market("NY", 200), {"NY": read}, NOW, "no spring 2025 count"),
                (market("MX", 95), {"MX": dict(read, count=dcf.MIN_COUNT - 1)}, NOW, f"count under {dcf.MIN_COUNT}"),
                (market("TX", 800), {"TX": read}, NOW + 400 * DAY, "period over")):
            self.assertEqual(dcf.price_markets([m], states, {}, hist, now), ({}, {m["ticker"]: why}))

    def test_list_markets_follows_the_pages(self):
        calls = []

        def get(path, p):
            calls.append((p["series_ticker"], p.get("cursor")))
            if p["series_ticker"] == "KXTXDATACENTERS" and not p.get("cursor"):
                return {"markets": [market("TX", 800)], "cursor": "c"}
            return {"markets": [market(p["series_ticker"][2:4], 900)], "cursor": ""}
        self.assertEqual(len(dcf.list_markets(get, ["TX", "NY"])), 3)
        self.assertEqual(calls, [("KXNYDATACENTERS", None), ("KXTXDATACENTERS", None), ("KXTXDATACENTERS", "c")])


if __name__ == "__main__":
    unittest.main()
