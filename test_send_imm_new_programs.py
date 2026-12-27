#!/usr/bin/env python3
"""Unit tests for send_imm_new_programs.py — the daily "new incentive
programs" email (Jack 2026-09-13: "new daily morning email, table of all the
new incentive rewards events that started in the past day").

Run: python -m unittest test_send_imm_new_programs

What is worth testing here is NOT the HTML — it is the two ways this email
can lie:
  * report an old event as new (the program-ROLL case: a second period opens
    on an event that has been paying for weeks, which is what would happen if
    "new" were decided on start_date alone), and
  * silently drop a real one (a day the send fails must widen the next
    window, and a collapsed feed must not advance the watermark).
Plus the money math: period_reward is CENTI-CENTS and an hourly program's
$/day is a rate, both of which are easy to get wrong by 100x.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
_ENV_BEFORE_IMPORT = dict(os.environ)    # (TestNoLiveLauncherEnv, 2026-12-07)
import send_imm_new_programs as np                                  # noqa: E402
import incentive_mm as imm                                          # noqa: E402
imm_test_sandbox.install(imm)

NOW = datetime(2026, 9, 13, 11, 30, tzinfo=timezone.utc)            # 7:30 AM ET


# The incentive_mm globals setUpModule rebinds, put back by tearDownModule
# (2026-12-07): ALLOWLIST_ONLY off leaked into the next module run in the same
# process (test_imm_scan_graduates failed two allowlist tests after this one).
_IMM_REBOUND = ("STATUS_DIR", "ALERT_RECIPIENTS", "EVENT_OVERRIDES_FILE",
                "EXTRA_ALLOW_FILE", "FINECON_EXTRA_FILE", "ALLOWLIST_ONLY")
_IMM_SAVED: dict = {}


def tearDownModule():
    for k, v in _IMM_SAVED.items():
        setattr(imm, k, v)
    _IMM_SAVED.clear()


def setUpModule():
    """Sandbox every file path away from the live run-logs directory, and make
    sure no test can SMTP the user (the trading box has live creds in env).
    The incentive_mm globals it rebinds are put back by tearDownModule."""
    _IMM_SAVED.update({k: getattr(imm, k) for k in _IMM_REBOUND})
    tmp = tempfile.mkdtemp(prefix="imm_newprog_test_")
    imm.STATUS_DIR = tmp
    imm.ALERT_RECIPIENTS = []
    imm.EVENT_OVERRIDES_FILE = os.path.join(tmp, "event_start_overrides.json")
    imm.EXTRA_ALLOW_FILE = os.path.join(tmp, "extra_allow_series.json")
    imm.FINECON_EXTRA_FILE = os.path.join(tmp, "finecon_extra_series.json")
    np.SEEN_PATH = os.path.join(tmp, "imm_new_programs_seen.json")
    np.STATE_PATH = os.path.join(tmp, "imm_state.json")
    np.dash.STATUS_DIR = tmp          # the selection snapshot the estimates read
    # Fixture series are not in the production allowlist; allowlist policy has
    # its own tests below that patch _allowed/_blocked explicitly.
    imm.ALLOWLIST_ONLY = False
    # The upcoming section builds an offline bot and reads the live upcoming
    # feed; test_imm_upcoming covers it with its own fakes.
    np.UPCOMING_SECTION = False


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def prog(ticker, start, end, reward=1000000, target=1000, itype="liquidity",
         paid=False, pid=None):
    """One /incentive_programs row. reward is CENTI-CENTS (1,000,000 = $100)."""
    return {"id": pid or f"{ticker}:{_iso(start)}", "market_ticker": ticker,
            "start_date": _iso(start), "end_date": _iso(end),
            "period_reward": reward, "target_size_fp": target,
            "discount_factor_bps": 5000, "incentive_type": itype,
            "paid_out": paid}


class TestNoLiveLauncherEnv(unittest.TestCase):
    """2026-12-07: importing this email (-> imm_quote_gaps) put the box's live launcher
    env into the test's process before incentive_mm read its config, so the bot's
    blocks here were the live day's: after this module, test_imm_scan_graduates failed
    at night (the live night pilot lists KXAAAGASMAXM). Now the import changes no name
    the launcher sets."""

    def test_the_import_left_every_launcher_name_as_it_was(self):
        import imm_launcher_env as le
        env = le.launcher_env()
        self.assertGreater(len(env), 10)                    # the repo's launcher was read
        moved = {k: (_ENV_BEFORE_IMPORT.get(k), os.environ.get(k)) for k in env
                 if os.environ.get(k) != _ENV_BEFORE_IMPORT.get(k)}
        self.assertEqual(moved, {})


class FakeClient:
    """Pages /incentive_programs and answers /events/<ticker> titles."""

    def __init__(self, rows, page_size=1000, titles=None):
        self.rows = list(rows)
        self.page_size = page_size
        self.titles = titles or {}
        self.calls = []

    def get(self, path, params=None):
        params = params or {}
        self.calls.append((path, dict(params)))
        if path == "/incentive_programs":
            rows = [r for r in self.rows
                    if params.get("status") in (None, "active")]
            start = int(params.get("cursor") or 0)
            page = rows[start:start + self.page_size]
            nxt = start + self.page_size
            return {"incentive_programs": page,
                    "next_cursor": str(nxt) if nxt < len(rows) else None}
        if path.startswith("/events/"):
            return {"event": {"title": self.titles.get(path.split("/")[-1], "")}}
        return {}


def write_seen(rec):
    with open(np.SEEN_PATH, "w", encoding="utf-8") as f:
        json.dump(rec, f)


def clear_files():
    for p in (np.SEEN_PATH, np.STATE_PATH):
        if os.path.exists(p):
            os.remove(p)
    for name in os.listdir(imm.STATUS_DIR):
        if name.startswith(("imm_new_programs_sent_", "selection_snapshot_",
                            "guard_skips_")):
            os.remove(os.path.join(imm.STATUS_DIR, name))
    gaps_cache = getattr(np.gaps, "_TITLE_CACHE", None)
    if isinstance(gaps_cache, dict):
        gaps_cache.clear()


def run_report(rows, now=NOW, **kw):
    client = FakeClient(rows)
    with mock.patch.object(imm, "build_client", return_value=client):
        return np.build_report(now, **kw) + (client,)


# ---------------------------------------------------------------------------
# Money math and roll-up
# ---------------------------------------------------------------------------

class RollUp(unittest.TestCase):
    def test_centi_cents_to_dollars_and_per_day(self):
        """1,000,000 centi-cents = $100; over 2 days that is $50/day."""
        rows = [prog("KXA-26SEP20-T1", NOW - timedelta(days=1),
                     NOW + timedelta(days=1), reward=1000000)]
        events, _ = np.roll_up_events(rows, NOW)
        rec = events["KXA-26SEP20"]
        self.assertAlmostEqual(rec["pool_total"], 100.0, places=6)
        self.assertAlmostEqual(rec["pool_day"], 50.0, places=6)

    def test_hourly_program_rate_is_floored_at_one_hour(self):
        """A 1h program worth $10 is $240/day, not a division blow-up."""
        rows = [prog("KXTEMPMIAH-26SEP13-T80", NOW, NOW + timedelta(hours=1),
                     reward=100000)]
        events, _ = np.roll_up_events(rows, NOW)
        self.assertAlmostEqual(events["KXTEMPMIAH-26SEP13"]["pool_day"],
                               240.0, places=6)

    def test_event_aggregates_markets_and_overlapping_programs(self):
        rows = [
            prog("KXB-26SEP20-T1", NOW, NOW + timedelta(days=1), reward=500000),
            prog("KXB-26SEP20-T2", NOW, NOW + timedelta(days=1), reward=500000),
            # a second program joining the SAME market late — both pay
            prog("KXB-26SEP20-T1", NOW + timedelta(hours=6),
                 NOW + timedelta(days=2), reward=200000, target=2000,
                 pid="second"),
        ]
        events, _ = np.roll_up_events(rows, NOW)
        rec = events["KXB-26SEP20"]
        self.assertEqual(len(rec["tickers"]), 2)
        self.assertEqual(rec["n_programs"], 3)
        self.assertAlmostEqual(rec["pool_total"], 120.0, places=6)
        self.assertEqual(rec["start"], NOW)                 # earliest
        self.assertEqual(rec["end"], NOW + timedelta(days=2))   # latest
        self.assertEqual(rec["target"], 2000)               # max depth ask

    def test_non_liquidity_is_skipped_but_counted(self):
        rows = [prog("KXC-26SEP20-T1", NOW, NOW + timedelta(days=1)),
                prog("KXC-26SEP20-T2", NOW, NOW + timedelta(days=1),
                     itype="volume")]
        events, skipped = np.roll_up_events(rows, NOW)
        self.assertEqual(len(events["KXC-26SEP20"]["tickers"]), 1)
        self.assertEqual(skipped["volume"], 1)

    def test_ended_and_paid_out_programs_are_not_live(self):
        rows = [prog("KXD-26SEP12-T1", NOW - timedelta(hours=20),
                     NOW - timedelta(hours=2)),
                prog("KXD-26SEP12-T2", NOW - timedelta(hours=20),
                     NOW + timedelta(hours=2), paid=True)]
        events, _ = np.roll_up_events(rows, NOW)
        rec = events["KXD-26SEP12"]
        self.assertEqual(rec["live_tickers"], set())
        self.assertIn("ended", np.fmt_window(rec, NOW))

    def test_pagination_follows_the_cursor(self):
        rows = [prog(f"KXE-26SEP20-T{i}", NOW, NOW + timedelta(days=1))
                for i in range(5)]
        client = FakeClient(rows, page_size=2)
        got = np.fetch_programs_raw(client)
        self.assertEqual(len(got), 5)
        self.assertEqual(sum(1 for c in client.calls
                             if c[0] == "/incentive_programs"), 3)

    def test_live_feed_read_failure_propagates(self):
        """A half-paged feed emailed as the truth is worse than a late email:
        the caller's retry loop must see the error."""
        class Broken:
            def get(self, path, params=None):
                raise RuntimeError("502")
        with self.assertRaises(RuntimeError):
            np.fetch_programs_raw(Broken())

    def test_optional_status_failure_is_tolerated(self):
        """--include-ended must never cost the whole email."""
        rows = [prog("KXE-26SEP20-T1", NOW, NOW + timedelta(days=1))]

        class OnlyActive(FakeClient):
            def get(self, path, params=None):
                if (params or {}).get("status") not in (None, "active"):
                    raise RuntimeError("unsupported status")
                return FakeClient.get(self, path, params)

        got = np.fetch_programs_raw(OnlyActive(rows), ("active", "settled"))
        self.assertEqual(len(got), 1)

    def test_duplicate_rows_across_statuses_are_deduped(self):
        row = prog("KXE-26SEP20-T1", NOW, NOW + timedelta(days=1))

        class Both(FakeClient):
            def get(self, path, params=None):
                return {"incentive_programs": [row], "next_cursor": None}

        got = np.fetch_programs_raw(Both([row]), ("active", "settled"))
        self.assertEqual(len(got), 1)


# ---------------------------------------------------------------------------
# What counts as NEW
# ---------------------------------------------------------------------------

class NewDetection(unittest.TestCase):
    def setUp(self):
        clear_files()

    def test_first_run_reports_only_in_window_starts(self):
        rows = [prog("KXOLD-26SEP20-T1", NOW - timedelta(days=6),
                     NOW + timedelta(days=4), reward=1000000),
                prog("KXNEW-26SEP20-T1", NOW - timedelta(hours=3),
                     NOW + timedelta(days=2), reward=2000000)]
        text, _html, subject, events, seen_next, _c = run_report(rows)
        self.assertIn("NEW-26SEP20", text)
        self.assertNotIn("OLD-26SEP20", text.split("Feed now")[0])
        self.assertIn("1 event,", subject)
        # both are recorded, so neither can be "new" again tomorrow
        self.assertEqual(set(seen_next["events"]), set(events))

    def test_program_roll_on_a_known_event_is_not_new(self):
        """The case start_date alone gets wrong: yesterday's period ended, a
        fresh one opened this morning, and the event has been paying for
        weeks. It is not new; it must not appear."""
        write_seen({"version": 1,
                    "watermark": _iso(NOW - timedelta(days=1)),
                    "events": {"KXROLL-26SEP20": {
                        "first_seen": _iso(NOW - timedelta(days=14)),
                        "start": _iso(NOW - timedelta(days=14)),
                        "last_seen": _iso(NOW - timedelta(days=1)),
                        "series": "KXROLL"}},
                    "series": {"KXROLL": {
                        "first_seen": _iso(NOW - timedelta(days=14)),
                        "last_seen": _iso(NOW - timedelta(days=1))}}})
        rows = [prog("KXROLL-26SEP20-T1", NOW - timedelta(hours=4),
                     NOW + timedelta(days=1))]
        text, _html, subject, _events, _seen, _c = run_report(rows)
        self.assertIn("No new incentive-reward events", text)
        self.assertIn("0 events", subject)

    def test_genuinely_new_event_on_a_known_series_is_reported(self):
        write_seen({"version": 1,
                    "watermark": _iso(NOW - timedelta(days=1)),
                    "events": {"KXROLL-26SEP20": {
                        "first_seen": _iso(NOW - timedelta(days=14)),
                        "start": _iso(NOW - timedelta(days=14)),
                        "last_seen": _iso(NOW - timedelta(days=1)),
                        "series": "KXROLL"}},
                    "series": {"KXROLL": {
                        "first_seen": _iso(NOW - timedelta(days=14)),
                        "last_seen": _iso(NOW - timedelta(days=1))}}})
        rows = [prog("KXROLL-26SEP20-T1", NOW - timedelta(days=14),
                     NOW + timedelta(days=1)),
                prog("KXROLL-26SEP27-T1", NOW - timedelta(hours=2),
                     NOW + timedelta(days=7), reward=3000000)]
        text, _html, _subject, _events, _seen, _c = run_report(rows)
        self.assertIn("ROLL-26SEP27", text)
        head = text.split("Feed now")[0]
        self.assertNotIn("ROLL-26SEP20", head)

    def test_unknown_event_that_started_before_the_window_is_a_late_arrival(self):
        write_seen({"version": 1,
                    "watermark": _iso(NOW - timedelta(hours=24)),
                    "events": {"KXKNOWN-26SEP20": {
                        "first_seen": _iso(NOW - timedelta(days=3)),
                        "start": _iso(NOW - timedelta(days=3)),
                        "last_seen": _iso(NOW - timedelta(hours=24)),
                        "series": "KXKNOWN"}},
                    "series": {}})
        rows = [prog("KXKNOWN-26SEP20-T1", NOW - timedelta(days=3),
                     NOW + timedelta(days=3)),
                prog("KXLATE-26SEP20-T1", NOW - timedelta(days=3),
                     NOW + timedelta(days=3), reward=4000000)]
        text, _html, subject, _events, _seen, _c = run_report(rows)
        self.assertIn("0 events", subject)
        self.assertIn("LATE ARRIVALS", text)
        self.assertIn("LATE-26SEP20", text)

    def test_new_series_is_called_out(self):
        write_seen({"version": 1,
                    "watermark": _iso(NOW - timedelta(hours=24)),
                    "events": {"KXKNOWN-26SEP20": {
                        "first_seen": _iso(NOW - timedelta(days=3)),
                        "start": _iso(NOW - timedelta(days=3)),
                        "last_seen": _iso(NOW - timedelta(hours=24)),
                        "series": "KXKNOWN"}},
                    "series": {"KXKNOWN": {
                        "first_seen": _iso(NOW - timedelta(days=3)),
                        "last_seen": _iso(NOW - timedelta(hours=24))}}})
        rows = [prog("KXAVGTKDFW-26SEP20-T1", NOW - timedelta(hours=5),
                     NOW + timedelta(days=7), reward=5000000)]
        text, _html, _subject, _events, _seen, _c = run_report(rows)
        self.assertIn("NEW SERIES: KXAVGTKDFW", text)

    def test_relit_series_is_called_out(self):
        """KXTEMPMIAH 2026-08-15: a family Kalshi had gone dark on comes back.
        The event is new, the SERIES is not — and the relight is the signal."""
        write_seen({"version": 1,
                    "watermark": _iso(NOW - timedelta(hours=24)),
                    "events": {},
                    "series": {"KXTEMPMIAH": {
                        "first_seen": _iso(NOW - timedelta(days=60)),
                        "last_seen": _iso(NOW - timedelta(days=16))}}})
        rows = [prog("KXTEMPMIAH-26SEP1307-T80", NOW - timedelta(minutes=40),
                     NOW + timedelta(minutes=20), reward=800000)]
        text, _html, _subject, _events, _seen, _c = run_report(rows)
        self.assertIn("RELIT SERIES: KXTEMPMIAH", text)
        self.assertIn("dark 16d", text)

    def test_empty_feed_raises_so_the_caller_retries(self):
        with self.assertRaises(RuntimeError):
            run_report([])


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------

class Window(unittest.TestCase):
    def test_no_watermark_uses_the_default_lookback(self):
        start, why = np.window_start_for({}, NOW)
        self.assertEqual(start, NOW - timedelta(hours=np.LOOKBACK_HOURS))
        self.assertIn("no previous email", why)

    def test_watermark_is_the_window_start(self):
        wm = NOW - timedelta(hours=26)
        start, why = np.window_start_for({"watermark": _iso(wm)}, NOW)
        self.assertEqual(start, wm)
        self.assertIn("since the last email", why)

    def test_a_long_outage_is_capped(self):
        wm = NOW - timedelta(days=30)
        start, why = np.window_start_for({"watermark": _iso(wm)}, NOW)
        self.assertEqual(start, NOW - timedelta(hours=np.MAX_LOOKBACK_HOURS))
        self.assertIn("capped", why)

    def test_future_watermark_falls_back(self):
        wm = NOW + timedelta(days=2)
        start, _why = np.window_start_for({"watermark": _iso(wm)}, NOW)
        self.assertEqual(start, NOW - timedelta(hours=np.LOOKBACK_HOURS))

    def test_since_override(self):
        start, why = np.window_start_for({"watermark": _iso(NOW)}, NOW,
                                         since_hours=72)
        self.assertEqual(start, NOW - timedelta(hours=72))
        self.assertIn("72h", why)

    def test_a_failed_send_widens_the_next_window(self):
        """A send that fails writes no watermark, so the next day's window
        still reaches back to the last email Jack actually got and yesterday's
        event is reported then instead of falling in a hole."""
        clear_files()
        write_seen({"version": 1, "watermark": _iso(NOW - timedelta(hours=24)),
                    "feed_programs": 1, "events": {}, "series": {}})
        rows = [prog("KXMISS-26SEP20-T1", NOW - timedelta(hours=3),
                     NOW + timedelta(days=3), reward=1000000)]
        text, _h, _s, _e, _seen, _c = run_report(rows)
        self.assertIn("MISS-26SEP20", text)
        # main() writes the seen-file only after a successful send, so the
        # watermark on disk is still yesterday's
        text2, _h2, _s2, _e2, _seen2, _c2 = run_report(
            rows, now=NOW + timedelta(hours=24))
        self.assertIn("MISS-26SEP20", text2)
        self.assertIn("48.0h", text2)          # window widened, nothing lost


class FeedHealth(unittest.TestCase):
    def setUp(self):
        clear_files()

    def test_collapsed_feed_warns_and_holds_the_watermark(self):
        old_wm = _iso(NOW - timedelta(days=1))
        write_seen({"version": 1, "watermark": old_wm, "feed_programs": 4000,
                    "events": {}, "series": {}})
        rows = [prog("KXF-26SEP20-T1", NOW - timedelta(hours=2),
                     NOW + timedelta(days=1))]
        text, _html, _subject, _events, seen_next, _c = run_report(rows)
        self.assertIn("FEED SHRANK", text)
        self.assertEqual(imm.parse_iso_utc(seen_next["watermark"]),
                         imm.parse_iso_utc(old_wm))
        self.assertFalse(seen_next["feed_ok"])

    def test_healthy_feed_advances_the_watermark(self):
        write_seen({"version": 1, "watermark": _iso(NOW - timedelta(days=1)),
                    "feed_programs": 2, "events": {}, "series": {}})
        rows = [prog("KXF-26SEP20-T1", NOW - timedelta(hours=2),
                     NOW + timedelta(days=1)),
                prog("KXF-26SEP20-T2", NOW - timedelta(hours=2),
                     NOW + timedelta(days=1))]
        _t, _h, _s, _e, seen_next, _c = run_report(rows)
        self.assertEqual(seen_next["watermark"], NOW.isoformat())
        self.assertTrue(seen_next["feed_ok"])

    def test_stale_seen_entries_are_pruned(self):
        old = _iso(NOW - timedelta(days=np.KEEP_DAYS + 5))
        seen = {"version": 1, "watermark": _iso(NOW - timedelta(days=1)),
                "events": {"KXGONE-25JAN01": {"first_seen": old, "start": old,
                                              "last_seen": old,
                                              "series": "KXGONE"}},
                "series": {"KXGONE": {"first_seen": old, "last_seen": old}}}
        events = {}
        out = np.next_seen(seen, events, NOW, True)
        self.assertNotIn("KXGONE-25JAN01", out["events"])
        self.assertNotIn("KXGONE", out["series"])

    def test_seen_entries_keep_first_seen_and_nothing_else(self):
        """The file holds four months of a feed that lists thousands of events
        a day, so an entry is two timestamps — and first_seen must survive a
        re-record or every event would look new again."""
        first = _iso(NOW - timedelta(days=3))
        seen = {"version": 1, "watermark": _iso(NOW - timedelta(days=1)),
                "events": {"KXA-26SEP20": {"first_seen": first,
                                           "last_seen": _iso(NOW - timedelta(days=1))}},
                "series": {}}
        rows = [prog("KXA-26SEP20-T1", NOW - timedelta(days=3),
                     NOW + timedelta(days=1))]
        events, _ = np.roll_up_events(rows, NOW)
        out = np.next_seen(seen, events, NOW, True)
        self.assertEqual(out["events"]["KXA-26SEP20"],
                         {"first_seen": first, "last_seen": NOW.isoformat()})

    def test_corrupt_seen_entries_do_not_raise(self):
        seen = {"version": 1, "watermark": _iso(NOW - timedelta(days=1)),
                "events": {"KXA-26SEP20": "not a dict"},
                "series": {"KXA": 17}}
        rows = [prog("KXA-26SEP20-T1", NOW - timedelta(hours=2),
                     NOW + timedelta(days=1))]
        events, _ = np.roll_up_events(rows, NOW)
        out = np.next_seen(seen, events, NOW, True)
        self.assertEqual(out["events"]["KXA-26SEP20"]["first_seen"],
                         NOW.isoformat())

    def test_unreadable_seen_file_is_treated_as_a_first_run(self):
        clear_files()
        with open(np.SEEN_PATH, "w", encoding="utf-8") as f:
            f.write("{not json")
        rows = [prog("KXA-26SEP20-T1", NOW - timedelta(hours=2),
                     NOW + timedelta(days=1))]
        text, _h, _s, _e, _seen, _c = run_report(rows)
        self.assertIn("A-26SEP20", text)


# ---------------------------------------------------------------------------
# The BOT column
# ---------------------------------------------------------------------------

class BotColumn(unittest.TestCase):
    def _rec(self, event="KXZ-26SEP20", tickers=("KXZ-26SEP20-T1",),
             start=None):
        return {"event": event, "series": imm.series_of(event + "-T1"),
                "tickers": set(tickers), "live_tickers": set(tickers),
                "pool_day": 1.0, "pool_total": 1.0,
                "start": start or (NOW - timedelta(hours=2)),
                "end": NOW + timedelta(days=1), "target": 1000.0,
                "dfs": {0.5}, "n_programs": len(tickers)}

    def test_quoting_count(self):
        rec = self._rec(tickers=("KXZ-26SEP20-T1", "KXZ-26SEP20-T2"))
        out = np.bot_status(rec, {"KXZ-26SEP20-T1"}, imm.EventStartResolver(), NOW)
        self.assertEqual(out, "quoting 1/2")

    def test_not_allowlisted(self):
        rec = self._rec()
        with mock.patch.object(imm.IncentiveMarketMaker, "_allowed",
                               return_value=False), \
             mock.patch.object(imm.IncentiveMarketMaker, "_blocked",
                               return_value=False):
            self.assertEqual(
                np.bot_status(rec, set(), imm.EventStartResolver(), NOW),
                "not allowlisted")

    def test_blocked_by_config(self):
        rec = self._rec()
        with mock.patch.object(imm.IncentiveMarketMaker, "_allowed",
                               return_value=False), \
             mock.patch.object(imm.IncentiveMarketMaker, "_blocked",
                               return_value=True):
            self.assertEqual(
                np.bot_status(rec, set(), imm.EventStartResolver(), NOW),
                "blocked (config)")

    def test_unearnable_program_starts_after_the_midnight_cutoff(self):
        """The KXTEMPMIAH class: the whole reward period lies after the bot's
        midnight-ET fallback cutoff, so not a cent of it is earnable."""
        rec = self._rec(event="KXZ-26SEP12",
                        tickers=("KXZ-26SEP12-T1",),
                        start=datetime(2026, 9, 12, 14, 0, tzinfo=timezone.utc))
        out = np.bot_status(rec, set(), imm.EventStartResolver(), NOW)
        self.assertIn("UNEARNABLE", out)

    def test_cutoff_passed(self):
        rec = self._rec(event="KXZ-26SEP12", tickers=("KXZ-26SEP12-T1",),
                        start=datetime(2026, 9, 11, 12, 0, tzinfo=timezone.utc))
        out = np.bot_status(rec, set(), imm.EventStartResolver(), NOW)
        self.assertIn("cutoff passed", out)

    def test_close_anchored_series_is_not_flagged(self):
        """Hourly weather/AQI overrides are governed by close_time; the ticker
        date says nothing, so the feed cannot judge them (same carve-out as
        imm_feed_audit)."""
        rec = self._rec(event="KXTEMPMIAH-26SEP12",
                        tickers=("KXTEMPMIAH-26SEP12-T80",),
                        start=datetime(2026, 9, 12, 14, 0, tzinfo=timezone.utc))
        self.assertEqual(np.cutoff_flag(rec, imm.EventStartResolver(), NOW), "")

    def test_an_election_day_program_is_a_stand_down_not_unearnable(self):
        """Mirror of imm_feed_audit (2026-10-27): the verified voting day is
        the cutoff -- Israel's, 00:00 Jerusalem = 22:00Z 10/26 -- so a program
        Kalshi funds on it reads "cutoff passed", never UNEARNABLE."""
        rec = self._rec(event="KXISRAELTURNOUT-26OCT27",
                        tickers=("KXISRAELTURNOUT-26OCT27-70",),
                        start=datetime(2026, 10, 27, 4, 47, tzinfo=timezone.utc))
        res = imm.EventStartResolver()
        self.assertEqual(np.cutoff_flag(
            rec, res, datetime(2026, 10, 27, 10, 46, tzinfo=timezone.utc)),
            "cutoff passed")
        self.assertEqual(np.cutoff_flag(
            rec, res, datetime(2026, 10, 26, 21, 0, tzinfo=timezone.utc)), "")


class FarCpi(unittest.TestCase):
    """12/10: the gap scan's far-CPI fix (6552282, review R-261209-05) in the BOT cell. A
    far KXCPI / KXECONSTATCPI market the fair file does not price right now (the release
    stand-aside, a stale file, a month not priced yet) answers "blocked", so a new far CPI
    event the bot quotes read "blocked (config)", under Jack's 11/11 CPI stop."""

    REL = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)         # the 12/10 CPI release
    IN_WINDOW = datetime(2026, 12, 10, 11, 30, tzinfo=timezone.utc)   # 06:30 ET: inside its stand-aside
    OUT = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
    EV, T = "KXCPI-27MAY", ("KXCPI-27MAY-T0.3", "KXCPI-27MAY-T0.4")
    CLOSE = "2027-06-10T12:29:00Z"                                     # releases 2027-06-10: 90+ days out
    PAUSED = {"pause": REL.timestamp(), "why": "release stand-aside"}
    WHY = {"pause": None, "why": "fair file 120 min old"}
    NO_FAIR = "far CPI: no fair (fair file 120 min old)"

    def setUp(self):
        clear_files()
        for p in (mock.patch.dict(imm._cpi_far_state, {"mtime": 1.0, "markets": {}, "events": {}}),
                  mock.patch.object(imm, "CPI_FAR_SERIES", ("KXCPI", "KXECONSTATCPI")),
                  mock.patch.object(np.gaps, "FAR_CPI", True)):
            p.start()
            self.addCleanup(p.stop)

    def rec(self, tickers=None, series="KXCPI", event=None):
        tickers = tickers or self.T
        return {"event": event or self.EV, "series": series, "tickers": set(tickers),
                "live_tickers": set(tickers), "pool_day": 20.0, "pool_total": 600.0,
                "start": self.OUT - timedelta(hours=3), "end": self.OUT + timedelta(days=30),
                "target": 1000.0, "dfs": {0.5}, "n_programs": len(tickers)}

    def details(self, tickers=None, close=None, status="active"):
        return {t: {"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "status": status,
                    "close_time": close or self.CLOSE} for t in (tickers or self.T)}

    def cell(self, now, fair, rec=None, details=None):
        return np.far_cpi_cell(rec or self.rec(), self.details() if details is None else details,
                               imm.EventStartResolver(), now, fair)

    def test_a_far_event_reads_its_fair_not_the_cpi_stop(self):
        for t in self.T:                                   # what the cell stands on: the bot blocks it
            self.assertTrue(imm.IncentiveMarketMaker._blocked(t))
        self.assertEqual(self.cell(self.OUT, self.WHY), self.NO_FAIR)
        self.assertEqual(self.cell(self.IN_WINDOW, self.PAUSED), np.gaps.FAR_CPI_PAUSED)
        res = imm.EventStartResolver()
        far = lambda r: np.far_cpi_cell(r, self.details(), res, self.OUT, self.WHY)   # noqa: E731
        self.assertEqual(np.bot_status(self.rec(), set(), res, self.OUT, far_cpi=far), self.NO_FAIR)
        self.assertEqual(np.bot_status(self.rec(), set(), res, self.OUT), "blocked (config)")   # no reader
        for lab in (np.gaps.FAR_CPI_PAUSED, self.NO_FAIR):   # bot-eligible in the headline, not "blocked"
            self.assertFalse(lab.startswith(("not allowlisted", "blocked")))

    def test_headline_pce_reads_its_own_reason(self):
        """KXPCEHEADYOY (2026-12-27): blocked until priced, on the far CPI path"""
        ev, tickers = "KXPCEHEADYOY-28JAN27", ("KXPCEHEADYOY-28JAN27-B2.2", "KXPCEHEADYOY-28JAN27-T4.0")
        fair = dict(self.PAUSED, pce={"pause": None, "why": "no PCE trend"})
        with mock.patch.object(imm, "CPI_FAR_SERIES", ("KXCPI", "KXECONSTATCPI", imm.PCE_FAR_SERIES)):
            for t in tickers:
                self.assertTrue(imm.IncentiveMarketMaker._blocked(t))
            rec = self.rec(tickers, imm.PCE_FAR_SERIES, ev)
            det = self.details(tickers, "2028-01-27T13:29:00Z")
            self.assertEqual(self.cell(self.OUT, fair, rec, det), "far PCE: no fair (no PCE trend)")
            held = dict(fair, pce={"pause": self.REL.timestamp(), "why": "x"})
            self.assertEqual(self.cell(self.OUT, held, rec, det), np.gaps.FAR_PCE_PAUSED)

    def test_the_block_stands(self):
        # inside the bot's 90-day line (KXCPI-27JAN releases 2027-02-11): Jack's CPI stop is the rule
        near = ("KXCPI-27JAN-T0.2",)
        self.assertIsNone(self.cell(self.OUT, self.WHY, self.rec(near, event="KXCPI-27JAN"),
                                    self.details(near, "2027-02-11T13:29:00Z")))
        # a market the read missed, or no longer open
        self.assertIsNone(self.cell(self.OUT, self.WHY, details={self.T[0]: self.details()[self.T[0]]}))
        self.assertIsNone(self.cell(self.OUT, self.WHY, details=self.details(status="closed")))
        with mock.patch.object(imm, "ENS_SKIP_MARKETS", frozenset({self.T[1]})):
            self.assertIsNone(self.cell(self.OUT, self.WHY))           # another block holds one market
        core = ("KXCPICOREYOY-27MAY-T3.0",)                            # not a far-CPI series
        self.assertIsNone(self.cell(self.OUT, self.WHY, self.rec(core, "KXCPICOREYOY", "KXCPICOREYOY-27MAY"),
                                    self.details(core)))
        with mock.patch.object(np.gaps, "FAR_CPI", False):             # the kill switch, IMM_GAPS_FAR_CPI=0
            self.assertIsNone(self.cell(self.OUT, self.WHY))

    class _Client(FakeClient):
        markets: dict = {}

        def get_markets(self, tickers="", limit=0):
            self.calls.append(("get_markets", tickers))
            return {"markets": [self.markets[t] for t in tickers.split(",") if t in self.markets]}

    def test_the_reader_reads_only_when_asked_and_never_raises(self):
        c = self._Client([])
        c.markets = self.details()
        res = imm.EventStartResolver()
        with mock.patch.object(np.gaps, "far_cpi_fair_state", return_value=self.WHY) as st:
            far = np.far_cpi_reader(c, res, self.OUT)
            self.assertEqual(np.bot_status(self.rec(), {self.T[0]}, res, self.OUT, far_cpi=far), "quoting 1/2")
            self.assertEqual((c.calls, st.call_count), ([], 0))            # a quoting event asks nothing
            for _ in range(2):
                self.assertEqual(np.bot_status(self.rec(), set(), res, self.OUT, far_cpi=far), self.NO_FAIR)
            self.assertEqual((len(c.calls), st.call_count), (2, 1))        # its markets each time, the file once
        with mock.patch.object(np.gaps, "far_cpi_fair_state", side_effect=RuntimeError("boom")):
            self.assertEqual(np.bot_status(self.rec(), set(), res, self.OUT,
                                           far_cpi=np.far_cpi_reader(c, res, self.OUT)), "blocked (config)")

    def test_the_email(self):
        rows = [prog(t, NOW - timedelta(hours=2), NOW + timedelta(days=30)) for t in self.T]
        c = self._Client(rows)
        c.markets = self.details()
        with mock.patch.object(imm, "build_client", return_value=c), \
                mock.patch.object(np.gaps, "far_cpi_fair_state", return_value=self.PAUSED):
            text, html, _subject, events, _seen = np.build_report(NOW)
        self.assertEqual(events[self.EV]["bot"], np.gaps.FAR_CPI_PAUSED)
        self.assertIn("bot-eligible: 1 event(s)", text)
        self.assertIn(np.gaps.FAR_CPI_PAUSED, html)
        text.encode("ascii")

    def test_the_dashboards_new_launch_rows(self):
        # the dashboard's programs read (imm_dashboard.fetch_programs) takes the same cell, so
        # its new-launch flags no longer file a far CPI launch as a standing decision
        rows = [prog(t, NOW - timedelta(hours=2), NOW + timedelta(days=30)) for t in self.T]
        c = self._Client(rows)
        c.markets = self.details()
        cache = tempfile.mkdtemp(prefix="imm_newprog_dash_")
        self.addCleanup(__import__("shutil").rmtree, cache, True)
        with mock.patch.object(imm, "build_client", return_value=c), \
                mock.patch.object(np.dash, "CACHE_DIR", cache), \
                mock.patch.object(np.gaps, "far_cpi_fair_state", return_value=self.WHY):
            out = np.dash.fetch_programs(np.gaps, imm, NOW)
        self.assertEqual(out[self.EV]["bot"], self.NO_FAIR)
        self.assertFalse(np.dash._deliberate({"bot": out[self.EV]["bot"]}))
        self.assertTrue(np.dash._deliberate({"bot": "blocked (config)"}))


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

class Rendering(unittest.TestCase):
    def setUp(self):
        clear_files()

    def test_total_row_covers_every_new_event_even_when_rows_are_capped(self):
        rows = []
        for i, reward in enumerate((3000000, 2000000, 1000000)):
            rows.append(prog(f"KXR{i}-26SEP20-T1", NOW - timedelta(hours=2),
                             NOW + timedelta(days=1), reward=reward))
        with mock.patch.object(np, "MAX_ROWS", 2):
            text, html, _s, _e, _seen, _c = run_report(rows)
        # $300 + $200 + $100 over a ~1.08d window -> the TOTAL must be all 3
        self.assertIn("and 1 smaller event(s)", text)
        # the full table, past the top table (which has its own TOTAL)
        text = text.split("PROGRAM WINDOW (ET)", 1)[1]
        html = html.split("PROGRAM WINDOW (ET)", 1)[1]
        total_line = [ln for ln in text.splitlines() if ln.startswith("TOTAL")][0]
        self.assertIn("600.00", total_line)          # pool$ across all three
        self.assertIn("R0-26SEP20", html)
        self.assertNotIn("R2-26SEP20", html.split("TOTAL")[0])

    def test_html_and_text_agree_on_the_headline_numbers(self):
        rows = [prog("KXS-26SEP20-T1", NOW - timedelta(hours=2),
                     NOW + timedelta(days=1), reward=1000000)]
        text, html, subject, _e, _seen, _c = run_report(rows)
        self.assertIn("1 new event", text)
        self.assertIn("1 new event", html)
        self.assertIn("$100.00 of new pool", text)
        self.assertIn("1 event,", subject)

    def test_event_title_is_used_for_the_what_column(self):
        rows = [prog("KXWHAT-26SEP20-T1", NOW - timedelta(hours=2),
                     NOW + timedelta(days=1))]
        client = FakeClient(rows, titles={"KXWHAT-26SEP20": "Will it snow?"})
        with mock.patch.object(imm, "build_client", return_value=client):
            text, _html, _s, _e, _seen = np.build_report(NOW)
        self.assertIn("Will it snow?", text)

    def test_non_standard_discount_factor_is_flagged(self):
        """0.5^(ticks behind best) is the whole ladder's premise."""
        row = prog("KXDF-26SEP20-T1", NOW - timedelta(hours=2),
                   NOW + timedelta(days=1))
        row["discount_factor_bps"] = 7500
        text, _html, _s, _e, _seen, _c = run_report([row])
        self.assertIn("NON-STANDARD discount factor", text)
        self.assertIn("0.75", text)

    def test_et_stamp_is_portable(self):
        """%-m/%-I are glibc-only and the live box is Windows."""
        self.assertEqual(np._et(datetime(2026, 9, 13, 0, 11, tzinfo=timezone.utc)),
                         "9/12 8:11pm")
        self.assertEqual(np._et(datetime(2026, 9, 13, 16, 5, tzinfo=timezone.utc)),
                         "9/13 12:05pm")

    def test_body_is_ascii(self):
        """The email's OWN chrome stays ASCII — the plain-text part also goes
        to SMS gateways. (A Kalshi event title may not be; MIMEText falls back
        to utf-8 for those, which is fine.)"""
        rows = [prog("KXT-26SEP20-T1", NOW - timedelta(hours=2),
                     NOW + timedelta(days=1))]
        text, _html, _s, _e, _seen, _c = run_report(rows)
        text.encode("ascii")


# ---------------------------------------------------------------------------
# The top table: quoted fraction and the bot's own estimates
# ---------------------------------------------------------------------------

def write_state(selected):
    with open(np.STATE_PATH, "w", encoding="utf-8") as f:
        json.dump({"selected_tickers": sorted(selected)}, f)


def write_snapshot(rows, ts=NOW - timedelta(minutes=40)):
    """One hourly selection_snapshot block: every row at one ts."""
    path = os.path.join(imm.STATUS_DIR, f"selection_snapshot_{ts:%Y-%m-%d}.jsonl")
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({"ts": ts.isoformat(), "decision": "selected",
                                **r}) + "\n")


def snap(ticker, est_day, proj, decision="selected"):
    return {"ticker": ticker, "est_dollars_per_day": est_day,
            "projected_total": proj, "decision": decision}


def guard(kind, ts, ticker=None, g=None, **kw):
    """One guard_skips row, written as incentive_mm._flush_guard_skips does
    (ts, kind, ticker first; one UTC-day file)."""
    row = {"ts": ts.isoformat(), "kind": kind}
    if kind != "cycle":
        row.update({"ticker": ticker, "prev": None, "guard": g, "inputs": {}})
    row.update(kw)
    path = os.path.join(imm.STATUS_DIR, f"guard_skips_{ts:%Y-%m-%d}.jsonl")
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


class TopTable(unittest.TestCase):
    """Jack 2026-10-25: "show a table at the top, of new events in the past
    day, which are quoting, what fraction of the markets within an event are
    quoted, and estimated earnings"."""

    def setUp(self):
        clear_files()

    def tearDown(self):
        clear_files()

    def _rows(self):
        start, end = NOW - timedelta(hours=2), NOW + timedelta(days=1)
        return [prog("KXQ-26SEP20-T1", start, end, reward=100000),
                prog("KXQ-26SEP20-T2", start, end, reward=100000),
                prog("KXQ-26SEP20-T3", start, end, reward=100000),
                # the biggest pool, not quoted: first in the full table only
                prog("KXN-26SEP20-T1", start, end, reward=5000000)]

    def _line(self, text, start):
        return [ln for ln in text.splitlines() if ln.startswith(start)][0]

    def test_estimate_sums_the_quoted_markets_only(self):
        rec = {"tickers": {"KXQ-26SEP20-T1", "KXQ-26SEP20-T2", "KXQ-26SEP20-T3"}}
        est = {t: snap(t, d, p) for t, d, p in (("KXQ-26SEP20-T1", 2.5, 4.0),
                                                 ("KXQ-26SEP20-T2", 1.5, 3.0),
                                                 ("KXQ-26SEP20-T3", 9.0, 9.0))}
        out = np.quote_summary(rec, {"KXQ-26SEP20-T1", "KXQ-26SEP20-T2"}, est)
        self.assertEqual(out, {"n_quoted": 2, "est_day": 4.0, "est_total": 7.0,
                               "est_missing": 0, "n_ever": 2, "est_earned": 0.0,
                               "last_quoted": None, "n_held": 0, "held_guards": []})

    def test_table_is_at_the_top_with_quoting_events_first(self):
        write_state({"KXQ-26SEP20-T1", "KXQ-26SEP20-T2"})
        write_snapshot([snap("KXQ-26SEP20-T1", 2.5, 4.0),
                        snap("KXQ-26SEP20-T2", 1.5, 3.0),
                        snap("KXQ-26SEP20-T3", 9.0, 9.0, "zero_yield")])   # not quoted
        text, html, _s, _e, _seen, _c = run_report(self._rows())
        self.assertLess(text.index("QUOTING AND ESTIMATED EARNINGS"),
                        text.index("of new pool"))          # above the headline
        top = text.split("QUOTING AND ESTIMATED EARNINGS", 1)[1]
        # pool $30; quoted 40 min at $4/day between them: $0.11 earned so far
        for cell in (" 30 ", "2/3 67%", "0.11", "4.00", "7.00", "yes"):
            self.assertIn(cell, self._line(top, "Q-26SEP20"))
        for cell in (" 500 ", "0/1 0%"):
            self.assertIn(cell, self._line(top, "N-26SEP20"))
        self.assertLess(top.index("Q-26SEP20"), top.index("N-26SEP20"))
        for cell in ("2 new events", " 530 ", "2/4 50%", "0.11", "4.00", "7.00",
                     "1 quoting"):
            self.assertIn(cell, self._line(top, "TOTAL"))
        self.assertIn("9/13 6:50am ET selection snapshot", text)
        self.assertLess(html.index("Quoting and estimated earnings"),
                        html.index("PROGRAM WINDOW (ET)"))
        text.encode("ascii")

    def test_quoted_market_newer_than_the_snapshot_marks_the_sum(self):
        write_state({"KXQ-26SEP20-T1", "KXQ-26SEP20-T2"})
        write_snapshot([snap("KXQ-26SEP20-T1", 2.5, 4.0)])
        text, *_rest = run_report(self._rows())
        line = self._line(text, "Q-26SEP20")
        self.assertIn("2.50+", line)
        self.assertIn("4.00+", line)
        self.assertIn("newer than the snapshot", text)

    def test_no_snapshot_says_so_and_the_email_still_builds(self):
        write_state({"KXQ-26SEP20-T1"})
        text, *_rest = run_report(self._rows())
        self.assertIn("no selection snapshot found", text)
        line = self._line(text, "Q-26SEP20")
        self.assertIn("1/3 33%", line)
        self.assertIn("n/a", line)

    def test_stale_snapshot_is_flagged(self):
        write_state({"KXQ-26SEP20-T1"})
        write_snapshot([snap("KXQ-26SEP20-T1", 2.5, 4.0)],
                       ts=NOW - timedelta(hours=5))
        text, *_rest = run_report(self._rows())
        self.assertIn("STALE, 5h old", text)

    def test_an_event_quoted_earlier_shows_its_history(self):
        """Jack 2026-10-26: "why isn't earthquake and high / low temp shown as
        quoting? If they were quoted previously should show that, and the est
        earned amount and fraction of markets quoted"."""
        write_state(set())                                   # nothing quoted now
        write_snapshot([snap("KXQ-26SEP20-T1", 2.4, 1.0),
                        snap("KXQ-26SEP20-T2", 1.0, 1.0, "zero_yield")],
                       ts=NOW - timedelta(hours=3))
        write_snapshot([snap("KXQ-26SEP20-T1", 0.0, 0.0, "cutoff"),
                        snap("KXQ-26SEP20-T2", 0.0, 0.0, "cutoff")],
                       ts=NOW - timedelta(hours=2))
        text, html, *_rest = run_report(self._rows())
        top = text.split("QUOTING AND ESTIMATED EARNINGS", 1)[1]
        line = self._line(top, "Q-26SEP20")
        # T1 quoted 1 h at $2.40/day, to the 5:30am ET block that cut it off
        for cell in ("1/3 33%", "0.10", "earlier, to 9/13 5:30am"):
            self.assertIn(cell, line)
        self.assertLess(top.index("Q-26SEP20"), top.index("N-26SEP20"))
        self.assertIn("0 quoting, 1 earlier", self._line(top, "TOTAL"))
        self.assertIn("quoted earlier, not now: 1 event(s), est earned $0.10", text)
        self.assertIn("quoted earlier 1/3", text)            # the full table's BOT cell
        self.assertIn("earlier, to 9/13 5:30am", html)

    def test_an_outage_caps_a_quoted_stretch(self):
        # selected 6 h ago, next block 5 h later: the bot was down, so the rate
        # counts for HIST_GAP_HOURS, not the whole gap
        hist = None
        write_snapshot([snap("KXQ-26SEP20-T1", 2.4, 1.0)], ts=NOW - timedelta(hours=6))
        write_snapshot([snap("KXQ-26SEP20-T1", 0.0, 0.0, "cutoff")],
                       ts=NOW - timedelta(hours=1))
        rec = {"tickers": {"KXQ-26SEP20-T1"}}
        hist = np.load_quote_history([rec], NOW - timedelta(hours=24), NOW)
        ever, earned, last = hist["KXQ-26SEP20-T1"]
        self.assertTrue(ever)
        self.assertAlmostEqual(earned, 2.4 * 2 / 24)
        self.assertEqual(last, NOW - timedelta(hours=4))
        # a block before the window does not count
        hist = np.load_quote_history([rec], NOW - timedelta(hours=5), NOW)
        self.assertEqual(hist["KXQ-26SEP20-T1"][:2], (False, 0.0))

    def test_every_new_event_is_listed_past_the_full_tables_cap(self):
        """Jack 2026-10-25: "Show full list in table" -- the top table is not
        capped, even where the full table below is."""
        write_state({"KXQ-26SEP20-T1"})
        write_snapshot([snap("KXQ-26SEP20-T1", 2.5, 4.0)])
        with mock.patch.object(np, "MAX_ROWS", 1):
            text, html, *_rest = run_report(self._rows())
        top = text.split("QUOTING AND ESTIMATED EARNINGS", 1)[1].split(
            "of new pool", 1)[0]
        self.assertIn("Q-26SEP20", top)
        self.assertIn("N-26SEP20", top)
        self.assertIn("and 1 smaller event(s)", text)     # the full table's cap
        total = self._line(top, "TOTAL")
        self.assertIn("2 new events", total)
        self.assertIn("1/4 25%", total)
        top_html = html.split("PROGRAM WINDOW (ET)", 1)[0]
        self.assertIn("Q-26SEP20", top_html)
        self.assertIn("N-26SEP20", top_html)


class GateHolds(unittest.TestCase):
    """Jack 2026-11-13: "daily new incentive program said
    KXLOWTPERIOD-26NOV15PVD, KXLOWTPERIOD-26NOV15BOS are quoted but they
    arent" -- selected from their listing while the low-temp fair gate held
    every strike. A market a gate holds is not quoting, now or in the
    history."""

    T1, T2, T3 = "KXQ-26SEP20-T1", "KXQ-26SEP20-T2", "KXQ-26SEP20-T3"

    def setUp(self):
        clear_files()

    def tearDown(self):
        clear_files()

    def _rows(self):
        return TopTable._rows(self)

    def _holds(self, since=NOW - timedelta(hours=24)):
        return np.load_guard_holds({self.T1, self.T2, self.T3}, since, NOW)

    def test_replay_enter_clear_and_a_guard_change(self):
        h = NOW - timedelta(hours=5)
        guard("enter", h, self.T1, "lowt_fair")
        guard("enter", h + timedelta(hours=1), self.T1, "move_breaker", prev="lowt_fair")
        guard("clear", h + timedelta(hours=2), self.T1, None, prev="move_breaker")
        guard("enter", h + timedelta(hours=3), self.T2, "lowt_fair")
        guard("enter", h, "KXOTHER-26SEP20-T1", "lowt_fair")           # not asked for
        guard("enter", NOW + timedelta(minutes=5), self.T3, "lowt_fair")  # after now
        holds = self._holds()
        self.assertEqual(holds[self.T1], [[h, h + timedelta(hours=2), "move_breaker"]])
        self.assertEqual(holds[self.T2], [[h + timedelta(hours=3), None, "lowt_fair"]])
        self.assertNotIn(self.T3, holds)
        self.assertNotIn("KXOTHER-26SEP20-T1", holds)
        self.assertEqual(np.held_now(holds, {self.T1, self.T2}), {self.T2: "lowt_fair"})
        self.assertEqual(np.held_now(holds, {self.T1}), {})            # not selected

    def test_the_hourly_snapshot_restates_the_holds_across_a_restart(self):
        h = NOW - timedelta(hours=5)
        guard("enter", h, self.T1, "lowt_fair")
        guard("enter", h, self.T2, "lowt_fair")
        # restart: the new process logs nothing for T1 (no longer held) but
        # its first cycle snapshots T2 and a hold that predates this file
        s = h + timedelta(hours=1)
        guard("snapshot", s, self.T2, "lowt_fair")
        guard("snapshot", s, self.T3, "rain_fair")
        guard("cycle", s, n_managed=10, counts={"lowt_fair": 1, "rain_fair": 1})
        holds = self._holds()
        self.assertEqual(holds[self.T1], [[h, s, "lowt_fair"]])
        self.assertEqual(holds[self.T2], [[h, None, "lowt_fair"]])
        self.assertEqual(holds[self.T3], [[s, None, "rain_fair"]])

    def test_no_guard_log_leaves_selection_alone(self):
        self.assertEqual(self._holds(), {})

    def test_bot_cell(self):
        rec = BotColumn._rec(self, tickers=(self.T1, self.T2))
        res = imm.EventStartResolver()
        held = {self.T1: "lowt_fair", self.T2: "lowt_fair"}
        self.assertEqual(np.bot_status(rec, set(), res, NOW, held),
                         "selected, gate holds 2/2 (lowt_fair)")
        self.assertEqual(np.bot_status(rec, {self.T2}, res, NOW, {self.T1: "move_breaker"}),
                         "quoting 1/2, gate holds 1 (move_breaker)")

    def test_held_time_is_not_quoted_time(self):
        write_snapshot([snap(self.T1, 2.4, 1.0), snap(self.T2, 2.4, 1.0)],
                       ts=NOW - timedelta(hours=3))
        write_snapshot([snap(self.T1, 0.0, 0.0, "cutoff"),
                        snap(self.T2, 0.0, 0.0, "cutoff")],
                       ts=NOW - timedelta(hours=2))
        # T1 held the whole hour; T2 for its first half
        guard("enter", NOW - timedelta(hours=4), self.T1, "lowt_fair")
        guard("enter", NOW - timedelta(hours=3), self.T2, "lowt_fair")
        guard("clear", NOW - timedelta(hours=2, minutes=30), self.T2, None)
        holds = self._holds()
        hist = np.load_quote_history([{"tickers": {self.T1, self.T2}}],
                                     NOW - timedelta(hours=24), NOW, holds)
        self.assertEqual(hist[self.T1], (False, 0.0, None))
        ever, earned, last = hist[self.T2]
        self.assertTrue(ever)
        self.assertAlmostEqual(earned, 2.4 * 0.5 / 24)
        self.assertEqual(last, NOW - timedelta(hours=2))

    def test_the_email_names_the_gate_instead_of_quoting(self):
        write_state({self.T1, self.T2})
        write_snapshot([snap(self.T1, 2.5, 4.0), snap(self.T2, 1.5, 3.0)])
        for t in (self.T1, self.T2):
            guard("enter", NOW - timedelta(hours=1, minutes=50), t, "lowt_fair")
        text, html, *_rest = run_report(self._rows())
        self.assertIn("already quoting: 0 event(s)", text)
        self.assertIn("selected but a gate holds every quote: 1 event(s), "
                      "$27.69/day (lowt_fair)", text)          # $30 over 26h
        top = text.split("QUOTING AND ESTIMATED EARNINGS", 1)[1]
        line = TopTable._line(self, top, "Q-26SEP20")
        for cell in ("0/3 0%", "selected, gate holds 2/3 (lowt_fair)"):
            self.assertIn(cell, line)
        self.assertNotIn("4.00", line)                     # no estimate while dark
        self.assertIn("0 quoting, 1 gate-held", TopTable._line(self, top, "TOTAL"))
        self.assertIn("selected, gate holds 2/3 (lowt_fair)", html)
        text.encode("ascii")

    def test_one_held_market_leaves_the_rest_quoting(self):
        write_state({self.T1, self.T2})
        write_snapshot([snap(self.T1, 2.5, 4.0), snap(self.T2, 1.5, 3.0)])
        guard("enter", NOW - timedelta(hours=1, minutes=50), self.T1, "move_breaker")
        text, html, *_rest = run_report(self._rows())
        self.assertIn("already quoting: 1 event(s)", text)
        line = TopTable._line(self, text.split("QUOTING AND ESTIMATED EARNINGS", 1)[1],
                              "Q-26SEP20")
        for cell in ("1/3 33%", "1.50", "3.00", "yes"):
            self.assertIn(cell, line)
        # the full table's BOT cell (clipped to 22 in the text fallback)
        self.assertIn("quoting 1/3, gate holds 1 (move_breaker)", html)


# ---------------------------------------------------------------------------
# main(): markers, state writes, dry runs
# ---------------------------------------------------------------------------

class FakeAlerter:
    sent = []
    ok = True

    def __init__(self, tag, live=True):
        self.enabled = True

    def send_message(self, body, subject="", html=None):
        FakeAlerter.sent.append((subject, body, html))
        return FakeAlerter.ok


class MainFlow(unittest.TestCase):
    def setUp(self):
        clear_files()
        FakeAlerter.sent = []
        FakeAlerter.ok = True
        rows = [prog("KXM-26SEP20-T1", datetime.now(timezone.utc) - timedelta(hours=2),
                     datetime.now(timezone.utc) + timedelta(days=1))]
        self.client = FakeClient(rows)

    def _run(self, argv):
        with mock.patch.object(imm, "build_client", return_value=self.client), \
             mock.patch.object(imm, "Alerter", FakeAlerter):
            return np.main(argv)

    def _marker(self):
        today_ct = datetime.now(timezone.utc).astimezone(imm.CT).date()
        return os.path.join(imm.STATUS_DIR,
                            f"imm_new_programs_sent_{today_ct}.marker")

    def test_scheduled_run_sends_writes_marker_and_state(self):
        self.assertEqual(self._run([]), 0)
        self.assertEqual(len(FakeAlerter.sent), 1)
        self.assertTrue(os.path.exists(self._marker()))
        self.assertIn("KXM-26SEP20", json.load(open(np.SEEN_PATH))["events"])

    def test_marker_makes_a_second_run_a_no_op(self):
        self._run([])
        FakeAlerter.sent = []
        self.assertEqual(self._run([]), 0)
        self.assertEqual(FakeAlerter.sent, [])

    def test_test_flag_sends_without_writing_the_marker(self):
        self.assertEqual(self._run(["--test"]), 0)
        self.assertEqual(len(FakeAlerter.sent), 1)
        self.assertFalse(os.path.exists(self._marker()))
        # a --test email is still one Jack saw: the watermark moves
        self.assertTrue(os.path.exists(np.SEEN_PATH))

    def test_dry_run_sends_nothing_and_writes_nothing(self):
        self.assertEqual(self._run(["--dry"]), 0)
        self.assertEqual(FakeAlerter.sent, [])
        self.assertFalse(os.path.exists(np.SEEN_PATH))
        self.assertFalse(os.path.exists(self._marker()))

    def test_unwritable_marker_does_not_fail_a_delivered_email(self):
        real_open = open

        def fake_open(path, *a, **kw):
            if str(path).endswith(".marker"):
                raise OSError("read-only")
            return real_open(path, *a, **kw)

        with mock.patch("builtins.open", fake_open):
            rc = self._run([])
        self.assertEqual(rc, 0)
        self.assertEqual(len(FakeAlerter.sent), 1)

    def test_failed_send_writes_no_state(self):
        FakeAlerter.ok = False
        with mock.patch.object(np.time, "sleep", lambda *_a: None):
            rc = self._run(["--test"])
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(np.SEEN_PATH))
        self.assertFalse(os.path.exists(self._marker()))


if __name__ == "__main__":
    unittest.main()
