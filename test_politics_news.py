"""POLITICS: NEWS-DRIVEN OUT, the tape half (politics_news.py; Jack 2026-11-28:
"remove easily adversely selectable markets / news-driven from autoquoting in
politics"). Never touches the trading box's run-logs: STATUS_DIR is a temp dir."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import politics_news as pn
import incentive_mm as imm

NOW = datetime(2026, 11, 28, 14, 15, tzinfo=timezone.utc).timestamp()


def at(hh, mm, ss=0, day=28):
    return datetime(2026, 11, day, hh, mm, ss, tzinfo=timezone.utc).isoformat()


# KXMEDICAREAGELAW-26NOV's own tape on 11/28 (Kalshi's /markets/trades)
MEDICARE = [(at(16, 0, day=26), 20.0, 1, "yes"),
            (at(13, 43, 48), 19.0, 250, "no"), (at(13, 43, 48), 19.0, 421, "no"),
            (at(13, 43, 48), 19.0, 60, "no"), (at(13, 43, 48), 19.0, 471, "no"),
            (at(13, 43, 48), 19.0, 1864, "no"), (at(13, 43, 48), 19.0, 600, "no"),
            (at(13, 43, 48), 15.0, 350, "no"), (at(13, 46, 22), 11.0, 600, "no"),
            (at(14, 0, 7), 7.0, 421, "yes"), (at(14, 0, 7), 7.0, 155, "yes"),
            (at(14, 0, 7), 7.0, 200, "yes"), (at(14, 0, 7), 7.0, 200, "yes")]


class TestNewsMove(unittest.TestCase):

    def test_the_medicare_sweep_is_a_news_move(self):
        mv = pn.news_move(MEDICARE, NOW)
        self.assertEqual((mv["from_c"], mv["move_c"], mv["takers"]), (20.0, -13.0, "no"))
        self.assertEqual(mv["at"], "2026-11-28 13:43Z")
        self.assertEqual(mv["after_c"], 7.0)

    def test_what_is_no_news_move(self):
        quiet = [(at(10, m), 30.0 if m % 2 else 40.0, 300, "yes" if m % 2 else "no")
                 for m in range(0, 50, 5)]
        self.assertIsNone(pn.news_move(quiet, NOW))          # bid-ask bounce: no side wins
        small = [(at(9, 0), 30.0, 10, "yes"), (at(10, 0), 34.0, 900, "yes")]
        self.assertIsNone(pn.news_move(small, NOW))          # 4c < POLITICS_NEWS_MOVE_C
        thin = [(at(9, 0), 30.0, 10, "yes"), (at(10, 0), 40.0, 150, "yes")]
        self.assertIsNone(pn.news_move(thin, NOW))           # 150 < POLITICS_NEWS_MIN_CT
        back = [(at(9, 0), 30.0, 10, "yes"), (at(10, 0), 40.0, 500, "yes"),
                (at(11, 30), 31.0, 20, "no")]
        self.assertIsNone(pn.news_move(back, NOW))           # gave it back within the hour on
        against = [(at(9, 0), 30.0, 10, "yes"), (at(10, 0), 40.0, 500, "no")]
        self.assertIsNone(pn.news_move(against, NOW))        # sellers do not push it up
        old = [(at(9, 0, day=1), 30.0, 10, "yes"), (at(10, 0, day=1), 50.0, 900, "yes")]
        self.assertIsNone(pn.news_move(old, NOW + 5 * 86400))  # past the lookback
        held = [(at(9, 0), 30.0, 10, "yes"), (at(10, 0), 40.0, 500, "yes"),
                (at(11, 30), 36.0, 20, "no")]
        self.assertEqual(pn.news_move(held, NOW)["move_c"], 10.0)   # kept 6 of the 10c

    def test_an_adding_fill_out_row(self):
        row = {"count": 200.0, "our_left_before": 200.0, "our_remaining_before": 200.0,
               "pos_before": 94.0, "pos_after": -106.0, "is_taker": False}
        self.assertTrue(pn.adding_fill_out(row))
        self.assertFalse(pn.adding_fill_out(dict(row, pos_before=200.0, pos_after=0.0)))
        self.assertFalse(pn.adding_fill_out(dict(row, is_taker=True)))
        self.assertFalse(pn.adding_fill_out(dict(row, our_left_before=300.0)))


class _Client:
    """/markets and /markets/trades from fixtures, recording each call."""

    def __init__(self, markets, tapes):
        self.markets, self.tapes, self.calls = markets, tapes, []

    def get(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        if path == "/markets":
            return {"markets": [{"ticker": t} for t in self.markets.get(params["series_ticker"], [])]}
        if path == "/markets/trades":
            rows = [{"trade_id": f"{params['ticker']}-{i}", "created_time": t,
                     "yes_price_dollars": f"{p / 100:.4f}", "count_fp": f"{n:.2f}",
                     "taker_side": s}
                    for i, (t, p, n, s) in enumerate(self.tapes.get(params["ticker"], []))]
            return {"trades": [r for r in rows
                               if pn._ts(r["created_time"]) >= params["min_ts"]]}
        raise AssertionError(path)


class TestReview(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="polnews_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for p in (mock.patch.object(imm, "STATUS_DIR", self.tmp),
                  mock.patch.object(imm, "POLITICS_AUTO", True),
                  mock.patch.object(imm, "POLITICS_NEWS_GUARD", True)):
            p.start()
            self.addCleanup(p.stop)

        def reset():
            imm.POLITICS_AUTO_SERIES.clear()
            imm._politics_auto_state["mtime"] = 0.0
            imm.POLITICS_NEWS_OUT.clear()
            imm._politics_news_state["mtimes"] = (None, None)
        reset()
        self.addCleanup(reset)
        with open(imm.politics_auto_path(), "w", encoding="utf-8") as f:
            json.dump({"series": ["KXA", "KXB", "KXC", "KXD"]}, f)
        # KXC: an adding fill-out in the fills sink; KXD: the bot's own file
        with open(os.path.join(self.tmp, "fills_2026-11-27.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"ts": NOW - 86400, "ticker": "KXC-26NOV", "series": "KXC",
                                "count": 60.0, "our_left_before": 60.0, "our_book_side": "bid",
                                "our_price_cents": 19, "pos_before": 0.0, "pos_after": 60.0,
                                "is_taker": False}) + "\n")
            f.write(json.dumps({"ts": NOW - 86400, "ticker": "KXB-26NOV", "series": "KXB",
                                "count": 60.0, "our_left_before": 60.0, "pos_before": 60.0,
                                "pos_after": 0.0, "is_taker": False}) + "\n")   # a close
        with open(imm.politics_news_paths()[1], "w", encoding="utf-8") as f:
            json.dump({"series": {"KXD": {"at": "2026-11-28T10:00:00+00:00", "source": "fill",
                                          "why": "KXD-26NOV: a taker filled out our adding bid"}}}, f)
        self.client = _Client({"KXA": ["KXA-26NOV"], "KXB": ["KXB-26NOV"]},
                              {"KXA-26NOV": MEDICARE,
                               "KXB-26NOV": [(at(10, 0), 30.0, 50, "yes"),
                                             (at(11, 0), 31.0, 50, "no")]})
        self.sent = []
        p = mock.patch.object(pn, "_notify", lambda new, n: self.sent.append(sorted(new)))
        p.start()
        self.addCleanup(p.stop)

    def test_the_review_takes_out_the_news_driven_members(self):
        new = pn.review(self.client, NOW)
        self.assertEqual(sorted(new), ["KXA", "KXC", "KXD"])
        self.assertEqual((new["KXA"]["source"], new["KXC"]["source"], new["KXD"]["source"]),
                         ("tape", "fill (sink)", "fill"))
        self.assertIn("KXA-26NOV: 20c -> 7c on 4,771 contracts", new["KXA"]["why"])
        self.assertEqual(self.sent, [["KXA", "KXC", "KXD"]])
        with open(imm.politics_news_paths()[0], encoding="utf-8") as f:
            self.assertEqual(sorted(json.load(f)["series"]), ["KXA", "KXC", "KXD"])
        for s, in_ in (("KXA", False), ("KXB", True), ("KXC", False), ("KXD", False)):
            self.assertEqual(imm.politics_auto_series(s), in_, s)
        # the next run reads only KXB again, and only its trades since the last read
        self.client.calls.clear()
        self.assertEqual(pn.review(self.client, NOW + 1800), {})
        self.assertEqual([c[1].get("ticker") for c in self.client.calls], ["KXB-26NOV"])
        self.assertGreaterEqual(self.client.calls[0][1]["min_ts"], NOW - 300)
        self.assertEqual(len(self.sent), 1)

    def test_dry_keep_and_off(self):
        self.assertEqual(sorted(pn.review(self.client, NOW, dry=True)), ["KXA", "KXC", "KXD"])
        self.assertFalse(os.path.exists(imm.politics_news_paths()[0]))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, pn.TAPE_FILE)))
        with mock.patch.object(imm, "POLITICS_NEWS_KEEP", frozenset({"KXA"})):
            self.assertEqual(sorted(pn.review(self.client, NOW, dry=True)), ["KXC", "KXD"])
        with mock.patch.object(imm, "POLITICS_NEWS_GUARD", False):
            self.assertEqual(pn.review(self.client, NOW), {})
        self.assertEqual(self.sent, [])

    def test_an_unread_tape_is_read_again_next_run(self):
        class _Down(_Client):
            def get(self, path, params=None):
                if path == "/markets/trades":
                    raise RuntimeError("503")
                return super().get(path, params)
        down = _Down(self.client.markets, self.client.tapes)
        self.assertEqual(sorted(pn.review(down, NOW)), ["KXC", "KXD"])
        self.assertEqual(sorted(pn.review(self.client, NOW + 60)), ["KXA"])


if __name__ == "__main__":
    unittest.main()
