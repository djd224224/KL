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

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import politics_news as pn
import incentive_mm as imm
imm_test_sandbox.install(imm)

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

    def test_the_latest_news_move(self):
        # the election headcount pause (2026-11-30) reads the move that qualified
        # LAST: on the Medicare tape the window from the 15c trade completes at
        # 14:00:07 (to 7c), after the 13:43:48 and 13:46:22 ones
        mv = pn.latest_news_move(MEDICARE, NOW)
        self.assertEqual(mv["qualify_ts"], pn._ts(at(14, 0, 7)))
        self.assertEqual((mv["from_c"], mv["to_c"], mv["takers"]), (15.0, 7.0, "no"))
        later = pn.latest_news_move(MEDICARE, NOW, since_ts=pn._ts(at(13, 44)))
        self.assertEqual(later["qualify_ts"], pn._ts(at(13, 46, 22)))
        self.assertIsNone(pn.latest_news_move(MEDICARE, NOW, since_ts=pn._ts(at(13, 47))))
        self.assertIsNone(pn.latest_news_move([(at(9, 0), 30.0, 10, "yes"),
                                               (at(10, 0), 34.0, 900, "yes")], NOW))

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
    PAUSE_H = 0.0          # out for good, the rule as built on 11/28

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="polnews_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for p in (mock.patch.object(imm, "STATUS_DIR", self.tmp),
                  mock.patch.object(imm, "POLITICS_AUTO", True),
                  mock.patch.object(imm, "POLITICS_NEWS_GUARD", True),
                  # the review as built on 11/28: out for good
                  # (IMM_POLITICS_NEWS_PAUSE_H=0); TestReviewPause has the pause
                  mock.patch.object(imm, "POLITICS_NEWS_PAUSE_H", self.PAUSE_H)):
            p.start()
            self.addCleanup(p.stop)

        saved_extra = set(imm.ELECTION_EXTRA_SERIES)

        def reset():
            imm.POLITICS_AUTO_SERIES.clear()
            imm._politics_auto_state["mtime"] = 0.0
            imm.POLITICS_NEWS_OUT.clear()
            imm._politics_news_state["mtimes"] = (None, None)
            # no election headcount vote unless a test enrolls one (2026-11-30)
            imm.ELECTION_EXTRA_SERIES.clear()
            imm._election_extra_state["mtime"] = 0.0
        reset()
        self.addCleanup(lambda: imm.ELECTION_EXTRA_SERIES.update(saved_extra))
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

    def test_election_headcount_votes_pause(self):
        # Jack 2026-11-30 ("build 3 hour pause"): a Speaker-vote ladder with the
        # Medicare tape pauses 3h from this run; the same move never pauses it
        # again; the pause leaves the file once run out; a popular-vote series
        # with the same tape is never read; a pause sends no email
        with open(imm.election_extra_path(), "w", encoding="utf-8") as f:
            json.dump({"series": ["KXJEFFRIESVOTES", "KXGOVOHTEST"]}, f)
        self.client.markets.update({"KXJEFFRIESVOTES": ["KXJEFFRIESVOTES-27FEB01-AL200"],
                                    "KXGOVOHTEST": ["KXGOVOHTEST-26NOV03-X"]})
        self.client.tapes.update({"KXJEFFRIESVOTES-27FEB01-AL200": MEDICARE,
                                  "KXGOVOHTEST-26NOV03-X": MEDICARE})
        hc = "KXJEFFRIESVOTES"
        with mock.patch.object(imm, "ELECTION_ALLOW", True):
            with mock.patch.object(imm, "ELECTION_HEADCOUNT_NEWS", False):
                self.assertNotIn(hc, pn.review(self.client, NOW, dry=True))
            with mock.patch.object(imm, "ELECTION_HEADCOUNT_NEWS", True):
                got = pn.review(self.client, NOW)
                self.assertEqual(sorted(got), ["KXA", "KXC", "KXD", hc])
                e = got[hc]
                self.assertEqual((e["source"], e["until"], e["qualify_ts"]),
                                 ("tape (pause)", "2026-11-28T17:15:00+00:00",
                                  pn._ts(at(14, 0, 7))))
                self.assertIn("15c -> 7c on", e["why"])
                self.assertIn("paused 3h to 2026-11-28 17:15Z", e["why"])
                self.assertIsNotNone(imm.election_headcount_out(hc, now_ts=NOW))
                self.assertIsNone(imm.election_headcount_out(hc, now_ts=NOW + 3 * 3600 + 1))
                self.assertIsNone(imm.election_headcount_out("KXGOVOHTEST", now_ts=NOW))
                self.assertEqual(self.sent, [["KXA", "KXC", "KXD"]])
                # the same move half an hour on: no fresh pause, the entry stays
                self.assertEqual(pn.review(self.client, NOW + 1800), {})
                with open(imm.politics_news_paths()[0], encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["series"][hc]["until"],
                                     "2026-11-28T17:15:00+00:00")
                # past the pause: nothing new, and the run-out entry leaves the file
                self.assertEqual(pn.review(self.client, NOW + 4 * 3600), {})
                with open(imm.politics_news_paths()[0], encoding="utf-8") as f:
                    left = json.load(f)["series"]
                self.assertNotIn(hc, left)
                self.assertEqual(sorted(left), ["KXA", "KXC", "KXD"])
        read = {c[1].get("series_ticker") or imm.series_of(c[1].get("ticker") or "")
                for c in self.client.calls}
        self.assertNotIn("KXGOVOHTEST", read)
        self.assertIn(hc, read)

    def test_an_unread_tape_is_read_again_next_run(self):
        class _Down(_Client):
            def get(self, path, params=None):
                if path == "/markets/trades":
                    raise RuntimeError("503")
                return super().get(path, params)
        down = _Down(self.client.markets, self.client.tapes)
        self.assertEqual(sorted(pn.review(down, NOW)), ["KXC", "KXD"])
        self.assertEqual(sorted(pn.review(self.client, NOW + 60)), ["KXA"])


class TestReviewPause(unittest.TestCase):
    """POLITICS: A 3-HOUR PAUSE, NOT OUT FOR GOOD (Jack 2026-11-30: "yes" to
    "Switch the Politics rule from out-for-good to a 3-hour pause?"): fresh
    evidence pauses a member 3h from the run; evidence older than 3h, a close
    and the bot's old out-for-good entry do not; a pause sends no email and
    leaves the file once it has run out. TestReview's fixture."""
    PAUSE_H = 3.0
    setUp = TestReview.setUp

    def test_fresh_evidence_pauses_a_member_3h(self):
        # KXC: an adding fill-out an hour ago (the fixture's other one is a day old)
        with open(os.path.join(self.tmp, "fills_2026-11-28.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"ts": NOW - 3600, "ticker": "KXC-26NOV", "series": "KXC",
                                "count": 60.0, "our_left_before": 60.0, "our_book_side": "bid",
                                "our_price_cents": 18, "pos_before": 60.0, "pos_after": 120.0,
                                "is_taker": False}) + "\n")
        got = pn.review(self.client, NOW)
        self.assertEqual(sorted(got), ["KXA", "KXC"])
        self.assertEqual((got["KXA"]["source"], got["KXA"]["until"]),
                         ("tape (pause)", "2026-11-28T17:15:00+00:00"))
        self.assertEqual((got["KXC"]["source"], got["KXC"]["until"], got["KXC"]["qualify_ts"]),
                         ("fill (sink, pause)", "2026-11-28T17:15:00+00:00", NOW - 3600))
        self.assertIn("paused 3h to 2026-11-28 17:15Z", got["KXC"]["why"])
        self.assertEqual(self.sent, [])                         # a pause sends no email
        # KXD's entry in the bot's file is the old out-for-good kind (no
        # "until", 10:00Z): over 3h after its "at", so KXD quotes
        for s, out in (("KXA", True), ("KXB", False), ("KXC", True), ("KXD", False)):
            self.assertEqual(imm.politics_news_out(s, now_ts=NOW) is not None, out, s)
        self.assertIsNone(imm.politics_news_out("KXA", now_ts=NOW + 3 * 3600 + 1))
        # the same evidence half an hour on: no fresh pause
        self.assertEqual(pn.review(self.client, NOW + 1800), {})
        # past the pauses: nothing new, and both leave the file
        self.assertEqual(pn.review(self.client, NOW + 4 * 3600), {})
        with open(imm.politics_news_paths()[0], encoding="utf-8") as f:
            self.assertEqual(json.load(f)["series"], {})
        self.assertEqual(self.sent, [])

    def test_the_switch_back_is_out_for_good(self):
        with mock.patch.object(imm, "POLITICS_NEWS_PAUSE_H", 0.0):
            self.assertEqual(sorted(pn.review(self.client, NOW, dry=True)), ["KXA", "KXC", "KXD"])


class TestNamedEventNews(unittest.TestCase):
    """NAMED EVENTS STAND DOWN 24H ON NEWS (Jack 2026-12-02: "Check when news
    comes out and stand down", then "Yes, build it for both", then "Yes, use
    15c"): a 15c news move in any open market of the series -- the sibling 2026
    event's too -- stands the named event down 24h from the run; an 11c move
    (a Politics news move, and a 10c one) does not; the same move never twice;
    a later one starts a fresh 24h; the entry leaves the file once run out;
    dry writes nothing; off reads nothing."""
    EV, SIB = "KXEBOLACOUNTRY-JAN28", "KXEBOLACOUNTRY-27-KEN"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nenews_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for p in (mock.patch.object(imm, "STATUS_DIR", self.tmp),
                  mock.patch.object(imm, "NAMED_EVENTS_ENABLE", True),
                  mock.patch.object(imm, "NAMED_EVENT_NEWS", True)):
            p.start()
            self.addCleanup(p.stop)

        def reset():
            imm.NAMED_EVENT_NEWS_OUT.clear()
            imm._named_event_news_state["mtime"] = None
        reset()
        self.addCleanup(reset)
        # Kenya in the 2026 event: 9c to 31c on 700 contracts, YES takers, held
        # (11c to 13:05, then 22c by 13:20: only the second is a 15c move)
        self.jump = [(at(11, 0), 9.0, 5, "no"), (at(13, 5), 20.0, 300, "yes"),
                     (at(13, 20), 31.0, 400, "yes"), (at(14, 10), 30.0, 20, "no")]
        self.client = _Client(
            {"KXEBOLACOUNTRY": ["KXEBOLACOUNTRY-JAN28-KEN", self.SIB],
             "KXH5N1COUNT": ["KXH5N1COUNT-28JAN01-A2"]},
            {self.SIB: list(self.jump),
             # 50c to 61c on 900: a Politics news move (5c), and 10c, not 15c
             "KXH5N1COUNT-28JAN01-A2": [(at(12, 0), 50.0, 10, "yes"),
                                        (at(13, 0), 61.0, 900, "yes")]})

    def _file(self):
        with open(imm.named_event_news_path(), encoding="utf-8") as f:
            return json.load(f)["events"]

    def test_a_10c_move_in_the_series_stands_the_event_down_24h(self):
        self.assertEqual(sorted(pn.review_named_events(self.client, NOW, dry=True)), [self.EV])
        self.assertFalse(os.path.exists(imm.named_event_news_path()))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, pn.NAMED_TAPE_FILE)))
        # at the 10c it was built at, H5N1's 11c move would stand it down too
        with mock.patch.object(imm, "NAMED_EVENT_NEWS_MOVE_C", 10.0):
            self.assertEqual(sorted(pn.review_named_events(self.client, NOW, dry=True)),
                             [self.EV, "KXH5N1COUNT-28JAN01"])
        got = pn.review_named_events(self.client, NOW)
        self.assertEqual(sorted(got), [self.EV])
        e = got[self.EV]
        self.assertEqual((e["source"], e["event"], e["ticker"], e["until"], e["qualify_ts"]),
                         ("tape (named event stand-down)", self.EV, self.SIB,
                          "2026-11-29T14:15:00+00:00", pn._ts(at(13, 20))))
        self.assertIn("9c -> 31c on 700 contracts", e["why"])
        self.assertIn("paused 24h to 2026-11-29 14:15Z", e["why"])
        self.assertEqual(sorted(self._file()), [self.EV])
        for t, out in ((self.EV, True), ("KXEBOLACOUNTRY-JAN28-UGA", True),
                       ("KXH5N1COUNT-28JAN01-A2", False), (self.SIB, False)):
            self.assertEqual(imm.named_event_news_out(t, now_ts=NOW) is not None, out, t)
        self.assertIsNone(imm.named_event_news_out(self.EV, now_ts=NOW + 24 * 3600 + 1))
        # the same move half an hour on: no fresh stand-down, the entry stays
        self.assertEqual(pn.review_named_events(self.client, NOW + 1800), {})
        self.assertEqual(self._file()[self.EV]["until"], "2026-11-29T14:15:00+00:00")
        # a later move (11/29 10:00Z, 30c to 55c on 500) starts a fresh 24h
        self.client.tapes[self.SIB] += [(at(10, 0, day=29), 55.0, 500, "yes")]
        later = NOW + 21 * 3600                       # 11/29 11:15Z
        got = pn.review_named_events(self.client, later)
        self.assertEqual(got[self.EV]["until"], "2026-11-30T11:15:00+00:00")
        # past it: nothing new, and the run-out entry leaves the file
        self.assertEqual(pn.review_named_events(self.client, later + 24 * 3600 + 60), {})
        self.assertEqual(self._file(), {})

    def test_off_reads_nothing_and_an_unread_tape_is_read_again(self):
        with mock.patch.object(imm, "NAMED_EVENT_NEWS", False):
            self.assertEqual(pn.review_named_events(self.client, NOW), {})
        self.assertEqual(self.client.calls, [])

        class _Down(_Client):
            def get(self, path, params=None):
                if path == "/markets/trades":
                    raise RuntimeError("503")
                return super().get(path, params)
        down = _Down(self.client.markets, self.client.tapes)
        self.assertEqual(pn.review_named_events(down, NOW), {})
        self.assertEqual(sorted(pn.review_named_events(self.client, NOW + 60)), [self.EV])


if __name__ == "__main__":
    unittest.main()
