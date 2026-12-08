"""imm_ens_watch's whole-account view (the live-session page's toggle, 11/04): each
account fill's sign comes from Kalshi's book_side, never its side / action labels
(Jack 2026-12-08: "Yes, fix it"). /portfolio/fills read through client.get comes raw
and labels a resting ask ("no", "sell"); the old rule (action == "buy") == (side ==
"yes") read it as a buy. No network: the client is a stand-in, incentive_mm a stub
(the page needs the bot only to build its client), the bot's fills sink a temp folder."""
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timezone

import imm_test_sandbox  # noqa: E402  never the live run-logs (2026-12-04)
imm_test_sandbox.install()

sys.modules["incentive_mm"] = types.ModuleType("incentive_mm")
import imm_ens_watch as iw  # noqa: E402

EV = "KXTESTEV-26"
A, B = EV + "-A", EV + "-B"


def raw(fid, t, book_side, yes_c, n, ts, labels=None):
    """A /portfolio/fills record as client.get returns it: a bid reads ("yes", "buy"),
    a resting ask ("no", "sell"); a taker's ask can read ("no", "buy")."""
    side, action = labels or (("yes", "buy") if book_side == "bid" else ("no", "sell"))
    f = {"fill_id": fid, "trade_id": "t" + fid, "order_id": "o" + fid, "ticker": t, "market_ticker": t,
         "side": side, "action": action, "outcome_side": side, "is_taker": False,
         "count_fp": f"{n:.2f}", "yes_price_dollars": f"{yes_c / 100:.4f}",
         "no_price_dollars": f"{(100 - yes_c) / 100:.4f}", "ts": ts,
         "created_time": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")}
    if book_side is not None:
        f["book_side"] = book_side
    return f


class Client:
    """client.get(path, params) over fixed raw fills, every minute's mid at 50c."""

    def __init__(self, fills):
        self.fills = fills

    def get(self, path, params=None):
        params = params or {}
        if path == "/portfolio/fills":
            return {"fills": [f for f in self.fills if f["ts"] >= params.get("min_ts", 0)
                              and (not params.get("ticker") or f["ticker"] == params["ticker"])],
                    "cursor": ""}
        if path.endswith("/candlesticks"):
            return {"candlesticks": [{"end_period_ts": m, "yes_bid": {"close_dollars": "0.2500"},
                                      "yes_ask": {"close_dollars": "0.7500"}}
                                     for m in range(int(params["start_ts"]), int(params["end_ts"]) + 61, 60)]}
        raise AssertionError(f"unexpected read {path}")


def fresh():
    iw._acct.clear()
    iw._acct.update({"fills": {}, "loaded": set(), "max_ts": 0.0})
    iw._candles.clear()
    iw._flat_marks.clear()
    for k in ("acct_series", "acct_by", "acct_series_at"):
        iw._state.pop(k, None)


class AccountViewSideTests(unittest.TestCase):
    def setUp(self):
        self._log_dir = iw.LOG_DIR
        iw.LOG_DIR = tempfile.mkdtemp(prefix="ens_watch_test_")   # no bot fills: every fill is "you"
        fresh()

    def tearDown(self):
        iw.LOG_DIR = self._log_dir
        fresh()

    def test_an_account_fill_takes_its_sign_from_book_side_never_the_labels(self):
        ts = 1796700000
        # a resting ask as the raw feed labels it ("no", "sell"): 5 YES sold at 75c
        self.assertEqual(iw._acct_row(raw("s1", A, "ask", 75, 5, ts)), (float(ts), A, -5.0, 75.0))
        self.assertEqual(iw._acct_row(raw("b1", A, "bid", 25, 3, ts)), (float(ts), A, 3.0, 25.0))
        # a taker's ask reads ("no", "buy"): still a sale
        self.assertEqual(iw._acct_row(raw("k1", A, "ask", 50, 2, ts, labels=("no", "buy")))[2], -2.0)
        f = raw("c1", A, "ask", 25, 1, ts)
        del f["ts"]                                    # the time from created_time
        self.assertEqual(iw._acct_row(f)[:3], (float(ts), A, -1.0))
        with self.assertRaisesRegex(ValueError, r"^account fill n1 has no Kalshi book_side$"):
            iw._acct_row(raw("n1", A, None, 50, 1, ts))

    def test_the_whole_account_view_shows_a_sale_as_a_sale(self):
        """Bought 2 at 25c, then a resting ask sold 7 at 75c: the account is short 5 now
        and held nothing at the start. The view opens flat, realizes +$1.00 on the 2
        matched and marks the open short 5 at the 50c mid (+$1.25); its fills read BUY 2
        and SELL 7. The old rule read the sale as a buy: short 14 at the start, -$1.25 in
        all, and BUY YES twice."""
        now = int(time.time())
        st = now - 600
        c = Client([raw("b1", A, "bid", 25, 2, st + 60), raw("s1", A, "ask", 75, 7, st + 120),
                    # another market's record without a book_side is not the page's: no stop
                    raw("x1", "KXOTHER-26-Z", None, 50, 9, st + 130)])
        d = {"rows": [{"ticker": A, "acct_pos": -5.0, "mid": 50.0, "strike": "A"}]}
        av = iw.acct_view(c, EV, datetime.fromtimestamp(st, timezone.utc), d, True)
        row = av["rows"][A]
        self.assertEqual((row["bot_pos"], row["sess_ct"], row["real"], row["open"], row["open_ct"], row["sess_pnl"]),
                         (-5.0, 9.0, 1.0, 1.25, 5.0, 2.25))
        self.assertEqual([(x["side"], x["n"], x["px"], x["who"]) for x in av["recent"]],
                         [("SELL YES", 7.0, 75, "you"), ("BUY YES", 2.0, 25, "you")])
        self.assertEqual((av["fills_series"]["bought"][-1][1], av["fills_series"]["sold"][-1][1]), (2.0, 7.0))
        self.assertEqual(av["totals"]["bot_sess_pnl"], 2.25)
        self.assertEqual(sorted(iw._acct["fills"]), ["b1", "s1"])

    def test_an_event_fill_without_book_side_stops_the_view_and_says_why(self):
        """Never guessed from the labels: the poller keeps the page's last data and
        shows this error (its except sets only the error)."""
        now = int(time.time())
        st = now - 600
        c = Client([raw("b1", A, "bid", 25, 2, st + 60), raw("n1", B, None, 50, 3, st + 90)])
        d = {"rows": [{"ticker": A, "acct_pos": 2.0, "mid": 50.0, "strike": "A"},
                      {"ticker": B, "acct_pos": 3.0, "mid": 50.0, "strike": "B"}]}
        with self.assertRaisesRegex(ValueError, r"^account fill n1 has no Kalshi book_side$"):
            iw.acct_view(c, EV, datetime.fromtimestamp(st, timezone.utc), d, True)


if __name__ == "__main__":
    unittest.main()
