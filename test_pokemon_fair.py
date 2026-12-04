"""Tests for pokemon_fair (the Pokemon gate's TCGplayer fair values)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest import mock

import pokemon_fair as pf


def rules(item, k, d="Oct 31, 2026", word="above"):
    return (f"If the Ungraded Price of the {item} on Collectr is {word} ${k} "
            f"on {d}, then the market resolves to Yes.")


CLOSE = "2026-11-01T03:59:00Z"                    # 23:59 ET Oct 31
# Saturday 2026-10-03 12:00Z, 28.66 days before the close
NOW = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)
TAU = (datetime(2026, 11, 1, 3, 59, tzinfo=timezone.utc) - NOW
       ).total_seconds() / (pf.MONTH_DAYS * 86400)


def market(ev, item, k, close=CLOSE, strike_type="greater", word="above",
           d="Oct 31, 2026", ticker_k=None):
    return {"ticker": f"{ev}-{ticker_k if ticker_k is not None else k}",
            "event_ticker": ev, "floor_strike": float(k),
            "strike_type": strike_type, "close_time": close,
            "rules_primary": rules(item, k, d, word)}


CHA = market("KXPOKEMON-26OCTCHA", "Charizard", "194.14")
CHA_SPEC = {"item": "Charizard", "tcgplayer_id": 714372, "kind": "card",
            "printing": "Foil"}
# pricepoints as TCGplayer returned them on 2026-10-03
PP_CHA = [{"printingType": "Normal", "marketPrice": None, "listedMedianPrice": None},
          {"printingType": "Foil", "marketPrice": 171.77, "listedMedianPrice": 197.72}]
PP_BRG = [{"printingType": "Normal", "marketPrice": None, "listedMedianPrice": None},
          {"printingType": "Foil", "marketPrice": None, "listedMedianPrice": 5010.87}]
PP_ETB = [{"printingType": "Normal", "marketPrice": 295.73, "listedMedianPrice": 399.99},
          {"printingType": "Foil", "marketPrice": None, "listedMedianPrice": None}]


def price(v0, src="market", ts=None, moved_at=None):
    return {"v0": v0, "src": src, "market": v0 if src == "market" else None,
            "median": None, "printing": "Foil",
            "ts": NOW.timestamp() if ts is None else ts, "moved_at": moved_at}


class TestRules(unittest.TestCase):
    def test_the_october_rules_as_listed(self):
        live = {  # rules_primary of the seven October markets, 2026-10-03
            "Pikachu ex - 109 (30th Celebration)": "299.99", "Mew ex": "84.4",
            "Charizard": "194.14", "Mew - R/RGB": "6000.27",
            "Mew - G/RGB": "3738.75", "Mew - B/RGB": "5010.87",
            "30th Celebration Pokemon Center Elite Trainer Box": "313.44"}
        for item, k in live.items():
            r = pf.parse_rules(rules(item, k))
            self.assertEqual((r["item"], r["dir"], r["k"], r["date"]),
                             (item, "above", float(k), date(2026, 10, 31)), item)

    def test_other_shapes(self):
        r = pf.parse_rules(rules("Celebrations Ultra Premium Collection",
                                 "1,237.81", d="September 30, 2026"))
        self.assertEqual((r["k"], r["date"]), (1237.81, date(2026, 9, 30)))
        self.assertEqual(pf.parse_rules(rules("Squirtle", "27.82", word="below"))["dir"],
                         "below")
        self.assertIsNone(pf.parse_rules("If the Ungraded Price of the Squirtle on "
                                         "Collectr is above $27.82 on ?, then ..."))
        self.assertIsNone(pf.parse_rules(""))

    def test_item_names_compare_like_a_reader(self):
        self.assertEqual(pf.norm_item("Team Rocket’s  Moltres ex"),
                         pf.norm_item("team rocket's moltres EX"))
        self.assertNotEqual(pf.norm_item("Charizard"), pf.norm_item("Charmander"))


class TestModel(unittest.TestCase):
    def test_p_above(self):
        self.assertAlmostEqual(pf.p_above(100, 100, 1.0, 0.0, 0.2), 0.5, places=2)
        self.assertLess(pf.p_above(100, 100, 1.0, 0.0, 0.2), 0.5)  # strict, at cents
        self.assertLess(pf.p_above(100, 100, 1.0, -0.06, 0.18), 0.5)
        lo, hi = pf.p_above(90, 100, 1.0, 0, 0.2), pf.p_above(110, 100, 1.0, 0, 0.2)
        self.assertLess(lo, 0.5)
        self.assertGreater(hi, 0.5)
        self.assertAlmostEqual(lo + pf.p_above(100 * 100 / 90, 100, 1.0, 0, 0.2), 1.0,
                               delta=0.01)
        # no time left: the price is the answer
        self.assertEqual(pf.p_above(194.15, 194.14, 0.0, 0, 0.2), 1.0)
        self.assertEqual(pf.p_above(194.14, 194.14, 0.0, 0, 0.2), 0.0)

    def test_charizard_on_the_day(self):
        # TCGplayer 171.77 against the 194.14 strike, 28.7 days out: ~15c
        p = pf.p_above(171.77, 194.14, TAU, pf.MU_CARD, pf.SIGMA_CARD)
        self.assertAlmostEqual(p, 0.153, delta=0.01)

    def test_thin_items_keep_the_no_sale_mass(self):
        p, q = pf.p_thin(6000.27, 6000.27, TAU, -0.06, 0.25, 1.0)
        self.assertAlmostEqual(q, math.exp(-TAU), places=9)
        self.assertAlmostEqual(p, (1 - q) * pf.p_above(6000.27, 6000.27, TAU, -0.06, 0.25))
        self.assertLess(p, 0.3)
        p_up, _ = pf.p_thin(6100.0, 6000.27, TAU, -0.06, 0.25, 1.0)
        self.assertGreater(p_up, q)                   # an unmoved price above K wins
        p0, q0 = pf.p_thin(6000.27, 6000.27, TAU, -0.06, 0.25, 0.0)
        self.assertEqual((p0, q0), (0.0, 1.0))        # nothing ever sells


class TestPrice(unittest.TestCase):
    def test_collectr_reads_market_else_median(self):
        self.assertEqual(pf.pick_price(PP_CHA, "Foil")["v0"], 171.77)
        got = pf.pick_price(PP_BRG, "Foil")            # 26OCTMEWBRG's strike
        self.assertEqual((got["v0"], got["src"]), (5010.87, "median"))
        self.assertEqual(pf.pick_price(PP_ETB, "Normal")["v0"], 295.73)
        self.assertEqual(pf.pick_price(PP_CHA, None)["v0"], 171.77)   # one priced row

    def test_doubts_are_errors(self):
        self.assertIn("err", pf.pick_price(PP_CHA, "Normal"))     # no price there
        self.assertIn("err", pf.pick_price(PP_CHA, "Reverse Holofoil"))
        self.assertIn("err", pf.pick_price([], "Foil"))
        both = [dict(PP_CHA[1], printingType="Normal"), PP_CHA[1]]
        self.assertIn("err", pf.pick_price(both, None))           # ambiguous
        self.assertIn("err", pf.pick_price({"error": "x"}, "Foil"))


class TestEntries(unittest.TestCase):
    def test_liquid_card(self):
        e = pf.market_entry(CHA, CHA_SPEC, price(171.77), 71, NOW)
        self.assertEqual((e["pid"], e["kind"], e["thin"], e["src"]),
                         (714372, "card", False, "market"))
        self.assertAlmostEqual(e["p"], pf.p_above(171.77, 194.14, TAU, pf.MU_CARD,
                                                  pf.SIGMA_CARD))
        self.assertAlmostEqual(e["tau_m"], TAU, places=3)

    def test_thin_and_median_items(self):
        brg = market("KXPOKEMON-26OCTMEWBRG", "Mew - B/RGB", "5010.87")
        spec = {"item": "Mew - B/RGB", "tcgplayer_id": 717609, "kind": "card",
                "printing": "Foil"}
        e = pf.market_entry(brg, spec, price(5010.87, src="median"), 60, NOW)
        self.assertTrue(e["thin"])                    # median source, however many sellers
        self.assertEqual(e["sigma"], pf.THIN_SIGMA)
        self.assertIn("q", e)
        e = pf.market_entry(CHA, CHA_SPEC, price(171.77), 4, NOW)
        self.assertTrue(e["thin"])                    # 4 sellers

    def test_sealed_uses_the_sealed_walk(self):
        etb = market("KXPOKEMON-26OCT30TCELPO",
                     "30th Celebration Pokemon Center Elite Trainer Box", "313.44")
        spec = {"item": "30th Celebration Pokemon Center Elite Trainer Box",
                "tcgplayer_id": 704144, "kind": "sealed", "printing": "Normal"}
        e = pf.market_entry(etb, spec, price(295.73), 130, NOW)
        self.assertEqual((e["kind"], e["mu"], e["sigma"]),
                         ("sealed", pf.MU_SEALED, pf.SIGMA_SEALED))

    def test_every_doubt_is_an_error(self):
        ok = (CHA, CHA_SPEC, price(171.77), 71)
        def err(m=ok[0], spec=ok[1], pr=ok[2], sellers=ok[3]):
            return pf.market_entry(m, spec, pr, sellers, NOW).get("err")
        self.assertIsNone(err())
        self.assertIn("unmapped", err(spec=None))
        # the September code reuse: CHA was Charmander
        self.assertIn("rules name", err(m=market("KXPOKEMON-26OCTCHA", "Charmander", "39.87")))
        self.assertIn("strike mismatch", err(m=market("KXPOKEMON-26OCTCHA", "Charizard",
                                                      "194.14", ticker_k="194.15")))
        self.assertIn("rules date", err(m=market("KXPOKEMON-26OCTCHA", "Charizard",
                                                 "194.14", d="Oct 30, 2026")))
        self.assertIn("below", err(m=market("KXPOKEMON-26OCTCHA", "Charizard", "194.14",
                                            word="below")))
        self.assertIn("strike_type", err(m=market("KXPOKEMON-26OCTCHA", "Charizard",
                                                  "194.14", strike_type="less")))
        self.assertIn("rules:", err(m=dict(CHA, rules_primary="Will it rain?")))
        self.assertIn("no TCGplayer read", err(pr=None))
        self.assertIn("TCGplayer 714372", err(pr={"err": "no Foil printing on TCGplayer"}))
        self.assertIn("seller count", err(sellers=None))
        self.assertIn("check the mapping", err(pr=price(80.0)))   # 194.14 -> 80: x0.41
        self.assertIsNone(err(pr=price(120.0)))                    # -48% is a move


class FakeResp:
    def __init__(self, js, status=200):
        self.js, self.status_code = js, status

    def json(self):
        return self.js

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    """TCGplayer by URL: pricepoints[pid], details[pid] (sellers), search."""

    def __init__(self):
        self.pricepoints, self.sellers, self.search = {}, {}, []
        self.searches = {}                         # query -> results (else .search)
        self.calls, self.posts = [], []
        self.down = set()

    def get(self, url, timeout=None):
        self.calls.append(url)
        pid = int(url.split("/product/")[1].split("/")[0])
        if pid in self.down:
            raise RuntimeError("timed out")
        if url.endswith("/pricepoints"):
            return FakeResp(self.pricepoints[pid])
        return FakeResp({"sellers": self.sellers.get(pid)})

    def post(self, url, params=None, json=None, timeout=None):
        self.posts.append(params["q"])
        return FakeResp({"results": [{"results": self.searches.get(
            params["q"], self.search)}]})


class TestWatch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="poke_")
        self.map = os.path.join(self.dir, "products.json")
        self._write_map({"KXPOKEMON-26OCTCHA": dict(CHA_SPEC, verified="t")})
        self.family = [CHA, market("KXPOKEMON-26OCTMEWEX", "Mew ex", "84.4")]
        self.kalshi_calls = 0
        self.s = FakeSession()
        self.s.pricepoints[714372] = PP_CHA
        self.s.sellers[714372] = 71.0
        p = mock.patch.object(pf, "TCG_MIN_GAP_SECS", 0.0)
        p.start()
        self.addCleanup(p.stop)

    def _write_map(self, events):
        with open(self.map, "w", encoding="utf-8") as f:
            json.dump({"events": events}, f)

    def _get_json(self, path, params):
        self.kalshi_calls += 1
        self.assertEqual((path, params["series_ticker"], params["status"]),
                         ("/markets", "KXPOKEMON", "open"))
        return {"markets": self.family, "cursor": ""}

    def _watch(self):
        return pf.PokemonWatch(self._get_json, session=self.s, products_file=self.map)

    def test_refresh_end_to_end_without_the_network(self):
        w = self._watch()
        snap = w.refresh(NOW.timestamp())
        cha = snap["markets"]["KXPOKEMON-26OCTCHA-194.14"]
        self.assertAlmostEqual(cha["p"], 0.153, delta=0.01)
        self.assertEqual(cha["price_ts"], NOW.timestamp())
        self.assertIn("unmapped", snap["markets"]["KXPOKEMON-26OCTMEWEX-84.4"]["err"])
        self.assertEqual(snap["unmapped"], ["KXPOKEMON-26OCTMEWEX"])
        self.assertEqual(snap["errors"], [])
        self.assertEqual(snap["prices"]["714372"]["sellers"], 71.0)
        # only mapped items are read from TCGplayer
        self.assertTrue(all("/714372/" in u for u in self.s.calls))

    def test_meta_cadence_and_a_live_map(self):
        w = self._watch()
        t0 = NOW.timestamp()
        w.refresh(t0)
        w.refresh(t0 + 180)
        self.assertEqual(self.kalshi_calls, 1)           # markets every 15 minutes
        n_details = sum(u.endswith("/details") for u in self.s.calls)
        self.assertEqual(n_details, 1)
        # a new month mapped on main: picked up on the next refresh by mtime
        self._write_map({"KXPOKEMON-26OCTCHA": CHA_SPEC,
                         "KXPOKEMON-26OCTMEWEX": {"item": "Mew ex", "tcgplayer_id": 696688,
                                                  "kind": "card", "printing": "Foil"}})
        os.utime(self.map, (t0 + 5, t0 + 5))
        self.s.pricepoints[696688] = [{"printingType": "Foil", "marketPrice": 70.33,
                                       "listedMedianPrice": 86.82}]
        self.s.sellers[696688] = 189.0
        snap = w.refresh(t0 + 360)
        self.assertIn("p", snap["markets"]["KXPOKEMON-26OCTMEWEX-84.4"])
        self.assertEqual(snap["unmapped"], [])

    def test_a_jump_is_stamped_and_a_failed_read_ages_out(self):
        w = self._watch()
        t0 = NOW.timestamp()
        w.refresh(t0)
        self.s.pricepoints[714372] = [dict(PP_CHA[1], marketPrice=172.50)]
        snap = w.refresh(t0 + 180)                        # +0.4%: not a jump
        self.assertIsNone(snap["markets"]["KXPOKEMON-26OCTCHA-194.14"]["moved_at"])
        self.s.pricepoints[714372] = [dict(PP_CHA[1], marketPrice=190.00)]
        e = w.refresh(t0 + 360)["markets"]["KXPOKEMON-26OCTCHA-194.14"]
        self.assertEqual(e["moved_at"], t0 + 360)
        self.assertAlmostEqual(e["last_move"], math.log(190 / 172.5), places=4)
        self.s.down.add(714372)                            # TCGplayer stops answering
        snap = w.refresh(t0 + 540)
        e = snap["markets"]["KXPOKEMON-26OCTCHA-194.14"]
        self.assertEqual((e["v0"], e["price_ts"]), (190.0, t0 + 360))   # last good
        self.assertTrue(any(x.startswith("price 714372") for x in snap["errors"]))

    def test_no_seller_count_fails_closed_until_one_arrives(self):
        self.s.sellers[714372] = None
        w = self._watch()
        snap = w.refresh(NOW.timestamp())
        self.assertIn("seller count",
                      snap["markets"]["KXPOKEMON-26OCTCHA-194.14"]["err"])
        self.s.sellers[714372] = 71.0                     # retried before the meta refresh
        snap = w.refresh(NOW.timestamp() + 180)
        self.assertIn("p", snap["markets"]["KXPOKEMON-26OCTCHA-194.14"])

    def test_a_broken_map_keeps_the_last_good_one(self):
        w = self._watch()
        w.refresh(NOW.timestamp())
        with open(self.map, "w", encoding="utf-8") as f:
            f.write("{not json")
        os.utime(self.map, (NOW.timestamp() + 9, NOW.timestamp() + 9))
        snap = w.refresh(NOW.timestamp() + 180)
        self.assertIn("p", snap["markets"]["KXPOKEMON-26OCTCHA-194.14"])
        self.assertTrue(any(x.startswith("map:") for x in snap["errors"]))

    def test_load_products_drops_malformed_entries(self):
        self._write_map({"A": {"item": "x", "tcgplayer_id": "12", "kind": "card"},
                         "B": {"item": "x", "tcgplayer_id": "abc"},
                         "C": {"item": "x", "tcgplayer_id": 5, "kind": "graded"},
                         "D": {"tcgplayer_id": 5}, "E": "nope"})
        got = pf.load_products(self.map)
        self.assertEqual(list(got), ["A"])
        self.assertEqual((got["A"]["tcgplayer_id"], got["A"]["printing"]), (12, None))

    def test_suggest_lists_exact_names_first(self):
        self.s.search = [
            {"productId": 717605, "productName": "Mew ex - 152/128",
             "setName": "ME: 30th Celebration", "marketPrice": 98.18},
            {"productId": 704193, "productName": "30th Celebration Figure Collection [Mew]",
             "setName": "ME: 30th Celebration", "marketPrice": 124.92},
            {"productId": 696688, "productName": "Mew ex - 158/128",
             "setName": "ME: 30th Celebration", "marketPrice": 70.33}]
        self.s.pricepoints[717605] = [{"printingType": "Foil", "marketPrice": 98.18,
                                       "listedMedianPrice": 99.0}]
        self.s.pricepoints[696688] = [{"printingType": "Foil", "marketPrice": 70.33,
                                       "listedMedianPrice": 86.82}]
        lines = pf.suggest(self._get_json, session=self.s, products_file=self.map)
        self.assertTrue(lines[0].startswith("KXPOKEMON-26OCTMEWEX  item 'Mew ex'"))
        self.assertEqual(len(lines), 4)                  # the two exact names only
        self.assertTrue(lines[1].startswith("    auto-map: no -- item not in"))
        self.assertIn("717605", lines[2])
        self.assertIn("696688", lines[3])

    def test_suggest_reads_the_december_form(self):
        self.family = [market("KXPOKEMON-26DECMEWEX0AF",
                              "Mew ex #158/128 (30th Celebration, Holofoil)", "32.25",
                              close=DEC_CLOSE, d="Dec 31, 2026")]
        self.s.search = [hit(717605, "Mew ex - 152/128", "ME: 30th Celebration", "152/128"),
                         hit(696688, "Mew ex - 158/128", "ME: 30th Celebration", "158/128")]
        self.s.pricepoints[717605] = [{"printingType": "Foil", "marketPrice": 72.91}]
        self.s.pricepoints[696688] = [{"printingType": "Foil", "marketPrice": 36.66}]
        lines = pf.suggest(self._get_json, session=self.s, products_file=self.map)
        self.assertIn("auto-map: 696688 Mew ex - 158/128, ME: 30th Celebration "
                      "(Foil, card) 36.66 +12.8%", lines[1])
        self.assertEqual(len(lines), 3)                  # 158/128 only: the number
        self.assertIn("= ", lines[2])


DEC_CLOSE = "2027-01-01T04:59:00Z"                # 23:59 ET Dec 31
DEC_NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def hit(pid, name, set_name, number=None):
    """A TCGplayer search result as the site returns it."""
    return {"productId": float(pid), "productName": name, "setName": set_name,
            "customAttributes": {"number": number}}


def dec_market(code, item, k):
    return market(f"KXPOKEMON-26DEC{code}", item, k, close=DEC_CLOSE, d="Dec 31, 2026")


class TestAutoMapMatch(unittest.TestCase):
    def test_items_in_the_december_form(self):
        cases = {
            "Mew ex #158/128 (30th Celebration, Holofoil)":
                ("Mew ex", "158/128", "30th Celebration", "Holofoil"),
            "Pikachu ex - 109 (30th Celebration) #109 (Mega Evolution Promos, Holofoil)":
                ("Pikachu ex - 109 (30th Celebration)", "109", "Mega Evolution Promos",
                 "Holofoil"),
            "Gengar (Cosmos Holo) (EB Games Exclusive) #050/088 (Miscellaneous Cards "
            "& Products, Holofoil)": ("Gengar (Cosmos Holo) (EB Games Exclusive)",
                                      "050/088", "Miscellaneous Cards & Products",
                                      "Holofoil"),
            "Ascended Heroes Pokemon Center Elite Trainer Box (Exclusive) (Ascended "
            "Heroes, Normal)": ("Ascended Heroes Pokemon Center Elite Trainer Box "
                                "(Exclusive)", None, "Ascended Heroes", "Normal"),
            "Mew #G/RGB (30th Celebration, Holofoil)":
                ("Mew", "G/RGB", "30th Celebration", "Holofoil"),
            "Charizard #4/102 (30th Celebration: Classic Collection, Holofoil)":
                ("Charizard", "4/102", "30th Celebration: Classic Collection", "Holofoil")}
        for item, want in cases.items():
            it = pf.parse_item(item)
            self.assertEqual((it["name"], it["num"], it["set"], it["printing"]), want)
        for old in ("Mew ex", "Mew - R/RGB", "Pikachu ex - 109 (30th Celebration)"):
            self.assertIsNone(pf.parse_item(old))     # October's bare names

    def test_name_and_number(self):
        mew = pf.parse_item("Mew ex #158/128 (30th Celebration, Holofoil)")
        c = lambda name, num=None: {"pid": 1, "name": name, "set": "x", "number": num}
        self.assertTrue(pf.names_item(mew, c("Mew ex - 158/128", "158/128")))
        self.assertTrue(pf.names_item(mew, c("Mew ex - 158/128")))        # no number field
        self.assertFalse(pf.names_item(mew, c("Mew ex - 152/128", "152/128")))
        self.assertFalse(pf.names_item(mew, c("Mew ex", "152/128")))
        cha = pf.parse_item("Charizard #4/102 (30th Celebration: Classic Collection, Holofoil)")
        self.assertTrue(pf.names_item(cha, c("Charizard", "004/102")))      # bare name, zeros
        self.assertFalse(pf.names_item(cha, c("Charizard")))                # bare, no number
        self.assertFalse(pf.names_item(cha, c("Charizard - 4/102 (CoroCoro Promo)", "004/102")))
        box = pf.parse_item("Celebrations Ultra Premium Collection (Celebrations, Normal)")
        self.assertTrue(pf.names_item(box, c("Celebrations Ultra-Premium Collection")))
        self.assertFalse(pf.names_item(box, c("Celebrations Ultra-Premium Collection Case")))
        self.assertFalse(pf.names_item(box, c("Celebrations Ultra Premium Collection", "1")))

    def test_the_set_picks_one_or_none(self):
        cha = pf.parse_item("Charizard #4/102 (30th Celebration: Classic Collection, Holofoil)")
        cands = [{"pid": 714372, "name": "Charizard", "number": "4/102",
                  "set": "ME: 30th Celebration Classic Collection"},
                 {"pid": 250320, "name": "Charizard", "number": "4/102",
                  "set": "Celebrations: Classic Collection"}]
        self.assertEqual(pf.pick_product(cha, cands)[0]["pid"], 714372)
        promo = pf.parse_item("Bulbasaur #037 (Mega Evolution Promos, Holofoil)")
        got, note = pf.pick_product(promo, [{"pid": 684461, "name": "Bulbasaur - 037",
                                             "number": "037", "set": "ME: Mega Evolution Promo"}])
        self.assertEqual((got["pid"], note), (684461, ""))        # Promos ~ Promo
        bw = pf.parse_item("Blooming Waters Premium Collection (Miscellaneous Cards & "
                           "Products, Normal)")
        got, note = pf.pick_product(bw, [{"pid": 609597, "set": "SV: Scarlet & Violet 151",
                                          "name": "Blooming Waters Premium Collection"}])
        self.assertEqual((got["pid"], note), (609597, "set differs"))
        two = [dict(cands[0], set="A"), dict(cands[1], set="B")]
        self.assertIsNone(pf.pick_product(cha, two)[0])           # two names, no set: no
        self.assertIsNone(pf.pick_product(cha, [cands[0], dict(cands[0], pid=9)])[0])
        self.assertEqual(pf.pick_product(cha, [])[1], pf.NO_NAME_MATCH)


class TestAutoMapDecember(unittest.TestCase):
    """The auto-map replayed on TCGplayer as read 2026-12-04 ~12:00Z with no
    December hand entries: it must take what was mapped by hand, nothing
    else, and leave the Mew RGBs to the product holds."""

    def setUp(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "test_pokemon_fair_dec2026.json"), encoding="utf-8") as f:
            self.fx = json.load(f)
        with open(SHIPPED_MAP, encoding="utf-8") as f:
            self.shipped = json.load(f)
        self.dir = tempfile.mkdtemp(prefix="poke_dec_")
        p = mock.patch.object(pf, "TCG_MIN_GAP_SECS", 0.0)
        p.start()
        self.addCleanup(p.stop)

    def _run(self, keep_product_holds):
        mp = os.path.join(self.dir, f"map{int(keep_product_holds)}.json")
        m = {"events": {k: v for k, v in self.shipped["events"].items() if "26DEC" not in k}}
        if keep_product_holds:
            m["_held_products"] = self.shipped["_held_products"]
        with open(mp, "w", encoding="utf-8") as f:
            json.dump(m, f)
        s = FakeSession()
        s.searches = self.fx["search"]
        s.pricepoints = {int(k): v for k, v in self.fx["pricepoints"].items()}
        s.sellers = {int(k): 50.0 for k in self.fx["pricepoints"]}
        sent = []
        w = pf.PokemonWatch(lambda p, q: {"markets": self.fx["markets"], "cursor": ""},
                            session=s, products_file=mp,
                            auto_file=os.path.join(self.dir, f"auto{int(keep_product_holds)}.json"),
                            alert=lambda body, key: sent.append(body))
        w.refresh(DEC_NOW.timestamp())
        snap = w.refresh(DEC_NOW.timestamp() + pf.AUTOMAP_RETRY_SECS + 1)
        return w, snap, sent

    def test_it_takes_exactly_the_hand_map(self):
        w, snap, sent = self._run(keep_product_holds=True)
        hand = {k: (v["tcgplayer_id"], v["printing"], v["kind"])
                for k, v in self.shipped["events"].items() if "26DEC" in k}
        got = {k: (v["tcgplayer_id"], v["printing"], v["kind"]) for k, v in w.auto.items()}
        self.assertEqual(got, hand)                                 # all 22, nothing else
        self.assertEqual(sum("p" in e for e in snap["markets"].values()), 22)
        self.assertEqual({e["map"] for e in snap["markets"].values() if "p" in e}, {"auto"})
        mews = {"KXPOKEMON-26DECMEW514", "KXPOKEMON-26DECMEW785", "KXPOKEMON-26DECMEW8FE"}
        self.assertEqual(set(snap["automap"]["failed"]), mews)
        self.assertTrue(all(w.auto_fail[ev]["held"] for ev in mews))
        self.assertEqual(len(sent), 1)                              # one email
        self.assertTrue(sent[0].startswith("KXPOKEMON auto-map: 22 newly mapped and "
                                           "quoting, 3 held."))
        self.assertNotIn("NOT MAPPED", sent[0])
        self.assertIn("609597", sent[0])
        self.assertIn("set differs", sent[0])                       # Blooming Waters
        sent[0].encode("ascii")

    def test_without_the_holds_the_gap_alone_does_not_stop_the_mews(self):
        # the gap bound guards the product, not junk sales: G (-16%) and B
        # (-23%) clear 25%, R (-26%) does not
        w, snap, sent = self._run(keep_product_holds=False)
        self.assertEqual({k for k in w.auto if "MEW" in k and "MEWEX" not in k},
                         {"KXPOKEMON-26DECMEW514", "KXPOKEMON-26DECMEW785"})
        self.assertIn("past the 25% auto-map bound",
                      w.auto_fail["KXPOKEMON-26DECMEW8FE"]["err"])
        self.assertIn("1 NOT mapped", sent[0])


class TestAutoMapWatch(unittest.TestCase):
    BUL = ("BUL", "Bulbasaur #037 (Mega Evolution Promos, Holofoil)", "18.18")
    MEW = ("MEWEX0AF", "Mew ex #158/128 (30th Celebration, Holofoil)", "32.25")

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="poke_auto_")
        self.map = os.path.join(self.dir, "products.json")
        self.auto = os.path.join(self.dir, "auto.json")
        self._write_map({})
        self.family = [dec_market(*self.BUL), dec_market(*self.MEW)]
        self.s = FakeSession()
        self.s.searches = {
            "Bulbasaur 037": [hit(684461, "Bulbasaur - 037", "ME: Mega Evolution Promo", "037")],
            "Mew ex 158/128": [hit(696688, "Mew ex - 158/128", "ME: 30th Celebration",
                                   "158/128")]}
        self.s.pricepoints = {684461: [{"printingType": "Foil", "marketPrice": 18.58}],
                              696688: [{"printingType": "Foil", "marketPrice": 45.0}]}
        self.s.sellers = {684461: 40.0, 696688: 189.0}
        self.sent = []
        for k, v in (("TCG_MIN_GAP_SECS", 0.0),):
            p = mock.patch.object(pf, k, v)
            p.start()
            self.addCleanup(p.stop)

    def _write_map(self, events, **extra):
        with open(self.map, "w", encoding="utf-8") as f:
            json.dump(dict(extra, events=events), f)
        self._n = getattr(self, "_n", 0) + 1             # a new mtime per write
        os.utime(self.map, (1.7e9 + 10 * self._n, 1.7e9 + 10 * self._n))

    def _watch(self, alert=True):
        return pf.PokemonWatch(lambda p, q: {"markets": self.family, "cursor": ""},
                               session=self.s, products_file=self.map, auto_file=self.auto,
                               alert=(lambda body, key: self.sent.append((body, key)))
                               if alert else None)

    def test_maps_alerts_once_and_survives_a_restart(self):
        t0 = DEC_NOW.timestamp()
        w = self._watch()
        snap = w.refresh(t0)
        bul = snap["markets"]["KXPOKEMON-26DECBUL-18.18"]
        self.assertIn("p", bul)
        self.assertEqual((bul["pid"], bul["map"]), (684461, "auto"))
        self.assertIn("+33.3%", snap["automap"]["failed"]["KXPOKEMON-26DECMEWEX0AF"])
        self.assertEqual(self.sent, [])                 # Mew ex gets its second try first
        w.refresh(t0 + 180)                             # not due yet: no search
        self.assertEqual(self.s.posts, ["Bulbasaur 037", "Mew ex 158/128"])
        w.refresh(t0 + pf.AUTOMAP_RETRY_SECS)
        self.assertEqual(len(self.sent), 1)
        body = self.sent[0][0]
        self.assertTrue(body.startswith("KXPOKEMON auto-map: 1 newly mapped and quoting, "
                                        "1 NOT mapped (standing aside)."))
        self.assertIn("KXPOKEMON-26DECMEWEX0AF  'Mew ex #158/128 (30th Celebration, "
                      "Holofoil)'  K 32.25: TCGplayer 696688", body)
        w.refresh(t0 + 3 * pf.AUTOMAP_RETRY_SECS)
        self.assertEqual(len(self.sent), 1)             # never twice
        # a restart: the map comes back from the file, the alert is remembered
        n_posts = len(self.s.posts)
        w2 = self._watch()
        self.assertIn("KXPOKEMON-26DECBUL", w2.auto)
        w2.refresh(t0 + 4 * pf.AUTOMAP_RETRY_SECS)
        w2.refresh(t0 + 5 * pf.AUTOMAP_RETRY_SECS)
        self.assertEqual(self.s.posts[n_posts:], ["Mew ex 158/128"] * 2)   # Bulbasaur kept
        self.assertEqual(len(self.sent), 1)
        # Mew ex comes back within the bound: mapped, and said once
        self.s.pricepoints[696688] = [{"printingType": "Foil", "marketPrice": 36.66}]
        snap = w2.refresh(t0 + 6 * pf.AUTOMAP_RETRY_SECS)
        self.assertIn("p", snap["markets"]["KXPOKEMON-26DECMEWEX0AF-32.25"])
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1][0].startswith("KXPOKEMON auto-map: 1 newly mapped "
                                                   "and quoting."))
        self.assertNotEqual(self.sent[0][1], self.sent[1][1])    # the Alerter's dedupe key

    def test_hand_entries_and_holds_win(self):
        self._write_map(
            {"KXPOKEMON-26DECBUL": {"item": self.BUL[1], "tcgplayer_id": 999,
                                    "kind": "card", "printing": "Foil"}},
            _held={"KXPOKEMON-26DECMEWEX0AF": "Jack's call"})
        self.s.pricepoints[999] = [{"printingType": "Foil", "marketPrice": 18.0}]
        self.s.sellers[999] = 30.0
        w = self._watch()
        snap = w.refresh(DEC_NOW.timestamp())
        self.assertEqual(snap["markets"]["KXPOKEMON-26DECBUL-18.18"]["pid"], 999)
        self.assertNotIn("map", snap["markets"]["KXPOKEMON-26DECBUL-18.18"])
        self.assertEqual(self.s.posts, [])              # neither is searched
        self.assertEqual(snap["automap"]["held"], ["KXPOKEMON-26DECMEWEX0AF"])
        w.refresh(DEC_NOW.timestamp() + pf.AUTOMAP_RETRY_SECS)
        self.assertEqual(self.sent, [])                 # nothing for a human here

    def test_a_product_hold_and_one_added_later(self):
        self.s.pricepoints[696688] = [{"printingType": "Foil", "marketPrice": 36.66}]
        self._write_map({}, _held_products={"696688": "junk sales"})
        w = self._watch()
        t0 = DEC_NOW.timestamp()
        snap = w.refresh(t0)
        self.assertTrue(w.auto_fail["KXPOKEMON-26DECMEWEX0AF"]["held"])
        self.assertIn("_held_products: junk sales",
                      snap["automap"]["failed"]["KXPOKEMON-26DECMEWEX0AF"])
        self.assertEqual(len(self.sent), 1)             # Bulbasaur; Mew ex as held
        self.assertIn("1 newly mapped and quoting, 1 held.", self.sent[0][0])
        # Jack holds Bulbasaur's product after it mapped: out on the next read
        self._write_map({}, _held_products={"696688": "junk sales", "684461": "no"})
        snap = w.refresh(t0 + 180)
        self.assertIn("unmapped", snap["markets"]["KXPOKEMON-26DECBUL-18.18"]["err"])

    def test_last_months_item_carries_without_a_search(self):
        self._write_map({"KXPOKEMON-26NOVBUL": {
            "item": self.BUL[1], "tcgplayer_id": 684461, "kind": "card",
            "printing": "Foil", "product": "Bulbasaur - 037, ME: Mega Evolution Promo"}})
        self.family = [dec_market(*self.BUL)]
        w = self._watch()
        snap = w.refresh(DEC_NOW.timestamp())
        self.assertEqual(snap["markets"]["KXPOKEMON-26DECBUL-18.18"]["pid"], 684461)
        self.assertEqual(self.s.posts, [])
        self.assertEqual(w.auto["KXPOKEMON-26DECBUL"]["why"], "same item as KXPOKEMON-26NOVBUL")

    def test_a_set_miss_needs_the_tighter_gap(self):
        bw = ("BLOWATPR", "Blooming Waters Premium Collection (Miscellaneous Cards & "
                          "Products, Normal)", "313.38")
        self.family = [dec_market(*bw)]
        self.s.searches["Blooming Waters Premium Collection"] = [
            hit(609597, "Blooming Waters Premium Collection", "SV: Scarlet & Violet 151"),
            hit(618718, "Code Card - Blooming Waters Premium Collection",
                "Miscellaneous Cards & Products", "")]
        self.s.pricepoints[609597] = [{"printingType": "Normal", "marketPrice": 340.0}]
        self.s.sellers[609597] = 60.0
        w = self._watch()
        snap = w.refresh(DEC_NOW.timestamp())           # +8.1%: fine in-set, not here
        self.assertIn("past the 5% auto-map bound",
                      snap["automap"]["failed"]["KXPOKEMON-26DECBLOWATPR"])
        self.s.pricepoints[609597] = [{"printingType": "Normal", "marketPrice": 314.64}]
        snap = w.refresh(DEC_NOW.timestamp() + pf.AUTOMAP_RETRY_SECS)
        self.assertIn("p", snap["markets"]["KXPOKEMON-26DECBLOWATPR-313.38"])

    def test_off_switch_and_no_alert_without_a_sink(self):
        with mock.patch.object(pf, "AUTOMAP_ENABLE", False):
            snap = self._watch().refresh(DEC_NOW.timestamp())
        self.assertEqual(self.s.posts, [])
        self.assertEqual(len(snap["unmapped"]), 2)
        w = self._watch(alert=False)                    # the CLI dry run
        w.refresh(DEC_NOW.timestamp())
        w.refresh(DEC_NOW.timestamp() + pf.AUTOMAP_RETRY_SECS)
        self.assertEqual(self.sent, [])
        self.assertIn("KXPOKEMON-26DECBUL", w.auto)

    def test_a_failed_search_is_a_retry_not_a_crash(self):
        def boom(*a, **k):
            raise RuntimeError("HTTP 503")
        self.s.post = boom
        w = self._watch()
        snap = w.refresh(DEC_NOW.timestamp())
        self.assertIn("TCGplayer read failed", snap["automap"]["failed"]["KXPOKEMON-26DECBUL"])
        self.assertEqual(snap["errors"], [])


SHIPPED_MAP = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "pokemon_products.json")
# December 2026 as mapped 2026-12-04: event code -> (TCGplayer id, kind)
DEC_2026 = {
    "151ULTCO": (502005, "sealed"), "30TCELPO": (704144, "sealed"),
    "ASCHEREL": (668496, "sealed"), "ASCHERPO": (668497, "sealed"),
    "BLOWATPR": (609597, "sealed"), "BUL": (684461, "card"),
    "CELULTPR": (245140, "sealed"), "CHA2FD": (684462, "card"),
    "CHA5D7": (714372, "card"), "CHAEX": (517045, "card"),
    "FIRPARIL": (673436, "sealed"), "GENCOSHO": (686505, "card"),
    "MEGCHAXE579": (659612, "card"), "MEGCHAXEC41": (654213, "sealed"),
    "MEGRAYEX3F0": (728061, "card"), "MEGRAYEX448": (728062, "card"),
    "MEWEX0AF": (696688, "card"), "MEWEXA13": (696687, "card"),
    "PERORDBO": (672394, "sealed"), "PERORDPO": (672404, "sealed"),
    "PIKEX109": (713256, "card"), "SQU": (684463, "card")}


class TestShippedMap(unittest.TestCase):
    def test_the_december_map_as_mapped_and_the_mew_rgbs_held(self):
        got = pf.load_products(SHIPPED_MAP)
        dec = {k[len("KXPOKEMON-26DEC"):]: (v["tcgplayer_id"], v["kind"])
               for k, v in got.items() if k.startswith("KXPOKEMON-26DEC")}
        self.assertEqual(dec, DEC_2026)
        for k, v in got.items():
            if k.startswith("KXPOKEMON-26DEC"):
                # "<name> #<number> (<set>, <printing>)": a number is a card,
                # Holofoil is TCGplayer's Foil and sealed is Normal
                self.assertEqual(" #" in v["item"], v["kind"] == "card", k)
                self.assertEqual(v["printing"],
                                 "Foil" if v["item"].endswith(", Holofoil)") else "Normal", k)
        with open(SHIPPED_MAP, encoding="utf-8") as f:
            held = json.load(f)["_held"]
        mews = {"KXPOKEMON-26DECMEW514", "KXPOKEMON-26DECMEW785", "KXPOKEMON-26DECMEW8FE"}
        self.assertTrue(mews <= set(held))
        self.assertFalse(mews & set(got))                 # held = unmapped, fail closed
        _, held_products, _ = pf.load_extras(SHIPPED_MAP)
        self.assertEqual(set(held_products), {717607, 717608, 717609})

    def test_the_october_map_matches_the_listed_rules(self):
        got = {k: v for k, v in pf.load_products(SHIPPED_MAP).items()
               if k.startswith("KXPOKEMON-26OCT")}
        want = {"KXPOKEMON-26OCTCHA": ("Charizard", 714372),
                "KXPOKEMON-26OCTMEWEX": ("Mew ex", 696688),
                "KXPOKEMON-26OCTPIKEX109": ("Pikachu ex - 109 (30th Celebration)", 713256),
                "KXPOKEMON-26OCTMEWRRG": ("Mew - R/RGB", 717607),
                "KXPOKEMON-26OCTMEWGRG": ("Mew - G/RGB", 717608),
                "KXPOKEMON-26OCTMEWBRG": ("Mew - B/RGB", 717609),
                "KXPOKEMON-26OCT30TCELPO": (
                    "30th Celebration Pokemon Center Elite Trainer Box", 704144)}
        self.assertEqual({k: (v["item"], v["tcgplayer_id"]) for k, v in got.items()}, want)
        self.assertEqual(got["KXPOKEMON-26OCT30TCELPO"]["kind"], "sealed")
        self.assertEqual(got["KXPOKEMON-26OCT30TCELPO"]["printing"], "Normal")


if __name__ == "__main__":
    unittest.main()
