"""Tests for send_rt_settled_monitor.py (the daily RT SETTLED STRIKES email).
Run with IMM_STATUS_DIR at a scratch directory: the end-to-end test writes a
day log, sinks and the reward cache there.

Worth testing: the on / off spans (restart banners end them, the window clips
them), which fills count, the swing loss of a held position, the verdict, and
one report built off files."""
import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import send_rt_settled_monitor as rs

imm = rs.imm
T = "KXRT-GOD-80"


def _at(h, m=0, d=1):
    return datetime(2026, 11, d, h, m, tzinfo=timezone.utc)


def _line(dt, rest):
    return f"{dt:%Y-%m-%d %H:%M:%S}Z [IMM] {rest}"


def _on(dt, t=T, n=52, score=92, k=80, model=99.1, mid=96.5):
    return _line(dt, f"rt settled {t}: on -- {n} reviews, score {score}%, strike {k}, "
                     f"model {model}%, book mid {mid}c; a touch outside the normal band")


class TestSpans(unittest.TestCase):
    def test_on_off_banner_and_the_window(self):
        a, b = _at(4).timestamp(), _at(4, d=2).timestamp()
        lines = [_on(_at(2)),                                          # before the window
                 _line(_at(6), f"rt settled {T}: off -- the book's 85c mid disagrees"),
                 _on(_at(8)),
                 f"{_at(9):%Y-%m-%d %H:%M:%S}Z === incentive_mm_v1.2 run=x mode=LIVE ===",
                 _on(_at(9, 1)),
                 _on(_at(10), t="KXRT-IPL-70", n=54, score=85, k=70, model=98.6, mid=97.5)]
        sp = rs.parse_spans(lines, a, b)
        self.assertEqual(sp[T]["spans"], [[a, _at(6).timestamp()], [_at(8).timestamp(),
                                                                    _at(9).timestamp()],
                                          [_at(9, 1).timestamp(), b]])
        self.assertTrue(sp[T]["on_at_end"])
        self.assertEqual(sp[T]["info"], dict(n=52, score=92.0, strike=80.0, model=99.1,
                                             mid=96.5))
        self.assertEqual(sp["KXRT-IPL-70"]["info"]["strike"], 70.0)
        # an off line with no span open, and a span wholly before the window
        sp = rs.parse_spans([_on(_at(1)), _line(_at(2), f"rt settled {T}: off -- x"),
                             _line(_at(5), "rt settled KXRT-X-9: off -- y")], a, b)
        self.assertEqual(sp, {})


class TestMoney(unittest.TestCase):
    def test_fills_rewards_and_the_swing(self):
        s, e = _at(8).timestamp(), _at(12).timestamp()
        spans = {T: {"spans": [[s, e]], "info": {"score": 92.0, "strike": 80.0}}}
        fills = [dict(ticker=T, ts=int(_at(9).timestamp()), yes_price_cents=96, count=20,
                      is_taker=False, our_book_side="bid"),
                 dict(ticker=T, ts=int(_at(13).timestamp()), yes_price_cents=96, count=5,
                      is_taker=False, our_book_side="bid"),               # after the span
                 dict(ticker=T, ts=int(_at(10).timestamp()), yes_price_cents=97, count=7,
                      is_taker=True, our_book_side="ask"),                # our own take
                 dict(ticker="KXRT-ZZ-50", ts=int(_at(10).timestamp()), yes_price_cents=50,
                      count=3, is_taker=False, our_book_side="ask")]       # not quoted by it
        got = rs.span_fills(fills, spans)
        self.assertEqual([(f["count"], f["px"], f["side"]) for f in got], [(20.0, 96.0, "bid")])
        rs.value(got, {T: 98.0})
        self.assertAlmostEqual(got[0]["usd"], 0.40)
        h = int(s // 3600)
        rew = rs.rewards(spans, {T: {h: 1.0, h + 1: 1.0, h + 2: 2.0, h + 3: 1.0, h + 4: 9.0}})
        self.assertAlmostEqual(rew[T], 5.0)                      # 08-12Z: 1 + 1 + 2 + 1
        # a long YES under the score loses its cost on a swing; a short YES
        # over the score loses the rest of the dollar; the other way, nothing
        yes = {"score": 92.0, "strike": 80.0}
        no = {"score": 70.0, "strike": 80.0}
        self.assertAlmostEqual(rs.swing_loss(100, 96.0, yes), 96.0)
        self.assertAlmostEqual(rs.swing_loss(-100, 3.0, no), 97.0)
        self.assertEqual(rs.swing_loss(-100, 97.0, yes), 0.0)
        self.assertEqual(rs.swing_loss(100, 3.0, no), 0.0)

    def test_verdict(self):
        ctx = dict(settled=[], since={"net": 4.0}, net=1.0, open={"at_risk": 50.0})
        self.assertEqual(rs.verdict(ctx), ("OK", []))
        self.assertEqual(rs.verdict(dict(ctx, net=-0.5))[0], "WATCH")
        self.assertEqual(rs.verdict(dict(ctx, open={"at_risk": 400.0}))[0], "WATCH")
        self.assertEqual(rs.verdict(dict(ctx, since={"net": -60.0}))[0], "STOP")
        lvl, why = rs.verdict(dict(ctx, settled=[{"as_called": False}]))
        self.assertEqual(lvl, "STOP")
        self.assertIn("against the side the model called", why[0])


class TestReport(unittest.TestCase):
    """One day off files in the scratch STATUS_DIR."""

    def setUp(self):
        self.d = imm.STATUS_DIR
        self.made = []

    def tearDown(self):
        for p in self.made:
            try:
                os.remove(p)
            except OSError:
                pass

    def _write(self, name, text):
        p = os.path.join(self.d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        self.made.append(p)

    def test_a_day_off_files(self):
        day = date(2026, 10, 30)                       # 04:00Z 10/30 -> 04:00Z 10/31 (EDT)
        a, b = rs.lm.day_window(day)
        on_at = datetime.fromtimestamp(a, timezone.utc) + timedelta(hours=4)
        self._write("incentive-mm-2026-10-30.log", "\n".join([
            _on(on_at),
            _line(on_at + timedelta(hours=6), f"rt settled {T}: off -- the RT read is stale"),
        ]) + "\n")
        f1 = dict(ticker=T, ts=int((on_at + timedelta(hours=1)).timestamp()),
                  yes_price_cents=96, count=10, is_taker=False, our_book_side="bid",
                  order_id="o1")
        self._write("fills_2026-10-30.jsonl", json.dumps(f1) + "\n")
        h0 = int(on_at.timestamp() // 3600)
        cache = {"cycle_log_2026-10-30.csv": {"markets": {T: {str(h0 + i): 0.5
                                                             for i in range(8)}}}}
        self._write(rs.lm.HOURLY_CACHE_FILE, json.dumps(cache))
        self._write(rs.STORE_FILE, json.dumps({"days": {"2026-10-29": {"net": -2.0}}}))
        # the day's selection rows: a strike whose cutoff the rule moved to
        # 04:00 ET (6h before the 10:00 ET close), quoted; one under the floor;
        # one on the family's own 10:00 ET stand-down (not the rule's). The
        # one under the floor projected more early in the day than at the last
        # refresh, with less of its program left
        early_ts = datetime.fromtimestamp(a, timezone.utc) + timedelta(hours=2)
        snap_ts = datetime.fromtimestamp(a, timezone.utc) + timedelta(hours=10)
        rows = [dict(ts=early_ts.isoformat(), ticker="KXRT-IPL-72", decision="payout_floor",
                     cutoff="2026-11-23T09:00:00+00:00", projected_total=0.36, qdays=0.96,
                     banked=0.0, floor_bar=1.3),
                dict(ts=snap_ts.isoformat(), ticker=T, decision="selected",
                     cutoff="2026-11-09T09:00:00+00:00", projected_total=2.1, floor_bar=1.3),
                dict(ts=snap_ts.isoformat(), ticker="KXRT-IPL-72", decision="payout_floor",
                     cutoff="2026-11-23T09:00:00+00:00", projected_total=0.2, qdays=0.62,
                     banked=0.0, floor_bar=1.3),
                dict(ts=snap_ts.isoformat(), ticker="KXRT-HUN-80", decision="payout_floor",
                     cutoff="2026-11-16T15:00:00+00:00", projected_total=0.1, floor_bar=1.3),
                # at 99.5c until the rule's stand-down, then past it: priced
                # out, never "qualified inside 2-98c"
                dict(ts=early_ts.isoformat(), ticker="KXRT-WIC-60", decision="extreme_mid",
                     cutoff="2026-10-30T08:00:00+00:00", projected_total=0.0, floor_bar=1.3),
                dict(ts=snap_ts.isoformat(), ticker="KXRT-WIC-60", decision="cutoff",
                     cutoff="2026-10-30T08:00:00+00:00", projected_total=0.0, floor_bar=1.3)]
        self._write("selection_snapshot_2026-10-30.jsonl",
                    "".join(json.dumps(r) + "\n" for r in rows))
        now = datetime.fromtimestamp(b, timezone.utc) + timedelta(hours=8)
        ctx = rs.build_report(day, now=now)
        self.assertEqual(list(ctx["spans"]), [T])
        self.assertAlmostEqual(ctx["net_rewards"], 3.0)          # 6 hours x $0.50
        self.assertEqual(len(ctx["fills"]), 1)
        self.assertIsNone(ctx["fills"][0]["usd"])                # no mark in the sinks
        self.assertAlmostEqual(ctx["since"]["net"], 1.0)         # -2 + 3
        self.assertEqual(ctx["level"], "OK")
        text = rs.render_text(ctx)
        self.assertIn("NET +$3.00: rewards +$3.00 on 1 strike(s) over 6.0 market-hours", text)
        self.assertIn("Since it went live (2026-10-29): net +$1.00 over 2 day(s)", text)
        self.assertIn("RT settled strikes 10/30: net +$3.00", rs.subject_for(ctx))
        self.assertEqual(sorted(ctx["admitted"]), ["KXRT-GOD-80", "KXRT-IPL-72", "KXRT-WIC-60"])
        self.assertEqual(ctx["admitted"]["KXRT-WIC-60"]["decision"], "extreme_mid")
        self.assertIn("1 more qualified but traded at 99c or above", text)
        self.assertIn("ADMITTED: 2 strike(s) qualified inside 2-98c at the day's last "
                      "refresh; 1 quoted (KXRT-GOD 80).", text)
        # its BEST refresh of the day, not the last (11/02: the last refresh,
        # minutes before the daily program rolled, read "$0.00 projected")
        self.assertIn("The rest stayed out under the payout bar.", text)
        self.assertIn("    KXRT-IPL 72: $0.36 at 02:00 ET, with 23h of its program left, "
                      "vs $1.30: x3.6", text)
        self.assertEqual(ctx["admitted"]["KXRT-IPL-72"]["decision"], "payout_floor")
        self.assertIn("<li>", rs.render_html(ctx))


class TestStoreOnly(unittest.TestCase):
    """--store-only (Jack 2026-11-27: the email is not needed; the daily review still
    reads the store): the day lands in rt_settled_report.json, no email, no marker."""

    def test_writes_the_store_and_sends_nothing(self):
        from unittest import mock
        path = os.path.join(imm.STATUS_DIR, rs.STORE_FILE)
        before = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        markers = set(os.listdir(imm.STATUS_DIR))
        ctx = {"store": {"days": {"2026-10-30": {"net": 3.0, "level": "OK"}}}}
        try:
            with mock.patch.object(rs, "build_report", return_value=ctx), \
                 mock.patch.object(rs, "render_text", return_value="text"), \
                 mock.patch.object(rs, "render_html", return_value="<p>html</p>"), \
                 mock.patch.object(rs, "subject_for", return_value="subject"), \
                 mock.patch.object(rs.lm, "low_priority"), \
                 mock.patch.object(imm, "Alerter", side_effect=AssertionError("emailed")):
                self.assertEqual(rs.main(["--store-only"]), 0)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["days"]["2026-10-30"]["net"], 3.0)
            new = set(os.listdir(imm.STATUS_DIR)) - markers - {rs.STORE_FILE}
            self.assertFalse([n for n in new if n.startswith("imm_rt_settled_sent_")])
        finally:
            if before is None:
                try:
                    os.remove(path)
                except OSError:
                    pass
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(before)


if __name__ == "__main__":
    unittest.main()
