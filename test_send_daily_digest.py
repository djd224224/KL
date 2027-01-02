"""Tests for send_daily_digest's marks (the crypto fleet digest, 2026-10-01).

Kalshi reads an empty YES ask as $1.00 and an empty bid as $0, and
market_mids took (bid + ask) / 2 whenever both read above 0, so a stray bid
under no offer marked half way to $1. It now marks the way the IMM's
incentive_mm.bulk_mark_cents does, through a local yes_mark.

And the all-time cumulative (2026-10-08): Kalshi's settlements API keeps
only ~66 days, so the July monthly's 67 tickers (+$566.27) silently left the
headline. Crypto tickers the API no longer returns now come from
Kalshi-Settlements-archive.csv.

send_daily_digest is imported inside setUp: importing it copies the alert
credentials into os.environ and imports crypto_touch_mm, and a module-level
import would do that during discovery, ahead of other test modules."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import csv
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest import mock

from merge_kalshi_archive import CSV_COLUMNS

EV = "KXBTCD-26OCT0217"


def _m(strike, bid, ask, last):
    return {"ticker": f"{EV}-{strike}", "yes_bid_dollars": bid,
            "yes_ask_dollars": ask, "last_price_dollars": last}


class _Client:
    """get_markets / get_positions for one event over fixed records."""

    def __init__(self, markets, positions=()):
        self.markets, self.positions = list(markets), list(positions)

    def get_markets(self, event_ticker="", limit=None):
        return {"markets": [m for m in self.markets
                            if m["ticker"].startswith(event_ticker + "-")]}

    def get_positions(self, event_ticker="", limit=None):
        return {"event_positions": [{"event_ticker": event_ticker,
                                     "realized_pnl_dollars": "1.50",
                                     "fees_paid_dollars": "0.10",
                                     "event_exposure_dollars": "6.00"}],
                "market_positions": self.positions}


class _DigestTest(unittest.TestCase):
    def setUp(self):
        import send_daily_digest as dd
        self.dd = dd


class YesMarkTests(_DigestTest):
    def test_a_missing_side_is_never_a_price(self):
        ym = self.dd.yes_mark
        self.assertAlmostEqual(ym(0.30, 0.34, 0.20), 0.32)           # two-sided: the mid
        self.assertAlmostEqual(ym(0.05, 1.00, 0.97), 0.97)           # no offer: was 0.525
        self.assertAlmostEqual(ym(0.32, 1.00, 0.20), 0.32)           # ... floored at the bid
        self.assertAlmostEqual(ym(0.0, 0.40, 0.55), 0.40)            # no bid: capped at the ask
        self.assertAlmostEqual(ym(0.0, 0.40, 0.30), 0.30)
        self.assertAlmostEqual(ym(0.0, 1.00, 0.82), 0.82)            # empty book: the last trade
        self.assertAlmostEqual(ym(0.98, 0.9999, 0.50), 0.98995)      # a real sub-penny offer
        for bid, ask in ((0.05, 1.00), (0.0, 0.40), (0.0, 1.00)):
            self.assertIsNone(ym(bid, ask, 0.0), (bid, ask))         # nothing to go on

    def test_a_50c_wide_book_marks_the_last_trade_inside_the_touch(self):
        # Jack 2026-10-01, "Yes, at 50c+" (incentive_mm.MARK_WIDE_SPREAD_CENTS)
        ym = self.dd.yes_mark
        self.assertAlmostEqual(ym(0.01, 0.70, 0.01), 0.01)           # not the 35.5c mid
        self.assertAlmostEqual(ym(0.20, 0.70, 0.90), 0.70)
        self.assertAlmostEqual(ym(0.20, 0.69, 0.90), 0.445)          # 49c wide: the mid
        self.assertAlmostEqual(ym(0.01, 0.99, 0.0), 0.50)            # never traded: the mid
        self.assertAlmostEqual(ym(0.01, 0.99, 0.20), ym(0.01, 1.00, 0.20))   # a 99c flicker
        self.addCleanup(setattr, self.dd, "MARK_WIDE_SPREAD_CENTS", self.dd.MARK_WIDE_SPREAD_CENTS)
        self.dd.MARK_WIDE_SPREAD_CENTS = 0                           # the bot's kill switch
        self.assertAlmostEqual(ym(0.01, 0.70, 0.01), 0.355)


class MarketMidsTests(_DigestTest):
    def test_one_sided_books_mark_off_the_last_trade(self):
        client = _Client([_m("T118000", "0.3000", "0.3400", "0.2000"),
                          _m("T112000", "0.0500", "1.0000", "0.9700"),
                          _m("T124000", "0.0000", "0.0400", "0.3000"),
                          _m("T130000", "0.0100", "1.0000", "0.0000")])
        mids = self.dd.market_mids(client, EV)
        self.assertEqual({t[len(EV) + 1:]: round(v, 4) for t, v in mids.items()},
                         {"T118000": 0.32, "T112000": 0.97, "T124000": 0.04})

    def test_event_pnl_values_a_no_offer_long_at_the_last_trade(self):
        # 10 YES held at a $6.00 cost under a stray 5c bid with no offer and a
        # 97c last trade: +3.70, where the 52.5c mid said -0.75
        client = _Client([_m("T112000", "0.0500", "1.0000", "0.9700")],
                         [{"ticker": f"{EV}-T112000", "position": "10",
                           "market_exposure_dollars": "6.00"}])
        out = self.dd.event_pnl(client, EV)
        self.assertAlmostEqual(out["unrealized"], 3.70)
        self.assertEqual((out["net_pos"], out["realized"], out["ok"]), (10.0, 1.5, True))


JUL_MAX = "KXBTCMAXMON-BTC-26JUL31-6500000"     # aged out of the API on 10/08
AUG_MAX = "KXBTCMAXMON-BTC-26AUG31-8000000"     # still in it
WEEKLY = "KXBTCD-26OCT0217-T118000"              # a Friday 5pm close


def _arow(ticker, settled, result, yes_n, yes_avg, no_n, no_avg, profit):
    """One Kalshi-Settlements-archive.csv row in merge_kalshi_archive's
    format: floored counts, the *_In_Cents averages in dollars, and
    Profit_In_Dollars = fetch_settlements_csv's gross `revenue`."""
    row = dict.fromkeys(CSV_COLUMNS, "")
    row.update({"type": "Settlement", "Original_Date": settled, "Market_Ticker": ticker,
                "Yes_Contracts_Owned": str(yes_n), "Yes_Contracts_Average_Price_In_Cents": yes_avg,
                "No_Contracts_Owned": str(no_n), "No_Contracts_Average_Price_In_Cents": no_avg,
                "Result": result, "Profit_In_Dollars": profit})
    return row


def _api(ticker, settled, result, yes_n, yes_cost, no_n="0", no_cost="0"):
    """One GET /portfolio/settlements record."""
    return {"ticker": ticker, "settled_time": settled, "market_result": result,
            "yes_count_fp": yes_n, "yes_total_cost_dollars": yes_cost,
            "no_count_fp": no_n, "no_total_cost_dollars": no_cost}


class _SweepClient:
    """One page each of the two sweeps cumulative_family_realized makes."""

    def __init__(self, settlements, unsettled=()):
        self.settlements, self.unsettled = list(settlements), list(unsettled)

    def get_portfolio_settlements(self, limit=None, cursor=None):
        return {"settlements": self.settlements}

    def get_positions(self, limit=None, settlement_status=None, cursor=None):
        return {"market_positions": self.unsettled}

    def get_event(self, event_ticker):
        return {"markets": [{"result": "yes"}, {"result": "no"}]}


class ArchiveTests(_DigestTest):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "Kalshi-Settlements-archive.csv")

    def _write(self, rows):
        with open(self.path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, quoting=csv.QUOTE_ALL,
                               lineterminator="\n")
            w.writeheader()
            w.writerows(rows)

    def test_archive_pnl_is_payout_minus_cost_not_the_profit_column(self):
        self._write([
            # the real row: 127 YES @ $0.78 + 24 NO @ $0.31, touched: +20.50
            # (Profit_In_Dollars is the 127.00 gross payout)
            _arow(JUL_MAX, "2026-07-15T07:10:40.838Z", "yes", 127, "0.78", 24, "0.31", "127.00"),
            _arow("KXETHMAXMON-ETH-26JUL31-400000", "2026-08-01T15:10:10.943Z", "no",
                  10, "0.20", 30, "0.70", "30.00"),                  # 30 - 2.00 - 21.00
            _arow("KXHIGHNY-26JUL20-B85.5", "2026-07-21T04:00:00Z", "yes",
                  50, "0.40", 0, "0.00", "50.00"),                   # not a fleet market
            _arow("KXBTCMINMON-BTC-26JUL31-5000000", "2026-08-01T15:10:20Z", "void",
                  5, "0.50", 0, "0.00", "2.50"),                     # no yes/no payout
        ])
        got = self.dd.archive_settlements(self.path)
        self.assertEqual(sorted(got), ["KXBTCMAXMON-BTC-26JUL31-6500000",
                                       "KXETHMAXMON-ETH-26JUL31-400000"])
        self.assertEqual(got[JUL_MAX][0],
                         datetime(2026, 7, 15, 7, 10, 40, 838000, tzinfo=timezone.utc))
        self.assertAlmostEqual(got[JUL_MAX][1], 20.50)
        self.assertAlmostEqual(got["KXETHMAXMON-ETH-26JUL31-400000"][1], 7.00)

    def test_aged_out_crypto_tickers_are_filled_in_from_the_archive(self):
        self._write([
            _arow(JUL_MAX, "2026-07-15T07:10:40.838Z", "yes", 127, "0.78", 24, "0.31", "127.00"),
            _arow(AUG_MAX, "2026-09-01T04:00:10Z", "no", 100, "0.40", 0, "0.00", "0.00"),
            _arow("KXHIGHNY-26JUL20-B85.5", "2026-07-21T04:00:00Z", "yes",
                  50, "0.40", 0, "0.00", "50.00"),
        ])
        client = _SweepClient(
            # AUG_MAX is in both: the API's -40.20 (100.5 YES) beats the archive's
            # floored -40.00
            [_api(AUG_MAX, "2026-09-01T04:00:10Z", "no", "100.50", "40.20"),
             _api(WEEKLY, "2026-10-02T21:00:05Z", "yes", "10", "6.00")],
            [{"ticker": "KXBTCMAXMON-BTC-26OCT31-9000000", "realized_pnl_dollars": "1.25"}])
        fams, recs, toks, arch = self.dd.cumulative_family_realized(client, self.path)
        self.assertAlmostEqual(fams["monthly"], 20.50 - 40.20 + 1.25)
        self.assertAlmostEqual(fams["weekly"], 4.00)
        self.assertAlmostEqual(toks[("BTC", "high")], 20.50 - 40.20 + 1.25)
        self.assertEqual((arch["n"], round(arch["pnl"], 2), arch["error"]), (1, 20.50, None))
        self.assertEqual(sorted((d.date(), f, label, ev, round(p, 2)) for d, f, label, ev, p in recs),
                         [(date(2026, 7, 15), "monthly", "BTC-MAX", "KXBTCMAXMON-BTC-26JUL31", 20.50),
                          (date(2026, 9, 1), "monthly", "BTC-MAX", "KXBTCMAXMON-BTC-26AUG31", -40.20),
                          (date(2026, 10, 2), "weekly", "BTC", "KXBTCD-26OCT0217", 4.00)])

    def test_a_weeks_settles_sum_an_event_across_the_api_and_the_archive(self):
        # HYPE-MIN July: its 7/31 early touch has aged out, the 8/1 settle hasn't
        self._write([_arow("KXHYPEMINMON-HYPE-26JUL31-5250", "2026-07-31T20:20:51.035Z", "yes",
                           114, "0.39", 0, "0.00", "114.00")])           # +69.54
        client = _SweepClient([_api("KXHYPEMINMON-HYPE-26JUL31-5000",
                                    "2026-08-01T15:10:20.951Z", "no", "20", "4.00"),
                               _api(WEEKLY, "2026-10-02T21:00:05Z", "yes", "10", "6.00")])
        _fams, recs, _toks, _arch = self.dd.cumulative_family_realized(client, self.path)
        got = self.dd.settled_in(recs, datetime(2026, 7, 25, tzinfo=timezone.utc))
        self.assertEqual({k: [(ev, n, round(p, 2)) for ev, _dt, p, n in v] for k, v in got.items()},
                         {"HYPE|low": [("KXHYPEMINMON-HYPE-26JUL31", 2, 65.54)],
                          "BTC|weekly": [("KXBTCD-26OCT0217", 1, 4.00)]})
        self.assertEqual(self.dd._settle_note("HYPE|low", got["HYPE|low"]), "2 strikes settled +65.54")
        self.assertEqual(self.dd._settle_note("BTC|weekly", got["BTC|weekly"]),
                         "Fri Oct 2 close settled +4.00")
        # only what settled at or after the window's start
        self.assertEqual(list(self.dd.settled_in(recs, datetime(2026, 9, 1, tzinfo=timezone.utc))),
                         ["BTC|weekly"])

    def test_a_missing_or_unreadable_archive_leaves_the_api_window_and_says_so(self):
        client = _SweepClient([_api(AUG_MAX, "2026-09-01T04:00:10Z", "no", "100.50", "40.20"),
                               _api(WEEKLY, "2026-10-02T21:00:05Z", "yes", "10", "6.00")])
        fams, _recs, _toks, arch = self.dd.cumulative_family_realized(
            client, os.path.join(os.path.dirname(self.path), "missing.csv"))
        self.assertEqual({k: round(v, 2) for k, v in fams.items()},
                         {"monthly": -40.20, "weekly": 4.00})
        self.assertEqual(arch["n"], 0)
        self.assertIn("FileNotFoundError", arch["error"])
        for content in ("",                                               # empty
                        '"type","Market_Id"\n"Settlement","x"\n'):        # not the archive's columns
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(content)
            got, _recs, _toks, arch = self.dd.cumulative_family_realized(client, self.path)
            self.assertEqual(got, fams, content)
            self.assertTrue(arch["error"], content)

    def test_an_api_only_total_gets_a_note_and_stays_out_of_the_history(self):
        ok = {"n": 67, "pnl": 566.27, "error": None}
        bad = {"n": 0, "pnl": 0.0, "error": "FileNotFoundError: no such file"}
        self.assertEqual(self.dd.cumulative_snap(-1202.17, ok),
                         {"cumulative": -1202.17, "cum_archive": 566.27})
        self.assertEqual(self.dd.cumulative_snap(-1768.44, bad), {})     # no d/d, not recorded
        self.assertEqual(self.dd.cumulative_snap(None, None), {})        # the sweep failed
        self.assertEqual(self.dd.archive_clause(ok),
                         "; the archive filled in 67 aged-out markets, +566.27")
        self.assertIn("UNREADABLE", self.dd.archive_clause(bad))
        self.assertEqual(self.dd.archive_clause(None), "")


def _cap_item(kind="risk_long", now=True, count=12, peak=463.0, limit=450.0, last=463.0,
              fleet="monthly", bot="BTC-MIN", where="KXBTCMINMON-BTC-26NOV30"):
    return {"fleet": fleet, "bot": bot, "kind": kind, "where": where, "limit": limit,
            "peak": peak, "peak_ts": "2026-11-02 08:00:00Z", "last": last,
            "ratio": peak / limit, "now": now, "first_at": "2026-11-02 08:00:00Z",
            "last_at": "2026-11-02 11:50:00Z", "secs_at": count * 30.0, "count": count}


def _cap_rep(hits=(), near=(), blind=()):
    return {"hits": list(hits), "near": list(near), "blind": list(blind),
            "top": (list(near) or [None])[0], "bots": 31, "window_hours": 24}


class CapAlertTests(_DigestTest):
    """Jack 2026-11-01: "make sure daily crypto email clearly alerts if any caps
    are hit": a red line per hit up top, an always-on caps line, a section."""

    def test_each_hit_is_a_top_warning(self):
        w = self.dd.cap_warnings(_cap_rep(hits=[_cap_item()]))
        self.assertEqual(len(w), 1)
        self.assertTrue(w[0].startswith("CAP HIT: BTC-MIN monthly -- $-at-risk cap, long side"))
        self.assertIn("$463 of $450; AT THE CAP NOW", w[0])

    def test_many_hits_are_capped_with_a_pointer(self):
        hits = [_cap_item(bot=f"B{i}") for i in range(self.dd.MAX_CAP_WARNINGS + 3)]
        w = self.dd.cap_warnings(_cap_rep(hits=hits))
        self.assertEqual(len(w), self.dd.MAX_CAP_WARNINGS + 1)
        self.assertIn("3 more cap hits", w[-1])

    def test_nothing_hit_means_no_warning_but_a_clean_caps_line(self):
        rep = _cap_rep(near=[_cap_item(count=0, now=False, peak=400.0, last=400.0)])
        self.assertEqual(self.dd.cap_warnings(rep), [])
        self.assertTrue(self.dd.crypto_caps.summary_text(rep).startswith("Caps: none hit"))

    def test_a_failed_or_blind_check_is_loud(self):
        self.assertIn("NOT checked", self.dd.cap_warnings(None)[0])
        w = self.dd.cap_warnings(_cap_rep(blind=["SOL-MIN monthly"]))
        self.assertIn("BLIND for SOL-MIN monthly", w[0])

    def test_section_lists_hits_near_and_limits(self):
        rep = _cap_rep(hits=[_cap_item()],
                       near=[_cap_item(kind="position", count=0, now=False, peak=250.0,
                                       limit=300.0, last=-250.0,
                                       where="KXSOLMINMON-SOL-26NOV30-8000|80")])
        text = "\n".join(self.dd.caps_text(rep))
        self.assertIn("== CAPS (last 24h) ==", text)
        self.assertIn("HIT   BTC-MIN monthly: $-at-risk cap, long side: $463 of $450", text)
        self.assertIn("near  BTC-MIN monthly: position cap on the 80 strike: 250 short of 300", text)
        self.assertIn("Limits: monthly 300/market", text)
        html = "".join(self.dd.caps_html(rep))
        self.assertIn(">HIT<", html)
        self.assertIn("$-at-risk cap, long side", html)
        self.assertEqual(self.dd.caps_text(_cap_rep()), [])
        self.assertEqual(self.dd.caps_html(None), [])


def _cells(**kw):
    """{'BTC|low': v} from BTC_low=v."""
    return {k.replace("_", "|"): v for k, v in kw.items()}


_LOG_BODY = """{ts}Z digest body:
Kalshi crypto MM - {day}

CUMULATIVE P&L (all-time): {cum:+,.2f} (d/d +1.00)
Open fleet P&L: +1.00

== CUMULATIVE P&L by token (all-time) ==
TOKEN       P&L$    DAILY   WEEKLY  MONTHLY   ANNUAL     HIGH      LOW
BTC      {btc:+.2f}    +0.00   -10.00  +{bm:.2f}    +5.00  +{bh:.2f}  +{bl:.2f}
TOTAL    {cum:+.2f}    +0.00   -10.00  +{bm:.2f}    +5.00  +{bh:.2f}  +{bl:.2f}
(cells = ...)
{ts}Z digest send: ok
"""


class DriversTests(_DigestTest):
    """Jack 2026-11-30: "in crypto email, add time-series PnL chart. remove
    'Recent settlements (last 20 events)'. at top add daily summary of what
    drove PnL in the past day and past week"."""

    def test_cells_are_the_by_token_tables_and_sum_to_its_total(self):
        cum_tok = {("BTC", "high"): 100.0, ("BTC", "low"): -20.0, ("BTC", "hourly"): 0.001,
                   ("ETH", "weekly"): 5.0, ("ETH", "hourly"): -3.0}
        unreal_tok = {("BTC", "high"): 10.0, ("ETH", "annual"): 2.0}
        cells = self.dd.token_cells(cum_tok, unreal_tok)
        self.assertEqual(cells["BTC|high"], 110.0)
        self.assertNotIn("BTC|hourly", cells)                 # ~0 scraps stay out
        self.assertEqual(cells["ETH|hourly"], -3.0)
        grand = sum(t for _a, t, _c in self.dd._token_matrix(cum_tok, unreal_tok))
        self.assertAlmostEqual(sum(cells.values()), grand, places=2)
        self.assertEqual(self.dd.cell_label("BTC|low"), "BTC-MIN monthly")
        self.assertEqual(self.dd.cell_label("BTC|high"), "BTC-MAX monthly")
        self.assertEqual(self.dd.cell_label("ETH|weekly"), "ETH weekly")

    def test_the_day_and_week_measure_from_the_right_digests(self):
        hist = {d: {"at": f"{d}T12:00:00+00:00", "cells": _cells(BTC_low=v)}
                for d, v in (("2026-11-20", 1.0), ("2026-11-23", 10.0), ("2026-11-24", 20.0),
                             ("2026-11-29", 50.0), ("2026-11-30", 99.0))}
        today = date(2026, 11, 30)
        self.assertEqual(self.dd.cells_base(hist, today, 1)[0], "2026-11-29")   # never today's own
        self.assertEqual(self.dd.cells_base(hist, today, 7)[0], "2026-11-23")   # on or before 11/23
        del hist["2026-11-23"]
        self.assertEqual(self.dd.cells_base(hist, today, 7)[0], "2026-11-20")   # a skipped morning
        self.assertEqual(self.dd.cells_base({}, today, 1), (None, None))

    def test_all_is_the_headlines_change_and_the_rest_takes_the_remainder(self):
        hist = {"2026-11-29": {"cells": _cells(BTC_low=100.0, XRP_low=50.0, ETH_annual=10.0,
                                                SOL_daily=0.0)},
                "2026-11-23": {"cells": _cells(BTC_low=60.0, XRP_low=40.0, ETH_annual=30.0)}}
        pnl = {"2026-11-29": {"cumulative": 160.05}, "2026-11-23": {"cumulative": 130.0}}
        now = _cells(BTC_low=130.0, XRP_low=45.0, ETH_annual=9.5, SOL_daily=0.4, DOGE_weekly=3.0)
        drv = self.dd.drivers(now, hist, date(2026, 11, 30), pnl, 187.9)
        self.assertAlmostEqual(drv["day"]["total"], 187.9 - 160.05)         # the headline's d/d
        self.assertAlmostEqual(drv["week"]["total"], 187.9 - 130.0)
        self.assertEqual(drv["day"]["moves"]["DOGE|weekly"], 3.0)          # a new cell: from $0
        rows = self.dd.driver_rows(drv)
        self.assertEqual(rows, ["BTC|low", "XRP|low", "DOGE|weekly", "ETH|annual"])  # SOL under $1
        self.assertAlmostEqual(self.dd.rest_total(drv["day"], rows),
                               drv["day"]["total"] - (30.0 - 5.0 + 3.0 - 0.5))
        self.assertEqual(self.dd.driver_sentence(drv["day"]),
                         "BTC-MIN monthly +$30.00 and DOGE weekly +$3.00 led; "
                         "XRP-MIN monthly -$5.00 the biggest drag.")
        flat = {"base": "2026-11-29", "total": 0.2, "moves": {"BTC|low": 0.2}}
        self.assertEqual(self.dd.driver_sentence(flat), "nothing moved more than $1.")
        # no digest a week back: the week column says so, nothing breaks
        drv = self.dd.drivers(now, {"2026-11-29": hist["2026-11-29"]}, date(2026, 11, 30))
        self.assertIsNone(drv["week"]["base"])
        html = "".join(self.dd.drivers_html(drv, date(2026, 11, 30), {}, {}, {}))
        self.assertIn("What drove P&amp;L", html)
        self.assertIn("<b>Past week:</b> no earlier digest kept", html)
        text = "\n".join(self.dd.drivers_text(drv, date(2026, 11, 30), {}, {}, {}))
        self.assertIn("Past week: no earlier digest kept", text)

    def test_the_backfill_takes_each_sent_mornings_logged_table(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log_path, path = os.path.join(tmp.name, "digest-task.log"), os.path.join(tmp.name, "cells.json")
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("2026-11-28 11:00:00Z exchange status: {}\n")
            for ts, day, cum, bh, bl in (
                    ("2026-11-28 12:00:10", "2026-11-28", 95.0, 60.0, 40.0),
                    ("2026-11-29 11:59:00", "2026-11-29", 111.0, 70.0, 46.0),    # a --test, unsent
                    ("2026-11-29 12:00:10", "2026-11-29", 115.0, 70.0, 50.0)):
                f.write(_LOG_BODY.format(ts=ts, day=day, cum=cum, btc=cum, bm=bh + bl, bh=bh, bl=bl))
        pnl = {"2026-11-28": {"cumulative": 95.0}, "2026-11-29": {"cumulative": 115.0},
               "2026-11-30": {"cumulative": 120.0}}                           # no body logged
        added = self.dd.backfill_cells_history(log_path, path, pnl)
        self.assertEqual(added, ["2026-11-28", "2026-11-29"])
        got = self.dd.load_cells_history(path)
        self.assertEqual(got["2026-11-29"]["cells"],
                         {"BTC|daily": 0.0, "BTC|weekly": -10.0, "BTC|annual": 5.0,
                          "BTC|high": 70.0, "BTC|low": 50.0})
        self.assertEqual(got["2026-11-29"]["at"], "2026-11-29T12:00:10+00:00")
        # a day already kept is never overwritten
        self.dd.record_cells_history(date(2026, 11, 29), {"BTC|low": 1.0},
                                     datetime(2026, 11, 29, 12, tzinfo=timezone.utc), path)
        self.assertEqual(self.dd.backfill_cells_history(log_path, path, pnl), [])
        self.assertEqual(self.dd.load_cells_history(path)["2026-11-29"]["cells"], {"BTC|low": 1.0})

    def test_the_chart_runs_from_the_archive_morning_with_todays_number(self):
        hist = {"2026-10-07": {"cumulative": -1229.33}, "2026-10-08": {"cumulative": -1202.17},
                "2026-10-09": {"cumulative": -1129.27}, "2026-10-10": {"fleet": 1.0},
                "2026-10-11": {"cumulative": 5.0}}
        s = self.dd.chart_series(hist, date(2026, 10, 11), 7.5)
        self.assertEqual([(p[0], p[1], p[3], p[4]) for p in s],
                         [(date(2026, 10, 8), -1202.17, "mid", None),
                          (date(2026, 10, 9), -1129.27, "mid", None),
                          (date(2026, 10, 11), 7.5, "mid", None)])
        self.assertEqual([None if p[2] is None else round(p[2], 2) for p in s],
                         [None, 72.9, 1136.77])            # each morning's change
        png = self.dd.pnl_chart_png(s)
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertIsNone(self.dd.pnl_chart_png(s[:1]))
        self.assertIn(f'src="cid:{self.dd.CHART_CID}"', "".join(self.dd.chart_html(s, png)))
        self.assertEqual(self.dd.chart_html(s, None), [])

    def test_spot_moves_read_the_fleets_hourly_cache(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        end = int(now.timestamp()) - 1800
        with open(os.path.join(tmp.name, "cache_ohlc60_XBTUSD.json"), "w") as f:
            import json
            json.dump([[end - 7 * 86400, 100.0, 0, 0], [end - 86400, 90.0, 0, 0],
                       [end, 99.0, 0, 0]], f)
        from unittest import mock
        with mock.patch.object(self.dd, "_cache_path",
                               lambda kind, pair: os.path.join(tmp.name, f"cache_{kind}_{pair}.json")):
            got = self.dd.spot_moves(now)
            stale = self.dd.spot_moves(datetime(2026, 12, 1, tzinfo=timezone.utc))
        price, day, week = got["BTC"]
        self.assertEqual(price, 99.0)
        self.assertAlmostEqual(day, 10.0)
        self.assertAlmostEqual(week, -1.0)
        self.assertEqual(set(got), {"BTC"})          # no cache: left out
        self.assertEqual(stale, {})                  # newest candle over 3h old

    def test_the_chart_goes_inline_by_content_id(self):
        from unittest import mock
        import crypto_touch_mm as ctm
        sent = []

        class _SMTP:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def login(self, *a):
                pass

            def sendmail(self, frm, to, raw):
                sent.append((to, raw))

        class _Alerter:
            calls = []

            @staticmethod
            def _is_sms_gateway(r):
                return r.endswith("@tmomail.net")

            def send_message(self, body, subject="", html=None):
                self.calls.append((body, subject, html))
                return True

        with mock.patch.object(ctm, "ALERT_RECIPIENTS", ["me@example.com", "555@tmomail.net"]), \
                mock.patch("smtplib.SMTP_SSL", _SMTP):
            ok = self.dd.send_digest(_Alerter(), "body", "subj", "<p>x</p>", b"\x89PNGfake")
        self.assertTrue(ok)
        email = next(raw for to, raw in sent if to == ["me@example.com"])
        self.assertIn("multipart/related", email)
        self.assertIn(f"Content-ID: <{self.dd.CHART_CID}>", email)
        self.assertIn("Subject: subj", email)
        sms = next(raw for to, raw in sent if to == ["555@tmomail.net"])
        self.assertNotIn("multipart", sms)               # a phone gets the text alone
        # no chart: send_message itself, as before
        a = _Alerter()
        self.assertTrue(self.dd.send_digest(a, "body", "subj", "<p>x</p>", None))
        self.assertEqual(a.calls[-1], ("body", "subj", "<p>x</p>"))


class DirectionTests(_DigestTest):
    """Jack 2026-11-30: "does the crypto email show which direction e.g. long
    or short on each coin and in total ? not just max/min since that doesnt
    tell you if im long or short"."""

    NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)

    def _in(self, **kw):
        a = {"spot": 60000.0, "spot_ts": 0.0, "sigma": {"monthly": 0.03, "weekly": 0.03, "annual": 0.03},
             "mtd": {"max": 61000.0, "min": 59000.0}, "session": (None, None), "daily": [],
             "pair": "XBTUSD"}
        a.update(kw)
        return {"BTC": a}

    @staticmethod
    def _m(ticker, **kw):
        m = {"ticker": ticker, "status": "active", "expected_expiration_time": "2026-12-31T04:59:59Z",
             "close_time": "2026-12-31T04:59:59Z", "open_time": "2026-11-30T05:00:00Z"}
        m.update(kw)
        return m

    def test_a_min_short_and_a_max_long_are_both_long_the_coin(self):
        mn = self._m("KXBTCMINMON-BTC-26DEC31-5000000", strike_type="less", cap_strike=50000)
        mx = self._m("KXBTCMAXMON-BTC-26DEC31-7000000", strike_type="greater", floor_strike=70000)
        d = self.dd.book_direction([(mn, -100.0), (mx, 100.0)], self._in(), self.NOW)["BTC"]
        self.assertGreater(d["cells"]["low"], 0)          # short "how low" = long BTC
        self.assertGreater(d["cells"]["high"], 0)         # long "how high" = long BTC
        self.assertAlmostEqual(d["tenor"]["monthly"], d["cells"]["low"] + d["cells"]["high"])
        self.assertEqual(self.dd.direction_word(d["total"]), "LONG")
        self.assertLess(d["scen"]["coin-10"], 0)          # a 10% drop costs the MIN short
        self.assertGreater(d["scen"]["coin+10"], 0)
        # the number is position x the model's price change, at spot +-1%
        t = (datetime(2026, 12, 31, 4, 59, 59, tzinfo=timezone.utc) - self.NOW).total_seconds() / 86400
        tp = self.dd._mm.touch_prob
        want = -100.0 * (tp(60600.0, 50000, 0.03, t, "min") - tp(59400.0, 50000, 0.03, t, "min")) / 2
        self.assertAlmostEqual(d["cells"]["low"], want, places=9)

    def test_an_above_strike_and_a_range_bucket_below_spot(self):
        wk = self._m("KXBTCD-26DEC0417-T62000", strike_type="greater", floor_strike=62000,
                     close_time="2026-12-04T22:00:00Z")
        bk = self._m("KXBTCY-27JAN0100-B52500", strike_type="between", floor_strike=50000,
                     cap_strike=55000, close_time="2027-01-01T05:00:00Z")
        d = self.dd.book_direction([(wk, 50.0), (bk, 50.0)], self._in(), self.NOW)["BTC"]
        self.assertGreater(d["tenor"]["weekly"], 0)       # long YES above 62k: long BTC
        self.assertLess(d["tenor"]["annual"], 0)          # long a bucket below spot: short BTC
        self.assertEqual(self.dd.leg_kind("KXBTCY-27JAN0100-B52500"), ("BTC", "annual", "terminal"))
        self.assertEqual(self.dd.leg_kind("KXBTCMINY-27JAN01-50000.00"), ("BTC", "annual", "touch_min"))
        self.assertIsNone(self.dd.leg_kind("KXHIGHNY-26DEC01-B40.5"))

    def test_settled_and_touched_legs_count_flat_and_unpriced_ones_are_named(self):
        legs = [(self._m("KXBTCMINMON-BTC-26DEC31-4000000", strike_type="less", cap_strike=40000,
                         status="finalized", result="yes"), -50.0),               # settled
                (self._m("KXBTCMINMON-BTC-26DEC31-5950000", strike_type="less", cap_strike=59500),
                 -50.0),                                                          # month low 59,000
                (self._m("KXBTCMAXMON-BTC-26DEC31-6500000", strike_type="between", floor_strike=65000),
                 10.0)]                                                           # not a touch shape
        d = self.dd.book_direction(legs, self._in(), self.NOW)["BTC"]
        self.assertEqual(d["total"], 0.0)
        self.assertEqual([(t, why) for t, why, _p in d["unpriced"]],
                         [("KXBTCMAXMON-BTC-26DEC31-6500000", "unpriced shape")])
        # an annual touch: the extreme since the market opened, from the daily candles
        mny = self._m("KXBTCMINY-27JAN01-58000.00", strike_type="less", cap_strike=58000,
                      open_time="2026-11-01T00:00:00Z")
        candles = [(int(datetime(2026, 11, 20, tzinfo=timezone.utc).timestamp()), 59000.0, 61000.0, 57900.0)]
        self.assertEqual(self.dd.book_direction([(mny, -10.0)], self._in(daily=candles), self.NOW)["BTC"]["total"],
                         0.0)
        self.assertNotEqual(self.dd.book_direction([(mny, -10.0)], self._in(), self.NOW)["BTC"]["total"], 0.0)
        # no spot for the coin: named, never guessed
        d = self.dd.book_direction(legs[1:2], self._in(spot=None), self.NOW)["BTC"]
        self.assertEqual(d["unpriced"][0][1], "no spot")

    def test_the_sections_show_the_direction_not_the_sum_of_the_nets(self):
        tot = {"realized": 1.0, "unrealized": 2.0, "fees": 0.0, "net_pos": 0.0, "exposure": 10.0}
        rows = [("BTC-MIN", dict(tot, pnl=3.0, net_pos=-300.0)), ("BTC-MAX", dict(tot, pnl=0.0, net_pos=300.0))]
        dirs = {"BTC-MIN": 4.0, "BTC-MAX": 2.5}
        text = "\n".join(self.dd.text_section("MONTHLY", rows, tot, 0, [], "ok", None, dirs.get, 6.5))
        self.assertIn("direction LONG +6.50 per 1%", text)
        self.assertNotIn("net +0", text)
        self.assertIn("LONG +4.00", text)
        html = "".join(self.dd.html_section("Monthly", rows, tot, 0, [], "ok", None, dirs.get, 6.5))
        self.assertIn("PER 1% UP", html)
        self.assertIn(">LONG</span> +$6.50", html)
        # without a direction (the repricing failed) the old NET line stays
        self.assertIn("net +0", "\n".join(self.dd.text_section("M", rows, tot, 0, [], "ok")))
        self.assertEqual(self.dd.direction_word(0.4), "flat")
        self.assertEqual(self.dd.direction_word(-0.6), "SHORT")
        self.assertIn("No open positions", "".join(self.dd.direction_html({})))
        scen = {k: 0.0 for k in self.dd._risk.SCENARIOS}
        scen.update({"coin-10": -612.0, "coin+10": 38.0, "all-10": -480.0, "all-20": -2100.0})
        one = {"BTC": {"tenor": {"annual": -3.0}, "cells": {"annual": -3.0}, "total": -3.0,
                       "scen": scen, "spot": 60000.0, "beta": 1.0, "unpriced": []}}
        text = "\n".join(self.dd.direction_text(one))
        self.assertIn("All coins together: SHORT -3.00 per 1%", text)
        self.assertIn("BTC    SHORT", text)
        # Jack 2026-11-30: "raise to $500 per coin, $1.2k for all coins" ($2,000 at 20%)
        self.assertEqual(self.dd.limit_breaches(one),
                         ["BTC loses $612 if BTC falls 10% (limit $500)",
                          "all coins lose $2,100 if BTC falls 20% and the rest move their beta (limit $2,000)"])
        self.assertIn("OVER: BTC loses $612", text)
        html = "".join(self.dd.direction_html(one))
        self.assertIn("over $500", html)
        self.assertIn("over $2,000", html)
        self.assertIn("40% of $1,200", html)                         # all coins -10%: 480 of 1,200
        # $1,000 a coin while its rewards are live (Jack 2027-01-02): $612 is under it
        one["BTC"]["coin_limit"] = 1000.0
        self.assertEqual(self.dd.limit_breaches(one),
                         ["all coins lose $2,100 if BTC falls 20% and the rest move their beta (limit $2,000)"])
        self.assertIn("$500 a coin, $1,000 on BTC while rewards are live", "\n".join(self.dd.direction_text(one)))
        html = "".join(self.dd.direction_html(one))
        self.assertIn("61% of $1,000", html)
        self.assertNotIn("over $500", html)


class LastTradeTests(_DigestTest):
    """Jack 2026-12-06, "for crypto -- yes switch to last trade": the
    portfolio email's Crypto line read +146.26 and this email's d/d -4.29,
    $149.38 of the gap the same open book priced at the last trade there and
    at the bots' mid here. Open positions are now valued at the last trade;
    every morning prices both, and a day never compares two kinds of price."""

    ME = date(2026, 12, 7)          # the switch morning: at the mid, keeps both
    FIRST = date(2026, 12, 8)       # the first at the last trade

    def setUp(self):
        super().setUp()
        p = mock.patch.object(self.dd, "MARK_BASIS", "last")
        p.start()
        self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def _book(self):
        # T118000: an 18c-wide 71/89 book, 70c last (mid 80c); T112000: a 42c
        # print over a 20/28 book (mid 24c); T124000: never traded (mid 32c)
        return _Client([_m("T118000", "0.7100", "0.8900", "0.7000"),
                        _m("T112000", "0.2000", "0.2800", "0.4200"),
                        _m("T124000", "0.3000", "0.3400", "0.0000")],
                       [{"ticker": f"{EV}-T118000", "position": "-10", "market_exposure_dollars": "3.00"},
                        {"ticker": f"{EV}-T112000", "position": "5", "market_exposure_dollars": "1.50"},
                        {"ticker": f"{EV}-T124000", "position": "2", "market_exposure_dollars": "0.60"}])

    def test_every_read_prices_the_book_both_ways(self):
        lm = self.dd.last_mark
        self.assertEqual(lm(0.71, 0.89, 0.70), 0.70)
        self.assertAlmostEqual(lm(0.30, 0.34, 0.0), 0.32)            # never traded: the mid rule
        self.assertIsNone(lm(0.0, 1.0, 0.0))
        client = self._book()
        out = self.dd.event_pnl(client, EV, "mid")
        # mid: 10 x (1 - .80) - 3.00, 5 x .24 - 1.50, 2 x .32 - .60
        self.assertAlmostEqual(out["unrealized"], -1.26)
        self.assertAlmostEqual(out["unrealized_mid"], -1.26)
        # last: 10 x (1 - .70) - 3.00, 5 x .42 - 1.50, the same .04
        self.assertAlmostEqual(out["unrealized_last"], 0.64)
        self.assertAlmostEqual(self.dd.event_pnl(client, EV, "last")["unrealized"], 0.64)
        self.assertAlmostEqual(self.dd.event_pnl(client, EV)["unrealized"], 0.64)   # MARK_BASIS
        rows, tot, failed, _quiet, by = self.dd.collect_rows(client, [("BTC", [EV])], "mid")
        self.assertEqual(failed, [])
        self.assertAlmostEqual(tot["unrealized"], -1.26)
        self.assertAlmostEqual(tot["unrealized_last"], 0.64)
        self.assertAlmostEqual(by["BTC"]["unrealized_mid"], -1.26)
        self.assertEqual(len(by["BTC"]["legs"]), 3)
        self.assertAlmostEqual(rows[0][1]["pnl"], 1.50 - 1.26)       # realized + unrealized

    def test_the_switch_waits_for_a_morning_that_kept_both(self):
        db = self.dd.day_basis
        legacy = {"2026-12-05": {"cumulative": 1.0}, "2026-12-06": {"cumulative": 2.0}}
        both = {**legacy, "2026-12-07": {"basis": "mid", "cumulative": 3.0,
                                         "alt": {"basis": "last", "cumulative": 33.0}}}
        later = {**both, "2026-12-08": {"basis": "last", "cumulative": 34.0,
                                        "alt": {"basis": "mid", "cumulative": 4.0}}}
        self.assertEqual(db({}, self.ME), "last")
        self.assertEqual(db(legacy, self.ME), "mid")                 # 12/06 kept the mid only
        self.assertEqual(db(both, self.ME), "mid")                   # today's own entry never counts
        self.assertEqual(db(both, self.FIRST), "last")
        self.assertEqual(db(later, date(2026, 12, 9)), "last")
        with mock.patch.object(self.dd, "MARK_BASIS", "mid"):        # CMM_DIGEST_MARK_BASIS=mid
            self.assertEqual(db(later, date(2026, 12, 9)), "mid")    # back at once: both kept

    def test_the_d_d_compares_a_book_with_itself_at_the_same_prices(self):
        with mock.patch.object(self.dd, "PNL_HISTORY_PATH", os.path.join(self.tmp, "pnl.json")):
            self.dd.record_pnl_history(date(2026, 12, 6), {"fleet": 309.5, "cumulative": -698.0})
            snap = {"fleet": 300.004, "cumulative": -700.0, "basis": "mid",
                    "alt": {"basis": "last", "fleet": 450.0, "cumulative": -550.0}}
            label, d = self.dd.pnl_deltas(self.ME, snap)
            self.assertEqual((label, sorted(d)), ("d/d", ["cumulative", "fleet"]))
            self.assertAlmostEqual(d["fleet"], 300.004 - 309.5)
            self.dd.record_pnl_history(self.ME, snap)
            self.assertEqual(self.dd.load_pnl_history()["2026-12-07"],
                             {"fleet": 300.0, "cumulative": -700.0, "basis": "mid",
                              "alt": {"basis": "last", "fleet": 450.0, "cumulative": -550.0}})
            # 12/08 at the last trade: against 12/07's book at the last trade
            label, d = self.dd.pnl_deltas(self.FIRST, {"fleet": 460.0, "cumulative": -540.0,
                                                        "basis": "last"})
            self.assertEqual(label, "d/d")
            self.assertAlmostEqual(d["fleet"], 10.0)
            self.assertAlmostEqual(d["cumulative"], 10.0)
            self.assertAlmostEqual(self.dd.pnl_deltas(self.FIRST, {"fleet": 301.0, "basis": "mid"})[1]["fleet"],
                                   1.0)
            # prices the morning before never kept: no d/d, never a mixed one
            self.dd.record_pnl_history(self.ME, {"fleet": 1.0})
            self.assertEqual(self.dd.pnl_deltas(self.FIRST, {"fleet": 460.0, "basis": "last"}), (None, {}))

    def test_the_cells_keep_both_prices(self):
        path = os.path.join(self.tmp, "cells.json")
        self.dd.record_cells_history(self.ME, {"BTC|low": 130.004},
                                     datetime(2026, 12, 7, 12, tzinfo=timezone.utc), path,
                                     basis="mid", alt={"basis": "last", "cells": {"BTC|low": 160.006}})
        got = self.dd.load_cells_history(path)["2026-12-07"]
        self.assertEqual(got, {"at": "2026-12-07T12:00:00+00:00", "basis": "mid",
                               "cells": {"BTC|low": 130.0},
                               "alt": {"basis": "last", "cells": {"BTC|low": 160.01}}})
        self.assertEqual(self.dd.entry_on(got, "last", "cells"), {"BTC|low": 160.01})
        self.assertEqual(self.dd.entry_on(got, "mid", "cells"), {"BTC|low": 130.0})
        self.assertIsNone(self.dd.entry_on({"cells": {}}, "last", "cells"))     # before: the mid only

    def test_the_week_runs_through_the_switch_morning_like_with_like(self):
        cells_hist = {
            "2026-12-01": {"at": "2026-12-01T12:00:00+00:00", "cells": _cells(BTC_low=100.0, ETH_low=50.0)},
            "2026-12-07": {"at": "2026-12-07T12:00:00+00:00", "basis": "mid",
                           "cells": _cells(BTC_low=130.0, ETH_low=40.0),
                           "alt": {"basis": "last", "cells": _cells(BTC_low=160.0, ETH_low=45.0)}}}
        pnl = {"2026-12-01": {"cumulative": 150.0},
               "2026-12-07": {"basis": "mid", "cumulative": 170.0,
                              "alt": {"basis": "last", "cumulative": 205.0}}}
        now = _cells(BTC_low=170.0, ETH_low=44.0)
        alt = {"basis": "mid", "cells": _cells(BTC_low=135.0, ETH_low=39.0), "cum": 174.0}
        drv = self.dd.drivers(now, cells_hist, self.FIRST, pnl, 214.0, "last", alt)
        day, week = drv["day"], drv["week"]
        self.assertEqual((day["base"], day["via"], day["note"], day["basis"]),
                         ("2026-12-07", None, None, "last"))
        self.assertAlmostEqual(day["total"], 9.0)                    # 214 - 205, not 214 - 170
        self.assertAlmostEqual(day["moves"]["BTC|low"], 10.0)
        self.assertAlmostEqual(day["moves"]["ETH|low"], -1.0)
        self.assertEqual((week["base"], week["via"], week["basis"]), ("2026-12-01", "2026-12-07", "last"))
        self.assertAlmostEqual(week["total"], 29.0)                  # (214 - 205) + (170 - 150)
        self.assertAlmostEqual(week["moves"]["BTC|low"], 40.0)       # (170 - 160) + (130 - 100)
        self.assertAlmostEqual(week["moves"]["ETH|low"], -11.0)      # (44 - 45) + (40 - 50)
        self.assertEqual(self.dd._window_label(week, self.FIRST, 7),
                         "since the Tue Dec 1 digest; at the bots' mid to the Mon Dec 7 digest, "
                         "at Kalshi's last trade after it")
        text = "\n".join(self.dd.drivers_text(drv, self.FIRST, {}, {}, {}))
        self.assertIn("Past week (since the Tue Dec 1 digest; at the bots' mid to the Mon Dec 7", text)
        self.assertIn("open positions at Kalshi&#x27;s last trade",
                      "".join(self.dd.drivers_html(drv, self.FIRST, {}, {}, {})))
        # no morning kept both (its cells were never written): the window
        # runs at the mid, this morning's book priced the old way
        drv = self.dd.drivers(now, {"2026-12-01": cells_hist["2026-12-01"]}, self.FIRST, pnl, 214.0,
                              "last", alt)
        self.assertEqual((drv["week"]["basis"], drv["week"]["via"]), ("mid", None))
        self.assertAlmostEqual(drv["week"]["total"], 24.0)           # 174 - 150
        self.assertAlmostEqual(drv["week"]["moves"]["BTC|low"], 35.0)
        self.assertIn("at the bots' mid, the prices that digest kept",
                      self.dd._window_label(drv["week"], self.FIRST, 7))
        # the switch morning itself compares mid with mid, as before
        drv = self.dd.drivers(_cells(BTC_low=130.0, ETH_low=40.0), {"2026-12-01": cells_hist["2026-12-01"]},
                              self.ME, pnl, 170.0, "mid",
                              {"basis": "last", "cells": cells_hist["2026-12-07"]["alt"]["cells"], "cum": 205.0})
        self.assertEqual((drv["day"]["via"], drv["day"]["note"], drv["day"]["basis"]), (None, None, "mid"))
        self.assertAlmostEqual(drv["day"]["total"], 20.0)

    def test_the_chart_steps_where_the_prices_changed(self):
        hist = {"2026-12-05": {"cumulative": 100.0}, "2026-12-06": {"cumulative": 110.0},
                "2026-12-07": {"basis": "mid", "cumulative": 120.0,
                               "alt": {"basis": "last", "cumulative": 150.0}}}
        s = self.dd.chart_series(hist, self.FIRST, 155.0, "last", 128.0)
        self.assertEqual([(p[0].day, p[1], p[2], p[3], p[4]) for p in s],
                         [(5, 100.0, None, "mid", None), (6, 110.0, 10.0, "mid", None),
                          (7, 120.0, 10.0, "mid", 150.0), (8, 155.0, 5.0, "last", 128.0)])
        runs, steps = self.dd.chart_runs(s)
        self.assertEqual(runs, [[(date(2026, 12, 5), 100.0), (date(2026, 12, 6), 110.0),
                                 (date(2026, 12, 7), 120.0)],
                                [(date(2026, 12, 7), 150.0), (date(2026, 12, 8), 155.0)]])
        self.assertEqual(steps, [(date(2026, 12, 7), 120.0, 150.0)])
        png = self.dd.pnl_chart_png(s)
        self.assertTrue(png.startswith(b"\x89PNG"))
        cap = "".join(self.dd.chart_html(s, png))
        self.assertIn("Open positions are at Kalshi's last trade from the Dec 8 digest "
                      "(before it, the bots' mid)", cap)
        self.assertIn("the dotted step on Dec 7 is that morning's book re-priced", cap)
        # the morning before kept nothing on the new prices: no column, no step
        s2 = self.dd.chart_series({"2026-12-06": {"cumulative": 110.0}}, self.ME, 150.0, "last")
        self.assertEqual([p[2] for p in s2], [None, None])
        self.assertEqual(self.dd.chart_runs(s2)[1], [])
        self.assertTrue(self.dd.pnl_chart_png(s2).startswith(b"\x89PNG"))
        self.assertIn("kept no number on the new prices", "".join(self.dd.chart_html(s2, b"x")))

    def test_the_email_says_so_on_the_two_mornings_the_prices_change(self):
        note = self.dd.basis_note
        snap = {"fleet": 10.0, "cumulative": 100.0, "basis": "mid",
                "alt": {"basis": "last", "fleet": 40.0, "cumulative": 130.0}}
        got = note("mid", {"cumulative": 90.0}, snap)
        self.assertTrue(got.startswith("Prices: open positions are at the bots' mid this morning"))
        self.assertIn("from the next digest they are at Kalshi's last trade, as the portfolio "
                      "email and the IMM dashboard price them", got)
        self.assertIn("At Kalshi's last trade this morning: open fleet +40.00, cumulative +130.00, "
                      "+30.00 against the bots' mid.", got)
        snap = {"fleet": 40.0, "cumulative": 130.0, "basis": "last",
                "alt": {"basis": "mid", "fleet": 10.0, "cumulative": 100.0}}
        got = note("last", {"basis": "mid", "cumulative": 100.0}, snap)
        self.assertTrue(got.startswith("Prices: from this digest open positions are at Kalshi's last trade"))
        self.assertIn("open fleet +10.00, cumulative +100.00, -30.00 against Kalshi's last trade.", got)
        self.assertEqual(note("last", {"basis": "last"}, snap), "")              # every later morning
        self.assertEqual(note("mid", None, {"fleet": 1.0}), "")                  # nothing priced twice

    def test_a_backfilled_morning_keeps_the_prices_it_reported_on(self):
        log_path, path = os.path.join(self.tmp, "digest-task.log"), os.path.join(self.tmp, "cells.json")
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(_LOG_BODY.format(ts="2026-12-08 12:00:10", day="2026-12-08", cum=115.0, btc=115.0,
                                     bm=120.0, bh=70.0, bl=50.0))
        pnl = {"2026-12-08": {"cumulative": 115.0, "basis": "last",
                              "alt": {"basis": "mid", "cumulative": 90.0}}}
        self.assertEqual(self.dd.backfill_cells_history(log_path, path, pnl), ["2026-12-08"])
        self.assertEqual(self.dd.load_cells_history(path)["2026-12-08"]["basis"], "last")


if __name__ == "__main__":
    unittest.main()
