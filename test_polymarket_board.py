"""polymarket_board: what the Polymarket bot does not quote, what is new and what is coming, for
its page (Jack 2026-12-30)."""
import imm_test_sandbox  # never the live run-logs
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import polymarket_board as pb
import polymarket_fair as pf
from polymarket_us_client import PolymarketUSError

KPI, KPI2 = "kpic-googl-fy27capexg-2099-03-01-above-275b", "kpic-googl-fy27capexg-2099-03-01-above-300b"
KPI_OUT = "guidance, spending, launches and private companies: off, as on Kalshi"
SHIP, COIN, DEM = "stsc-suez-2099-02-01-a", "cpc-btc-100k-01-31-2099", "ewc-usp-party-2028-11-07-dem"
RAIN = "raincli-nyc-2099-01-01-any"
Q = {KPI: "Alphabet capex guidance", KPI2: "Alphabet capex guidance", SHIP: "Ships through Suez", COIN: "Bitcoin at 100k", DEM: "Winning party 2028",
     RAIN: "Rain in New York"}


def iso(t):
    return t.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def program(slug, cat, pool=100.0, period="daily_event", start=None, end=None, status="active", event=None, **kw):
    tp = {"programId": "p-" + slug.split("-")[0], "programType": "liquidityProgram", "status": status, "period": period, "rewardPool": pool,
          "start": start and iso(start), "end": end and iso(end), "discountFactor": 0.5, "targetSize": 100}
    return {"marketSlug": slug, "category": cat, "instrumentState": "INSTRUMENT_STATE_OPEN", "timePeriods": [tp], "eventStartTime": event and iso(event), **kw}


def book(bid, ask, size=200.0):
    return {"bids": [{"px": {"value": str(bid)}, "qty": str(size)}], "offers": [{"px": {"value": str(ask)}, "qty": str(size)}],
            "state": "MARKET_STATE_OPEN", "stats": {"sharesTraded": "70", "lastTradePx": {"value": "0.41"}}}


class Exchange:
    def __init__(self):
        self.quotes = {s: (0.40, 0.42) for s in Q}
        self.pending, self.read, self.fail, self.since = [], [], {}, {}

    def markets(self, slug, limit):
        return [{"slug": s, "question": Q[s], "title": s, "bestBidQuote": {"value": str(self.quotes[s][0])} if self.quotes[s][0] else None,
                 "bestAskQuote": {"value": str(self.quotes[s][1])}, "orderPriceMinTickSize": 0.01, "minimumTradeQty": 1,
                 "startDate": iso(self.since.get(s, datetime(2026, 12, 1, tzinfo=timezone.utc)))} for s in slug]

    def incentives(self, statuses, keep):
        return [p for p in self.pending if keep(p)] if statuses == ("pending",) else 1 / 0

    def book(self, slug):
        self.read.append(slug)
        if slug in self.fail:
            raise PolymarketUSError(self.fail[slug], "no", "GET", slug)
        return book(*self.quotes[slug])


class Rules(unittest.TestCase):
    def test_which_rows_the_page_is_about(self):
        row = program(KPI, "FIN")
        self.assertTrue(pb.listed(row))
        self.assertTrue(pb.listed({**row, "instrumentState": "INSTRUMENT_STATE_PREOPEN"}))        # upcoming
        for other in ({"category": "SPR"}, {"category": ""}, {"category": None}, {"instrumentState": "INSTRUMENT_STATE_CLOSED"}, {"marketSlug": ""}):
            self.assertFalse(pb.listed({**row, **other}), other)

    def test_every_market_has_a_kind(self):
        self.assertEqual([pb.kind(KPI, "FIN"), pb.kind("cpceth-eth-1", "CRY"), pb.kind("new-thing", "CUL"), pb.kind("new-thing", "XXX")],
                         ["Company numbers", "Ether", "Culture, other", "Other"])

    def test_weather_that_is_not_the_same_bet_on_both(self):
        why = pb.reasons(tempfile.gettempdir(), {})
        for slug, word in (("tc-temp-denhigh-2099-01-01-gte40f", "for that city"), ("windcli-wind-daily-kjfk-2099-01-01-gte30", "for that airport"),
                           (RAIN, "not a day"), ("snowcli-snow-newyearseve-knyc", "not a day's snow")):
            self.assertIn(word, why(slug, "q"), slug)
        for slug in ("raincli-rain-daily-2099-01-01-ksea", "tc-temp-dsmhigh-2099-01-01-gte40f", "windcli-wind-daily-klga-2099-01-01-gte30",
                     "snowcli-snow-daily-2099-01-01-knyc"):
            self.assertEqual(why(slug, "q"), "", slug)                             # the bot's: it says why

    def test_the_reason_nothing_is_quoted(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        pf.write_json(os.path.join(root, "pairs.json"), {"looked": ["snapc-w", "tac-x-2099-01-31", "ccrc-y", "fin-z"], "rows": [
            {"question": "A", "date": "2099-01-31", "why": "Kalshi has it for another date"}, {"question": "Y", "date": "", "why": ""},
            {"question": "Z", "date": None, "why": "category Companies"}]})
        why = pb.reasons(root, {DEM: "Kalshi: wide book"})
        self.assertEqual([why(s, q) for s, q in ((DEM, ""), ("ewc-usp-party-2028-11-07-rep", ""), (KPI, ""), ("tac-x-2099-01-31", "A"), ("ccrc-y", "Y"),
                                                 ("fin-z", "Z"), ("snapc-w", "W"), ("new-one", "New"))],
                         ["Kalshi: wide book", "", KPI_OUT, "Kalshi has it for another date", "Kalshi does not list this one",
                          "Kalshi files it under Companies: not quoted", "no match on Kalshi", "not looked at yet"])

    def test_a_kind_is_quoted_by_its_rule_or_has_the_rule_that_keeps_it_out(self):
        self.assertEqual([p for p in pb.OUT if pf.po.family(p + "-x-2099-01-31")], [])
        why = pb.reasons(tempfile.gettempdir(), {SHIP: "one-sided or wide book"})
        self.assertEqual(why(SHIP, "Ships"), "one-sided or wide book")                    # the bot's own word
        for slug, word in (("apdc-x", "knows first"), ("aimc-x", "knows first"), ("cpc-btc", "by the second"), ("pic-x", "impeachment")):
            self.assertIn(word, why(slug, "q"))
        kinds = ("rotc-a-2099-01-31-gte75", "cranc-uspres-a-2099-01-31", "kpic-nvda-q4rev-2099-01-31-above-1b")
        why = pb.reasons(tempfile.gettempdir(), dict.fromkeys(kinds, "quoted from midnight to 7am ET, as on Kalshi"))
        self.assertEqual([why(s, "q") for s in kinds], ["quoted from midnight to 7am ET, as on Kalshi"] * 3)


class Pass(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(pf.use_pairs, {}, {})
        self.x, self.now = Exchange(), datetime.now(timezone.utc)
        self.rows = [program(KPI, "FIN"), program(KPI2, "FIN"), program(SHIP, "GEO", end=self.now + timedelta(days=1)), program(DEM, "POL")]

    def run_pass(self, quoted=(DEM,), why=None):
        pf.write_json(os.path.join(self.root, "board_in.json"), {"rows": self.rows, "sports": 7, "quoted": list(quoted), "why": why or {}}, small=True)
        said = pb.child(self.root, self.x)
        return said, pf.read_json(os.path.join(self.root, "board.json"))

    def recorded(self):
        out = []
        for name in sorted(os.listdir(self.root)):
            if name.startswith("board_2"):
                with open(os.path.join(self.root, name), encoding="utf-8") as f:
                    out += [json.loads(line) for line in f]
        return out

    def test_what_a_market_would_pay_and_why_it_is_not_quoted(self):
        said, b = self.run_pass()
        m = b["markets"]
        self.assertEqual((set(m), b["sports"], b["upcoming"]), ({KPI, KPI2, SHIP, DEM}, 7, {}), said)
        self.assertEqual((m[KPI]["pool"], m[SHIP]["pool"]), (50.0, 100.0))               # one question, one pool
        # 50 a side beside 200 at the touch: 20% of each half of a pool of 50
        self.assertAlmostEqual(m[KPI]["est"], 10.0, places=2)
        self.assertAlmostEqual(m[KPI]["usd"], 50 * 0.58, places=2)
        self.assertEqual((m[KPI]["why"], m[KPI]["cat"], m[KPI]["ends"]), (KPI_OUT, "FIN", None))
        self.assertEqual(m[SHIP]["ends"], int((self.now + timedelta(days=1)).timestamp()))
        self.assertNotIn("est", m[DEM])                                                  # quoted: the bot knows
        self.assertNotIn(DEM, self.x.read)

    def test_books_that_cannot_pay_are_not_read(self):
        self.x.quotes[KPI2], self.x.quotes[SHIP] = (0.30, 0.45), (None, 0.42)
        self.rows.append(program(COIN, "CRY"))
        self.x.quotes[COIN] = (0.97, 0.98)
        _, b = self.run_pass()
        self.assertEqual(self.x.read, [KPI])
        self.assertEqual([b["markets"][s]["est"] for s in (KPI2, SHIP, COIN)], [0.0, 0.0, 0.0])

    def test_company_numbers_first_then_the_longest_unread(self):
        self.rows.append(program(COIN, "CRY"))
        with mock.patch.object(pb, "BOOKS", 3):
            _, b = self.run_pass()
            self.assertEqual(self.x.read, [KPI, KPI2, COIN])
            self.assertNotIn("est", b["markets"][SHIP])
            time.sleep(0.01)
            self.x.read = []
            _, b2 = self.run_pass()
        self.assertEqual(self.x.read, [KPI, KPI2, SHIP])
        self.assertEqual(b2["markets"][COIN]["est"], b["markets"][COIN]["est"])          # its last answer stays
        self.assertGreater(b2["markets"][SHIP]["est"], 0)

    def test_the_books_worth_studying_are_kept(self):
        self.x.quotes[KPI2] = (0.40, 0.49)
        self.rows.append(program(COIN, "CRY", pool=0.2))                                 # pays 4c a day
        self.run_pass()
        rows = {r["slug"]: r for r in self.recorded()}
        self.assertEqual(set(rows), {KPI, KPI2, SHIP})
        self.assertEqual((rows[KPI]["bids"], rows[KPI]["asks"], rows[KPI]["traded"], rows[KPI]["last"]), ([[0.4, 200.0]], [[0.42, 200.0]], 70.0, 0.41))
        self.assertEqual(rows[KPI]["ours"], [["bid", 0.4, 50.0], ["ask", 0.42, 50.0]])

    def test_since_when(self):
        listed = self.now - timedelta(days=3)
        self.x.since = {KPI: listed}
        _, b = self.run_pass()
        self.assertEqual(b["markets"][KPI]["since"], int(listed.timestamp()))            # the first pass: as Polymarket says
        self.rows.append(program(COIN, "CRY"))
        _, b = self.run_pass()
        self.assertEqual(b["markets"][KPI]["since"], int(listed.timestamp()))
        self.assertAlmostEqual(b["markets"][COIN]["since"], time.time(), delta=30)       # later: when its rewards were first seen
        seen = os.path.join(self.root, "board_seen.json")
        was = pf.read_json(seen)
        old = time.time() - (pb.SEEN_DAYS + 1) * 86400
        pf.write_json(seen, {**was, "gone-long-ago": [old, old], "gone-lately": [old, time.time() - 86400]})
        self.run_pass()
        self.assertEqual(set(pf.read_json(seen)) - set(was), {"gone-lately"})

    def test_what_is_coming(self):
        soon, later = self.now + timedelta(days=2), self.now + timedelta(days=3)
        self.x.pending = [program(COIN, "CRY", start=later, status="pending"), program("game-1", "SPR", status="pending")]
        self.rows[1]["timePeriods"].append({**self.rows[1]["timePeriods"][0], "start": iso(soon), "rewardPool": 60.0, "programId": "next"})
        self.rows.append(program(RAIN, "CLI", pool=200.0, period="day_of", start=self.now - timedelta(days=1), event=later))
        _, b = self.run_pass()
        up = b["upcoming"]
        self.assertEqual({s: (u["starts"], u["pool"]) for s, u in up.items()},
                         {COIN: (int(later.timestamp()), 100.0), KPI2: (int(soon.timestamp()), 60.0),
                          RAIN: (int((later.replace(microsecond=0) - timedelta(hours=6)).timestamp()), 200.0)})      # it pays in the 6 hours before
        self.assertNotIn(COIN, b["markets"])
        self.assertIn(KPI2, b["markets"])

    def test_a_pass_that_cannot_read_leaves_the_last_file(self):
        self.run_pass()
        path = os.path.join(self.root, "board.json")
        with open(path, encoding="utf-8") as f:
            was = f.read()
        self.x.fail = {SHIP: 503}
        self.assertRaises(PolymarketUSError, self.run_pass)
        self.x.fail, rows, self.rows = {}, self.rows, []
        self.assertRaises(RuntimeError, self.run_pass)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), was)
        self.rows, self.x.fail = rows, {SHIP: 404}                                       # one market gone: the rest go on
        _, b = self.run_pass()
        self.assertGreater(b["markets"][SHIP]["est"], 0)                                 # its last answer

    def test_the_command(self):
        with mock.patch.object(pb, "child", return_value="done") as child:
            self.assertEqual(pf.main(["board", "--dir", self.root]), 0)
        child.assert_called_once_with(self.root)


class Page(unittest.TestCase):
    NOW = 4_000_000_000.0

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(pf.use_pairs, {}, {})

    def page(self, markets, upcoming=None, st=None, skipped=()):
        base = {"cat": "FIN", "since": 0, "pool": 50.0, "ends": None, "why": "why"}
        pf.write_json(os.path.join(self.root, "board.json"), {
            "generated_at": iso(datetime.fromtimestamp(self.NOW - 60, timezone.utc)), "sports": 9,
            "markets": {s: {**base, "q": Q.get(s, s), **m} for s, m in markets.items()}, "upcoming": upcoming or {}})
        return pb.page(self.root, st or {}, {"skipped": list(skipped)}, self.NOW)

    def test_nothing_read_yet(self):
        self.assertEqual(pb.page(self.root, {}, {}, self.NOW), {})

    def test_unquoted_by_event_and_by_kind(self):
        p = self.page({KPI: {"est": 4.0, "usd": 20.0}, KPI2: {"est": 0.05, "usd": 30.0}, SHIP: {"cat": "GEO"}, DEM: {"cat": "POL", "why": ""}},
                      st={"markets": [{"slug": DEM, "est_day": 3.0}]})
        kpi, ship = p["unquoted"]["rows"]
        self.assertEqual((kpi["q"], kpi["n"], kpi["on"], kpi["pool"], kpi["est"], kpi["usd"], kpi["unread"]), ("Alphabet capex guidance", 2, 0, 100.0, 4.0, 20.0, 0))   # 5c a day is not worth an order
        self.assertEqual((ship["kind"], ship["unread"]), ("Ship traffic", 1))
        self.assertEqual({k: p["unquoted"][k] for k in ("events", "n", "est", "unread")}, {"events": 2, "n": 3, "est": 4.0, "unread": 1})
        self.assertEqual([(g["kind"], g["events"], g["n"], g["est"]) for g in p["kinds"]], [("Company numbers", 1, 2, 4.0), ("Ship traffic", 1, 1, 0.0)])
        self.assertEqual((p["markets"], p["events"], p["quoted"], p["sports"], p["at"]), (4, 3, 1, 9, self.NOW - 60))

    def test_the_reason_shown_is_the_one_that_costs(self):
        rep = "ewc-usp-party-2028-11-07-rep"
        p = self.page({DEM: {"why": "Kalshi: wide book", "est": 0.0}, rep: {"why": "", "est": 2.0}})
        self.assertEqual(p["unquoted"]["rows"][0]["why"], "we have a price, but no quote worth 10c a day fits it")
        p = self.page({DEM: {"why": "Kalshi: wide book", "est": 0.0}, rep: {"why": "", "est": 2.0}}, skipped=[{"slug": rep, "why": "budget"}])
        self.assertEqual(p["unquoted"]["rows"][0]["why"], "limit:budget")
        ski = "skistc-alta-2099-01-31-130in"
        self.assertEqual(self.page({ski: {"why": "no anchor yet"}})["unquoted"]["rows"][0]["why"], "snowfall model: no anchor yet")
        low = "tenyc-10yr-lw-mth-01-2099-lte4pt70"
        self.assertEqual(self.page({low: {"why": "data comes out now"}})["unquoted"]["rows"][0]["why"], "yield model: data comes out now")

    def test_new_and_ending(self):
        day = 86400
        p = self.page({KPI: {"since": self.NOW - 2 * day}, KPI2: {"since": self.NOW - 30 * day, "ends": self.NOW + day},
                       SHIP: {"since": self.NOW - 8 * day, "ends": self.NOW + day, "cat": "GEO"}, DEM: {"ends": self.NOW + 5 * day}},
                      st={"markets": [{"slug": SHIP, "est_day": 1.5}]})
        self.assertEqual([(e["q"], e["new"], e["n"], e["since"]) for e in p["new"]], [("Alphabet capex guidance", 1, 2, self.NOW - 2 * day)])
        self.assertEqual([(e["kind"], e["n"], e["on"], e["live"]) for e in p["ends"]], [("Ship traffic", 1, 1, 1.5)])      # NVIDIA goes on in one of its two

    def test_upcoming_by_start_and_kind(self):
        t = self.NOW + 3600
        up = {f"tc-{c}-2099-01-01-a": {"q": f"High in {c}", "cat": "CLI", "starts": t, "period": "day_of", "pool": 75.0, "why": "w"} for c in ("la", "nyc")}
        up[KPI] = {"q": Q[KPI], "cat": "FIN", "starts": None, "period": "daily", "pool": 10.0, "why": "x"}
        p = self.page({KPI: {}}, up)
        self.assertEqual([(u["kind"], u["events"], u["n"], u["pool"], u["q"], u["now"], u["starts"]) for u in p["upcoming"]],
                         [("Daily temperature", 2, 2, 150.0, "High in la", 0, t), ("Company numbers", 1, 1, 10.0, "Alphabet capex guidance", 1, None)])


if __name__ == "__main__":
    unittest.main()
