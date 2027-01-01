"""Tests for risk_daemon.py (R2, the shadow risk daemon).

Run only as `python -m unittest test_risk_daemon` (never bare discovery). Every read here is a
synthetic IMM folder and a fake Kalshi getter in temporary folders; nothing reads or writes
the live run-logs, no Kalshi key is loaded and nothing goes on the network. ParserParityTests
imports incentive_mm (inside the sandbox) to compare the copied parsers with the bot's."""
import ast
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# every test module installs the sandbox (test_imm_test_sandbox, rule of 12/03)
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()

import risk_daemon as D  # noqa: E402
import risk_limit_basis as RLB  # noqa: E402

CT = ZoneInfo("America/Chicago")
ET = ZoneInfo("America/New_York")
# Kalshi's published schedule as GET /exchange/schedule served it on 2026-10-22 (test_incentive_mm's
# _SCHEDULE): open around the clock but Thursday 03:00-05:00 ET
SCHEDULE = {"schedule": {"maintenance_windows": [], "standard_hours": [dict(
    start_time="2024-12-01T00:00:00Z", end_time="2200-12-01T00:00:00Z",
    thursday=[{"close_time": "03:00", "open_time": "00:00"},
              {"close_time": "00:00", "open_time": "05:00"}],
    **{d: [{"close_time": "00:00", "open_time": "00:00"}]
       for d in ("monday", "tuesday", "wednesday", "friday", "saturday", "sunday")})]}}
# 2026-12-09 12:00 CT (13:00 ET, 18:00Z): seven hours after the 5am-CT roll
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=CT).timestamp()

PARITY_TICKERS = [
    "KXHOUSERACE-AZ06-28-D", "KXHOUSERACE-IN04-28-R", "KXHOUSERACE-AZ06-28-X", "KXPRESSTATE-MO-28-R",
    "KXPRESSTATE-CO-28-D", "KXSENATERACE-GA-26-R", "KXGOVRACE-AZ-26-D", "CONTROLH-2028-R",
    "CONTROLS-2026-D", "KXPRESPARTY-2028-DEM", "CONTROLH-28-R", "KXSENATESEATSD-29-51",
    "KXSENATESEATSR-29-49", "KXHOUSESEATSD-27-218", "KXDSENATESEATS-29-A56", "KXDSENATESEATS-29-B45",
    "KXDSENATESEATS-29-E45", "KXRHOUSESEATS-27-A220", "KXCPIPARTYCOMBO-30MAR-DEM-GE4.0",
    "KXSPXPARTYCOMBO-29JAN-REP-T5000", "KXCPIPARTYCOMBO-28MAR-D-X", "KXDPRESPRIMARY-28AL-WMOO",
    "KXPRESSTATEPERSON-WI-28-JOSS", "KXPRESSTATEPERSON-XX-28-JOSS", "KXPRESSTATEPERSON-WI-28",
    "KXRPRESPRIMARY-28SC-RDES", "KXDPRESDELEGATE-28-AOC", "KXPRESNOMD-28-WMOO", "KXPRESNOMR-28-JVAN",
    "KXPRESPERSON-28-JVAN", "KXDPRESPRIMARY-28AK-MKEL", "KXDPRESPRIMARY-28AL-YES",
    "KXDPRESPRIMARY-28ZZ-WMOO", "KXDPRESPRIMARY-28VA-JT4L", "KXDPRESPRIMARY-28VA-JO",
    "KXPRECIPDAYSWEEKDAYS-01DEC26-01JUN27-SEA", "KXPRECIPNIGHTSWEEKENDS-01DEC26-01JUN27-SEA",
    "KXRAINNYCM-26DEC-4", "KXRAINLAXM-26DEC-T1", "KXRAIN-26OCT01", "KXRAINDNYC-261031",
    "KXRAINDAUS-14FEB27", "KXRAINWKND-26DEC05", "KXRAINCHRISTMAS-25DEC26", "KXRAINSNYC-03OCT26-04OCT26",
    "KXRAINNAPAM-01DEC26-31DEC26", "KXRAINONT-27FEB27-27FEB27", "KXRAINDPARIS-261212",
    "KXDENSNOWM-26DEC-T5", "KXNYCSNOWM-27JAN-2", "KXSNOWNYE-31DEC26", "KXSNOWCHRISTMAS-25DEC26",
    "KXSNOWTHANKSGIVING-26NOV26", "KXSNOWDAYS-26DEC-T3", "KXTSNOWFALLBIGSKYM-26DEC-T50",
    "KXDENSNOWMB-26DEC-T5", "KXBTCEVENT-04FEB270915-T4750000", "KXGOLDEVENT-26NOV1517-T390000",
    # one underlying's ladder (und:<NAME>, 2026-12-12) and its near misses
    "KXETHEVENT-18NOV261430-T200000", "KXHYPEEVENT-04FEB270915-T6700", "KXEURUSDEVENT-03DEC260930-T11075",
    "KXUSDMXNEVENT-27JAN271500-T201500", "KXINXEVENT-30DEC261415-T780000", "KXBTCEVENT-04FEB270915",
    "KXBTCEVENT-04FEB270915-B4750000", "KXBTCD-26DEC1117-T47000",
    # the Treasury yield ladders (in the bot's FX_EVENT_SERIES since 12/17)
    "KX2YRRATEEVENT-14JAN270845-T440", "KX5YRRATEEVENT-28DEC261315-T435",
    "KX10YRRATEEVENT-12JAN271315-T485", "KX30YRRATEEVENT-13JAN271315-T525",
    "KXUSDARSCCL-26DEC30-T1775", "KXUSDARSCCL-27JAN29",      # the peso's CCL (12/19)
    "KXUSDBRLH-28DEC260830-5P6477", "KXUSDBRLH-28DEC260830-5P", "KXUSDBRLH-28DEC260830",     # the real (12/26)
    "KXFRENCHPRES-27-FBAY", "", "X", "KXFOO-BAR",
    # the home group (2026-12-12): hand-named Zillow cities, GT and LT; no index; no strike
    "KXSEAHOME-31DEC26-GT870000", "KXLAHOME-30JUN27-LT1000000", "KXEXUSHOME-27JAN12-T400000",
    "KXSEAHOME-31DEC26", "KXSEAHOME-31DEC26-T870000", "KXMLBHOMERUN-26-X",
]


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def place(t, oid, ticker, side, px, n, event=None, exp=None, eb=None, ea=None):
    return {"ts": iso(t), "kind": "place", "order_id": oid, "ticker": ticker,
            "event_ticker": event or ticker.rsplit("-", 1)[0], "book_side": side, "price_cents": px,
            "count": n, "yes_price_exact": None, "expiration_ts": exp if exp is not None else int(t + 1800),
            "ext_bid": eb, "ext_ask": ea, "client_order_id": "imm-test-" + oid}


def ev(t, kind, oid, **kw):
    return {"ts": iso(t), "kind": kind, "order_id": oid, **kw}


def fill(t, fid, oid, ticker, side, px, n, taker=False):
    return {"ts": int(t), "fill_id": fid, "order_id": oid, "ticker": ticker, "count": float(n),
            "yes_price_cents": float(px), "is_taker": taker, "our_book_side": side}


class Box:
    """A synthetic IMM status folder and a risk folder, with a settable clock."""

    def __init__(self, now=NOW):
        self.root = tempfile.mkdtemp(prefix="rd_test_")
        self.imm = os.path.join(self.root, "incentive-mm")
        self.risk = os.path.join(self.root, "risk")
        os.makedirs(self.imm)
        self.now = now
        self.sent = []                                   # the emails a daemon of this box sent
        self.send_rc = 0
        self.heartbeat(now - 10)
        self.state({}, {})
        self.corr({})

    def send(self, subject, body, html):
        self.sent.append((subject, body, html))
        return self.send_rc, ("ok" if self.send_rc == 0 else "SMTP down")

    def close(self):
        shutil.rmtree(self.root, True)

    def _w(self, name, obj):
        with open(os.path.join(self.imm, name), "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def heartbeat(self, t):
        self._w("status_incentive_mm.json", {"bot": "incentive_mm", "mode": "LIVE",
                                             "updated_at": datetime.fromtimestamp(t, timezone.utc)
                                             .strftime("%Y-%m-%dT%H:%M:%SZ")})

    def state(self, pos, avg, anchor=None, day=None, key_id="bot-key-id"):
        # the order of a live imm_state.json: lists and id maps before the members read
        self._w("imm_state.json", {"account_key_id": key_id, "known_tickers": ["A-B"],
                                   "seen_fill_ids": {"f": 1}, "own_pos": pos, "own_avg": avg,
                                   "halt_day_key": day or "", "account_value_day_start": anchor or 0.0})

    def corr(self, groups, t=None):
        self._w("corr_groups.json", {"generated_at": iso(t if t is not None else self.now), "mode": "on",
                                     "kinds": {k: {"shock_c": s, "cap": c} for k, (s, c) in D.CORR_KINDS.items()},
                                     "group_caps": {}, "groups": groups})

    def sink(self, kind, rows, t=None):
        day = datetime.fromtimestamp(t if t is not None else self.now, timezone.utc).date().isoformat()
        with open(os.path.join(self.imm, f"{kind}_{day}.jsonl"), "a", encoding="utf-8", newline="\n") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    def daemon(self, getter=None, key="none"):
        return D.Daemon(self.imm, self.risk, getter=getter, key_status=key,
                        clock=lambda: self.now, sleep=lambda s: None, sender=self.send)


class FakeKalshi:
    """A Kalshi getter: canned JSON by path; paths in `fail` raise like a failed read."""

    def __init__(self):
        self.calls = []
        self.fail = set()
        self.resp = {
            "/portfolio/balance": {"balance_dollars": "10000.00", "portfolio_value": 10000000},
            "/portfolio/deposits": {"deposits": []},
            "/portfolio/withdrawals": {"withdrawals": []},
            "/portfolio/orders": {"orders": []},
            "/portfolio/fills": {"fills": []},
            "/portfolio/positions": {"market_positions": []},
            "/exchange/status": {"trading_active": True, "exchange_active": True},
            "/exchange/schedule": SCHEDULE,
        }

    def __call__(self, path, params):
        self.calls.append((path, dict(params)))
        if path in self.fail or "*" in self.fail:
            raise RuntimeError("HTTP 503 Service Unavailable")
        return json.loads(json.dumps(self.resp[path]))


def k_order(ticker, side, yes_c, n, coid="imm-x-1", oid=None):
    return {"order_id": oid or f"o-{ticker}-{side}-{yes_c}", "ticker": ticker, "book_side": side,
            "price_dollars": f"{yes_c / 100.0:.4f}", "remaining_count_fp": f"{n:.2f}",
            "client_order_id": coid, "status": "resting"}


# ---------------------------------------------------------------------------------------
class ClosureParityTests(unittest.TestCase):
    """risk_daemon.published_closure is incentive_mm's, copied (the daemon imports no bot module)."""

    def test_the_copy_matches_the_bot_over_a_week(self):
        import incentive_mm as imm          # inside the sandbox (installed at this module's import)
        sch = json.loads(json.dumps(SCHEDULE))
        sch["schedule"]["maintenance_windows"] = [{"start_datetime": "2026-12-12T15:00:00Z",
                                                   "end_datetime": "2026-12-12T16:30:00Z"}]
        t0 = datetime(2026, 12, 7, 0, 0, tzinfo=ET).timestamp()
        closed = 0
        for i in range(7 * 48):
            ts = t0 + i * 1800 + 60
            self.assertEqual(D.published_closure(sch, ts), imm.published_closure(sch, ts), i)
            closed += D.published_closure(sch, ts) is not None
        self.assertEqual(closed, 4 + 3)                     # Thursday 03:00-05:00, the Saturday window
        for bad in ({}, {"schedule": {"standard_hours": [{"start_time": "x"}]}}, None):
            with self.assertRaises(ValueError):
                D.published_closure(bad, t0)


class ParserParityTests(unittest.TestCase):
    """The copied parsers against the bot's own, on the same tickers (the memo: 'the parser
    is copied and tested against the bot's on the same tickers')."""

    @classmethod
    def setUpClass(cls):
        import incentive_mm as imm          # inside the sandbox (installed at this module's import)
        cls.imm = imm

    def setUp(self):
        self._wx = dict(D._WX)
        self.addCleanup(lambda: D._WX.update(self._wx))

    def test_cand_key_of_matches_the_bots(self):
        for t in PARITY_TICKERS:
            self.assertEqual(D.cand_key_of(t), self.imm.cand_key_of(t), t)

    def test_corr_groups_match_the_bots(self):
        n = 0
        for t in PARITY_TICKERS:
            self.assertEqual(D.corr_groups(t), self.imm.corr_groups(t), t)
            n += bool(D.corr_groups(t))
        self.assertGreaterEqual(n, 25)        # every branch is exercised, not only the empty one

    def test_ladder_series_lists_match_the_bots(self):
        """The und:<NAME> groups' series, whole: the daemon's FX_EVENT_SERIES is the bot's default
        and its crypto *EVENT pattern takes every coin the bot's does. The sample tickers above
        missed the bot's 12/17 yield ladders (KX2YRRATEEVENT...): the copy ran without them."""
        self.assertEqual(set(D.FX_EVENT_SERIES), set(self.imm.FX_EVENT_SERIES))
        for a in self.imm._CRYPTO_ASSETS:
            self.assertTrue(D._CRYPTO_EVENT_RE.match(f"KX{a}EVENT"), a)
        for s in sorted(D.FX_EVENT_SERIES):
            t = f"{s}-14JAN270845-T440"
            self.assertEqual(D.corr_groups(t), self.imm.corr_groups(t), t)
            self.assertEqual(D.corr_groups(t), ((f"und:{s[2:].removesuffix('EVENT')}", 1),), t)

    def test_kinds_and_caps_match_the_bots(self):
        self.assertEqual(D.CORR_KINDS, self.imm.CORR_KINDS)
        self.assertEqual(D.CORR_GROUP_CAPS, self.imm.CORR_GROUP_CAPS)
        for t in PARITY_TICKERS:
            for g, _s in D.corr_groups(t):
                self.assertEqual(D.corr_cap(g), self.imm.corr_cap(g), g)
                self.assertEqual(D.corr_dir_label(g, 1), self.imm.corr_dir_label(g, 1))
                self.assertEqual(D.corr_dir_label(g, -1), self.imm.corr_dir_label(g, -1))

    def test_corr_group_stress_matches_the_bots(self):
        rnd = random.Random(7)
        pos = {t: rnd.choice((-1, 1)) * rnd.randint(1, 5000) for t in PARITY_TICKERS if t}
        marks = {t: rnd.choice((0.0, 1.0, 3.0, 50.0, 97.0, 100.0, rnd.uniform(0, 100))) for t in pos}
        mine = D.corr_group_stress(pos, lambda t: marks[t])
        bots = self.imm.corr_group_stress(pos, lambda t: marks[t])
        self.assertEqual(set(mine), set(bots))
        self.assertTrue(mine)
        for g in mine:
            for k in ("up", "down", "net", "n"):
                self.assertAlmostEqual(mine[g][k], bots[g][k], places=6, msg=f"{g} {k}")

    def test_auto_enrolled_weather_series_match_the_bots(self):
        """A precip or snow-day series the fair writers discovered: the bot reads it from
        their files' "series" keys, and so does the daemon (load_wx_series)."""
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        with open(os.path.join(root, "precip_days_fair.json"), "w", encoding="utf-8") as fh:
            json.dump({"markets": {"X": {"series": "decoy"}}, "series": {"KXPRECIPNIGHTSWEEKENDS": {}}}, fh)
        with open(os.path.join(root, "snow_days_fair.json"), "w", encoding="utf-8") as fh:
            json.dump({"series": {"KXDENSNOWM": {}}}, fh)
        D._WX.update({"precip_auto": frozenset(), "snow_days_auto": frozenset(), "mtimes": {}})
        self.assertTrue(D.load_wx_series(root))
        self.assertEqual(D._WX["precip_auto"], frozenset({"KXPRECIPNIGHTSWEEKENDS"}))
        st_p, st_s = self.imm._precip_days_state, self.imm._snow_days_state
        old = (st_p["auto"], st_s["auto"])
        self.addCleanup(lambda: (st_p.__setitem__("auto", old[0]), st_s.__setitem__("auto", old[1])))
        st_p["auto"] = frozenset({"KXPRECIPNIGHTSWEEKENDS"})
        st_s["auto"] = frozenset({"KXDENSNOWM"})
        for t in ("KXPRECIPNIGHTSWEEKENDS-01DEC26-01JUN27-SEA", "KXDENSNOWM-26DEC-T5"):
            self.assertEqual(D.corr_groups(t), self.imm.corr_groups(t), t)
        self.assertEqual(D.corr_groups("KXPRECIPNIGHTSWEEKENDS-01DEC26-01JUN27-SEA"), (("precip:2026-12", 1),))
        self.assertEqual(D.corr_groups("KXDENSNOWM-26DEC-T5"), ())      # a snow-day count: no direction

    def test_auto_confirmed_zillow_series_match_the_bots(self):
        """A Zillow series the bot's refresher confirmed: the bot reads it from
        home_value_fair.json's "auto_series" list, and so does the daemon."""
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        with open(os.path.join(root, "home_value_fair.json"), "w", encoding="utf-8") as fh:
            json.dump({"auto_series": ["KXDENHOME", 7], "markets": {}}, fh)
        D._WX.update({"home_auto": frozenset(), "mtimes": {}})
        self.assertTrue(D.load_wx_series(root))
        self.assertEqual(D._WX["home_auto"], frozenset({"KXDENHOME"}))
        self.assertFalse(D.load_wx_series(root))           # unchanged: no reload
        st = self.imm._home_state
        old = st.get("auto")
        self.addCleanup(lambda: st.__setitem__("auto", old))
        st["auto"] = frozenset({"KXDENHOME"})
        t = "KXDENHOME-31DEC26-GT550000"
        self.assertEqual(D.corr_groups(t), self.imm.corr_groups(t))
        self.assertEqual(D.corr_groups(t), (("home:zillow", 1),))
        D._WX["home_auto"] = frozenset()
        st["auto"] = frozenset()
        self.assertEqual(D.corr_groups(t), ())
        self.assertEqual(self.imm.corr_groups(t), ())


# ---------------------------------------------------------------------------------------
def synthetic_events(seed=3, n=400, t0=NOW - 3 * 3600):
    """Order events and fills over three hours: places, amends, fills, cancels, expiries."""
    rnd = random.Random(seed)
    tickers = ["KXDPRESPRIMARY-28AL-WMOO", "KXDPRESPRIMARY-28AK-WMOO", "KXRPRESPRIMARY-28SC-RDES",
               "KXFRENCHPRES-27-FBAY", "KXRAINNYCM-26DEC-4", "CONTROLH-2028-R", "KXBTCEVENT-04FEB270915-T4750000"]
    orders, fills, live = [], [], []
    t = t0
    for i in range(n):
        t += rnd.uniform(1, 40)
        r = rnd.random()
        if r < 0.45 or not live:
            oid = f"o{i}"
            tk = rnd.choice(tickers)
            orders.append(place(t, oid, tk, rnd.choice(("bid", "ask")), rnd.randint(1, 99),
                                rnd.randint(1, 3000), exp=int(t + rnd.choice((600, 1800))),
                                eb=rnd.randint(1, 49), ea=rnd.randint(50, 99)))
            live.append((oid, tk))
        elif r < 0.65:
            oid, _tk = rnd.choice(live)
            orders.append(ev(t, "amend", oid, price_cents=rnd.randint(1, 99), count=rnd.randint(1, 3000)))
        elif r < 0.8:
            oid, tk = rnd.choice(live)
            fills.append(fill(t, f"f{i}", oid, tk, "bid", 40, rnd.randint(1, 500)))
        else:
            oid, _tk = live.pop(rnd.randrange(len(live)))
            orders.append(ev(t, rnd.choice(("cancel", "gone", "reject")), oid))
    return orders, fills, t


class BookParityTests(unittest.TestCase):
    """The daemon's book against risk_limit_basis's (fa283c6), on the same events."""

    def test_one_shot_and_incremental_reads_equal_the_basis_replay(self):
        orders, fills, t_end = synthetic_events()
        keys = D.make_keys()
        rows_o = [(D.ts_of(o["ts"]), o) for o in orders]
        rows_f = [(D.ts_of(f["ts"]), f) for f in fills]
        # the basis: its own replay loop, snapshotted once after the last event
        snap_t = t_end + 1.0
        res = RLB.replay(iter((t, 0, o) for t, o in rows_o), iter(sorted(((t, 1, f) for t, f in rows_f), key=lambda x: x[0])),
                         snap_t, snap_t + 1.0, 10.0, keys)
        # the daemon: all at once, and in three reads
        one = D.Book(keys)
        D.apply_rows(one, rows_o, rows_f, {}, __import__("collections").defaultdict(int))
        one.expire(snap_t)
        inc = D.Book(keys)
        cuts = [0, len(rows_o) // 3, 2 * len(rows_o) // 3, len(rows_o)]
        prev = -1.0
        for a, b in zip(cuts, cuts[1:]):
            hi = rows_o[b - 1][0]
            D.apply_rows(inc, rows_o[a:b], [x for x in rows_f if prev < x[0] <= hi], {},
                         __import__("collections").defaultdict(int))
            prev = hi
        D.apply_rows(inc, [], [x for x in rows_f if x[0] > prev], {}, __import__("collections").defaultdict(int))
        inc.expire(snap_t)
        for m in D.MEASURES:
            s1 = {k: round(v, 6) for k, v in one.sums[m].items()}
            s2 = {k: round(v, 6) for k, v in inc.sums[m].items()}
            self.assertEqual(s1, s2, m)
            top = max(s1.items(), key=lambda kv: kv[1]) if s1 else ("", 0.0)
            self.assertAlmostEqual(res["measures"][m]["max"], round(top[1], 2), places=2, msg=m)
            if s1:
                self.assertEqual(res["measures"][m]["max_key"], top[0], m)

    def test_the_book_classes_agree_event_for_event(self):
        orders, fills, t_end = synthetic_events(seed=11)
        keys = D.make_keys()
        a, b = D.Book(keys), RLB.Book(keys)
        rows_o = [(D.ts_of(o["ts"]), o) for o in orders]
        rows_f = [(D.ts_of(f["ts"]), f) for f in fills]
        D.apply_rows(a, rows_o, rows_f, {}, __import__("collections").defaultdict(int))
        D.apply_rows(b, rows_o, rows_f, {}, __import__("collections").defaultdict(int))
        for t in (t_end - 600, t_end, t_end + 1900):
            a.expire(t)
            b.expire(t)
            self.assertEqual(set(a.orders), set(b.orders))
            for m in D.MEASURES:
                self.assertEqual({k: round(v, 6) for k, v in a.sums[m].items()},
                                 {k: round(v, 6) for k, v in b.sums[m].items()})

    def test_state_round_trip_keeps_the_sums(self):
        orders, fills, t_end = synthetic_events(seed=5)
        keys = D.make_keys()
        a = D.Book(keys)
        D.apply_rows(a, [(D.ts_of(o["ts"]), o) for o in orders], [(D.ts_of(f["ts"]), f) for f in fills],
                     {}, __import__("collections").defaultdict(int))
        b = D.Book.from_state(json.loads(json.dumps(a.to_state())), keys)
        for m in D.MEASURES:
            self.assertEqual({k: round(v, 6) for k, v in a.sums[m].items()},
                             {k: round(v, 6) for k, v in b.sums[m].items()})
        b.expire(t_end + 1801)
        self.assertEqual(b.orders, {})

    def test_costs_and_keys(self):
        self.assertAlmostEqual(D.order_cost("bid", 30, 100), 30.0)
        self.assertAlmostEqual(D.order_cost("ask", 30, 100), 70.0)
        k = D.make_keys()
        self.assertEqual(k("KXDPRESPRIMARY-28AL-WMOO", "KXDPRESPRIMARY-28AL", "bid"),
                         {"event": ("KXDPRESPRIMARY-28AL",), "name": ("WMOO",),
                          "name@ser": ("KXDPRESPRIMARY:WMOO",), "group": ("person:2028:WMOO:up",)})
        self.assertNotIn("name", k("KXDPRESPRIMARY-28AL-WMOO", "KXDPRESPRIMARY-28AL", "ask"))
        self.assertEqual(k("KXFRENCHPRES-27-FBAY", "", "ask")["event"], ("KXFRENCHPRES-27",))


# ---------------------------------------------------------------------------------------
class SinkTailTests(unittest.TestCase):
    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.close)

    def _orders(self, t0, t1, step=2.0):
        rows, t, i = [], t0, 0
        while t < t1:
            rows.append(place(t, f"o{i}", "KXFOO-26DEC-T1", "bid", 40, 10, eb=39, ea=41))
            t += step
            i += 1
        return rows

    def test_cold_start_reads_only_the_window_found_by_seek(self):
        now = self.box.now
        rows = self._orders(now - 3 * 3600, now)        # ~5,400 lines, past the seek slack
        self.box.sink("orders", rows)
        p = os.path.join(self.box.imm, f"orders_{datetime.fromtimestamp(now, timezone.utc).date()}.jsonl")
        self.assertGreater(os.path.getsize(p), 4 * D.SEEK_SLACK)
        tail = D.SinkTail(self.box.imm, "orders", D.COLD_WINDOW_S, iso_ts=True)
        got, st, info = tail.read(None, now)
        want = [r for r in rows if D.ts_of(r["ts"]) >= now - D.COLD_WINDOW_S]
        self.assertTrue(info["cold"])
        self.assertEqual([o["order_id"] for _t, o in got], [r["order_id"] for r in want])
        self.assertLess(info["bytes"], os.path.getsize(p) / 2)    # the seek skipped the start
        self.assertEqual(st["offset"], os.path.getsize(p))

    def test_tail_takes_new_complete_lines_only(self):
        now = self.box.now
        self.box.sink("orders", self._orders(now - 600, now - 300))
        tail = D.SinkTail(self.box.imm, "orders", D.COLD_WINDOW_S, iso_ts=True)
        got, st, _ = tail.read(None, now)
        n0 = len(got)
        p = os.path.join(self.box.imm, f"orders_{datetime.fromtimestamp(now, timezone.utc).date()}.jsonl")
        with open(p, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(place(now - 5, "new1", "KXFOO-26DEC-T1", "bid", 40, 10)) + "\n")
            fh.write(json.dumps(place(now - 4, "new2", "KXFOO-26DEC-T1", "bid", 40, 10)) + "\n")
            fh.write(json.dumps(place(now - 3, "part", "KXFOO-26DEC-T1", "bid", 40, 10))[:40])
        got, st2, info = tail.read(st, now + 1)
        self.assertFalse(info["cold"])
        self.assertEqual([o["order_id"] for _t, o in got], ["new1", "new2"])
        with open(p, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(place(now - 3, "part", "KXFOO-26DEC-T1", "bid", 40, 10))[40:] + "\n")
        got, _st3, _ = tail.read(st2, now + 2)
        self.assertEqual([o["order_id"] for _t, o in got], ["part"])
        self.assertGreater(n0, 100)

    def test_the_utc_day_rolls_over_to_the_next_file(self):
        midnight = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc).timestamp()
        self.box.sink("orders", self._orders(midnight - 300, midnight - 60, step=30), t=midnight - 300)
        tail = D.SinkTail(self.box.imm, "orders", D.COLD_WINDOW_S, iso_ts=True)
        _got, st, _ = tail.read(None, midnight - 30)
        self.assertEqual(st["day"], "2026-12-09")
        self.box.sink("orders", [place(midnight - 20, "late", "KXFOO-26DEC-T1", "bid", 40, 10)], t=midnight - 20)
        self.box.sink("orders", [place(midnight + 20, "next", "KXFOO-26DEC-T1", "bid", 40, 10)], t=midnight + 20)
        got, st2, info = tail.read(st, midnight + 30)
        self.assertFalse(info["cold"])
        self.assertEqual([o["order_id"] for _t, o in got], ["late", "next"])
        self.assertEqual(st2["day"], "2026-12-10")

    def test_a_truncated_file_or_a_stale_offset_restarts_cold(self):
        now = self.box.now
        self.box.sink("orders", self._orders(now - 600, now))
        tail = D.SinkTail(self.box.imm, "orders", D.COLD_WINDOW_S, iso_ts=True)
        _got, st, _ = tail.read(None, now)
        _got, _st, info = tail.read(dict(st, offset=st["offset"] + 10_000), now + 5)
        self.assertTrue(info["cold"])
        _got, _st, info = tail.read(dict(st, at=now - D.COLD_GAP_S - 1), now)
        self.assertTrue(info["cold"])


# ---------------------------------------------------------------------------------------
class DaemonTests(unittest.TestCase):
    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.close)

    def _snapshot(self, folder):
        out = {}
        for dp, _dn, fns in os.walk(folder):
            for f in fns:
                p = os.path.join(dp, f)
                with open(p, "rb") as fh:
                    out[p] = fh.read()
        return out

    def test_a_dry_read_without_a_key_measures_from_the_sinks_and_writes_only_its_folder(self):
        b = self.box
        b.sink("orders", [place(b.now - 600, "a1", "KXDPRESPRIMARY-28AL-WMOO", "bid", 20, 1000, eb=19, ea=21),
                          place(b.now - 500, "a2", "KXFRENCHPRES-27-FBAY", "ask", 40, 500)])
        b.sink("fills", [fill(b.now - 120, "f1", "a1", "KXDPRESPRIMARY-28AL-WMOO", "bid", 20, 100)])
        before = self._snapshot(b.imm)
        d = b.daemon()
        line = D.run_once(d)
        self.assertEqual(self._snapshot(b.imm), before)          # the IMM's folder untouched
        self.assertEqual(sorted(os.listdir(b.risk)), ["shadow_2026-12-09.jsonl", "state_a.json"])
        with open(os.path.join(b.risk, "shadow_2026-12-09.jsonl"), encoding="utf-8") as fh:
            logged = [json.loads(x) for x in fh]
        self.assertEqual(len(logged), 1)
        lim = logged[0]["limits"]
        self.assertEqual(set(lim), set(D.LIMITS))
        for n in ("1_account_drop", "2_resting_ratio", "8_venue"):
            self.assertEqual(lim[n]["state"], "no_key", n)
        self.assertEqual(lim["3_fill_burst_5m"]["value"], 20.0)
        self.assertEqual(lim["4_dead_bot"]["orders_resting"], 2)
        self.assertEqual(lim["5_name_bids"]["key"], "WMOO")
        self.assertAlmostEqual(lim["5_name_bids"]["value"], 180.0)   # 900 left x 20c after the fill
        self.assertEqual(lim["6_event_resting"]["top_by_key"], [["KXFRENCHPRES-27", 300.0]])
        self.assertEqual(logged[0]["mode"], "warn")
        self.assertEqual(line["would"], [])
        for m in lim.values():
            self.assertFalse(any(k.startswith("_") for k in m))

    def test_a_trip_needs_two_consecutive_reads_at_least_30_s_apart(self):
        b = self.box
        b.sink("orders", [place(b.now - 60, "e1", "KXGOLDEVENT-26NOV1517-T390000", "bid", 50, 240000)])
        d = b.daemon()
        m = d.read()["limits"]["6_event_resting"]
        self.assertEqual((m["state"], m["key"], m["value"]), ("trip_pending", "KXGOLDEVENT-26NOV1517", 120000.0))
        self.assertIn("re-read to confirm", m["would"])
        b.now += 10
        self.assertEqual(d.read()["limits"]["6_event_resting"]["state"], "trip_pending")   # too soon
        b.now += 30
        line = d.read()
        m = line["limits"]["6_event_resting"]
        self.assertEqual(m["state"], "trip")
        self.assertEqual(m["would"], ["TRIP email: event KXGOLDEVENT-26NOV1517's resting orders over the trip line"])
        self.assertIn("6_event_resting: TRIP email: event KXGOLDEVENT-26NOV1517's resting orders over the trip line",
                      line["would"])
        # a read under the line breaks the run: the next breach starts over
        b.sink("orders", [ev(b.now + 1, "amend", "e1", price_cents=50, count=100)])
        b.now += 60
        self.assertEqual(d.read()["limits"]["6_event_resting"]["state"], "ok")
        b.sink("orders", [ev(b.now + 1, "amend", "e1", price_cents=50, count=240000)])
        b.now += 60
        self.assertEqual(d.read()["limits"]["6_event_resting"]["state"], "trip_pending")

    def test_a_trip_is_one_email_a_day_per_key_and_never_holds(self):
        # Jack 2026-12-11: "risk daemon shouldnt cancel everything automatically. just warnings"
        b = self.box
        b.sink("orders", [place(b.now - 60, "e1", "KXGOLDEVENT-26NOV1517-T390000", "bid", 50, 240000)])
        d = b.daemon()
        d.state["held"] = {"6_event_resting|X": {"limit": "6_event_resting", "key": "X", "action": "old",
                                                 "since": b.now - 99, "until": b.now + 99}}   # a 12/09-12/11 hold
        d.read()
        self.assertNotIn("held", d.state)                 # dropped: nothing to hold
        b.now += 40
        line = d.read()
        self.assertEqual(line["limits"]["6_event_resting"]["state"], "trip")
        self.assertNotIn("held", line)
        self.assertNotIn("ack", line)
        self.assertTrue(line["authority"].startswith("warnings only"))
        email = "6_event_resting: TRIP email: event KXGOLDEVENT-26NOV1517's resting orders over the trip line"
        self.assertEqual(line["would"], [email])
        # the book falls back under the line: nothing held, nothing more to say
        b.sink("orders", [ev(b.now + 1, "amend", "e1", price_cents=50, count=100)])
        b.now += 300
        line = d.read()
        self.assertEqual((line["limits"]["6_event_resting"]["state"], line["would"]), ("ok", []))
        # over the line again the same ET day: confirmed, but the email went today
        b.sink("orders", [ev(b.now + 1, "amend", "e1", price_cents=50, count=240000)])
        b.now += 60
        d.read()
        b.now += 40
        line = d.read()
        m = line["limits"]["6_event_resting"]
        self.assertEqual(m["state"], "trip")
        self.assertEqual(m["would"], ["TRIP email sent today: KXGOLDEVENT-26NOV1517"])
        self.assertEqual([w for w in line["would"] if w.startswith("6_")], [])
        # the next ET day: a fresh TRIP email
        b.now = datetime(2026, 12, 10, 12, 0, tzinfo=D.ET).timestamp()
        b.heartbeat(b.now - 5)
        b.sink("orders", [place(b.now - 60, "e2", "KXGOLDEVENT-26NOV1517-T390000", "bid", 50, 240000)])
        sent = d.read()["would"]
        b.now += 40
        sent += d.read()["would"]
        self.assertEqual(sent.count(email), 1)

    def test_every_limit_warns_and_none_cancels_or_halts(self):
        for name, lim in D.LIMITS.items():
            act = str(lim["action"]).lower()
            self.assertNotIn("cancel", act, name)
            self.assertNotIn("halt", act, name)
            self.assertIn("email", act, name)
        self.assertFalse(hasattr(D, "HOLDING"))
        self.assertFalse(hasattr(D, "ACK_MODE"))
        self.assertIn("never cancels, never HALTs", D.AUTHORITY)

    def test_the_french_presidency_has_its_own_lines(self):
        b = self.box
        b.sink("orders", [place(b.now - 60, "f1", "KXFRENCHPRES-27-FBAY", "bid", 50, 420000),   # $210k
                          place(b.now - 60, "g1", "KXGOLDEVENT-26NOV1517-T390000", "bid", 50, 160000)])  # $80k
        m = b.daemon().read()["limits"]["6_event_resting"]
        self.assertEqual(m["state"], "warn")
        self.assertEqual([x[0] for x in m["over"]], ["KXFRENCHPRES-27", "KXGOLDEVENT-26NOV1517"])
        self.assertIn("WARN email (first today): KXFRENCHPRES-27, KXGOLDEVENT-26NOV1517", m["would"])

    def test_a_raised_cap_ladder_event_is_judged_at_its_series_line(self):
        """Review R-261219-01 (Jack 2026-12-20: "do 1, 2, 7, 10"). 12/19: FX events rested
        $110k-$118k as Jack's caps set them and the general $100k line tripped all day."""
        b = self.box
        b.sink("orders", [place(b.now - 60, "x1", "KXEURUSDEVENT-03DEC260930-T11075", "bid", 50, 236000),  # $118k
                          place(b.now - 60, "y1", "KX10YRRATEEVENT-12JAN271315-T485", "bid", 50, 190000),  # $95k
                          place(b.now - 60, "g1", "KXGOLDEVENT-26NOV1517-T390000", "bid", 50, 100000)])   # $50k
        m = b.daemon().read()["limits"]["6_event_resting"]
        self.assertEqual((m["state"], m["over"]), ("ok", []))
        self.assertEqual(m["top_general"], [["KXGOLDEVENT-26NOV1517", 50000.0]])
        self.assertEqual(m["top_by_series"], [["KXEURUSDEVENT-03DEC260930", 118000.0],
                                              ["KX10YRRATEEVENT-12JAN271315", 95000.0]])
        self.assertEqual(m["by_series"]["lines"], [[200000.0, 250000.0]])
        self.assertEqual(len(m["by_series"]["series"]), 15)
        self.assertEqual((m["warn"], m["trip"]), (75000.0, 100000.0))      # the general line is unchanged

    def test_a_ladder_event_past_what_its_caps_allow_still_warns_and_trips(self):
        b = self.box
        b.sink("orders", [place(b.now - 60, "x1", "KXEURUSDEVENT-03DEC260930-T11075", "bid", 50, 420000)])  # $210k
        m = b.daemon().read()["limits"]["6_event_resting"]
        self.assertEqual((m["state"], [x[0] for x in m["over"]]), ("warn", ["KXEURUSDEVENT-03DEC260930"]))
        b.sink("orders", [place(b.now - 30, "x2", "KXEURUSDEVENT-03DEC260930-T11100", "bid", 50, 100000)])  # +$50k
        d = b.daemon()
        self.assertEqual(d.read()["limits"]["6_event_resting"]["state"], "trip_pending")
        b.now += 40
        m = d.read()["limits"]["6_event_resting"]
        self.assertEqual((m["state"], m["value"]), ("trip", 260000.0))
        self.assertEqual(m["would"], ["TRIP email: event KXEURUSDEVENT-03DEC260930's resting orders over the trip line"])

    def test_a_general_event_keeps_the_general_line_beside_the_ladders(self):
        b = self.box
        b.sink("orders", [place(b.now - 60, "x1", "KXEURUSDEVENT-03DEC260930-T11075", "bid", 50, 236000),  # $118k
                          place(b.now - 60, "g1", "KXGOLDEVENT-26NOV1517-T390000", "bid", 50, 160000)])   # $80k
        m = b.daemon().read()["limits"]["6_event_resting"]
        self.assertEqual((m["state"], [x[0] for x in m["over"]]), ("warn", ["KXGOLDEVENT-26NOV1517"]))

    def test_the_ladder_lines_are_one_switch_from_the_general_line(self):
        """RISK_DAEMON_LADDER_LINES=0 leaves by_series empty: the 15 series read at $75k / $100k."""
        b = self.box
        b.sink("orders", [place(b.now - 60, "x1", "KXEURUSDEVENT-03DEC260930-T11075", "bid", 50, 236000)])
        with unittest.mock.patch.dict(D.LIMITS["6_event_resting"], {"by_series": {}}):
            m = b.daemon().read()["limits"]["6_event_resting"]
            self.assertEqual((m["state"], m["key"]), ("trip_pending", "KXEURUSDEVENT-03DEC260930"))
            self.assertNotIn("by_series", m)
            self.assertNotIn("top_by_series", m)
            self.assertEqual(D.lines_for(D.LIMITS["6_event_resting"], "KXEURUSDEVENT-03DEC260930"),
                             (75000.0, 100000.0))

    def test_the_lines_each_key_is_judged_at(self):
        L = D.LIMITS["6_event_resting"]
        self.assertEqual(D.lines_for(L, "KXFRENCHPRES-27"), (200000.0, 250000.0))
        self.assertEqual(D.lines_for(L, "KXUSDCADEVENT-23DEC261100"), (200000.0, 250000.0))
        self.assertEqual(D.lines_for(L, "KXGOLDEVENT-26NOV1517"), (75000.0, 100000.0))
        self.assertEqual(D.lines_for(L, "KXEURUSD-26DEC2117"), (75000.0, 100000.0))     # not the event ladder
        self.assertEqual(D.lines_for(D.LIMITS["5_name_bids"], "WMOO"), (155000.0, 175000.0))

    def test_the_ladder_list_is_the_bots_own_raised_cap_list(self):
        """The list goes stale the day a cap is raised on a series it does not name (the 12/19
        mechanism): it must hold every series of the bot's MARKET_USD_CAP_SERIES default, and of
        the launcher's IMM_MARKET_USD_CAP_SERIES when it sets one."""
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "incentive_mm.py"), encoding="utf-8", errors="replace") as fh:
            src = fh.read()
        i = src.index('MARKET_USD_CAP_SERIES = _parse_series_usd(os.environ.get(')
        block = src[i:src.index("))", i)]
        bot = set(re.findall(r"(KX[A-Z0-9]+):\d+", block))
        self.assertGreaterEqual(len(bot), 15)
        self.assertEqual(bot - set(D.LADDER_CAP_SERIES), set())
        with open(os.path.join(here, "run_incentive_mm.ps1"), encoding="utf-8", errors="replace") as fh:
            env = re.findall(r"IMM_MARKET_USD_CAP_SERIES=([^&\"]*)", fh.read())
        for v in env:
            self.assertEqual(set(re.findall(r"(KX[A-Z0-9]+):\d+", v)) - set(D.LADDER_CAP_SERIES), set())
        self.assertEqual(set(D.LIMITS["6_event_resting"]["by_series"]), set(D.LADDER_CAP_SERIES))

    def test_a_warn_email_on_a_fresh_crossing_at_most_once_per_et_day_per_key(self):
        b = self.box
        b.sink("orders", [place(b.now - 60, "n1", "KXDPRESPRIMARY-28AL-WMOO", "bid", 50, 320000)])   # $160k
        d = b.daemon()
        self.assertIn("WARN email", d.read()["limits"]["5_name_bids"]["would"])
        b.now += 300
        line = d.read()
        self.assertEqual(line["limits"]["5_name_bids"]["state"], "warn")
        self.assertIsNone(line["limits"]["5_name_bids"]["would"])
        # the next ET day, still over (a new order, the first expired): no email day after day
        b.now = datetime(2026, 12, 10, 0, 5, tzinfo=ET).timestamp()
        b.heartbeat(b.now - 5)
        b.sink("orders", [place(b.now - 60, "n2", "KXDPRESPRIMARY-28AK-WMOO", "bid", 50, 320000)])
        line = d.read()
        self.assertEqual((line["limits"]["5_name_bids"]["state"], line["limits"]["5_name_bids"]["would"]),
                         ("warn", None))
        # back under for a read, then over again: a fresh crossing mails
        b.sink("orders", [ev(b.now + 1, "amend", "n2", price_cents=50, count=100)])
        b.now += 300
        self.assertEqual(d.read()["limits"]["5_name_bids"]["state"], "ok")
        b.sink("orders", [ev(b.now + 1, "amend", "n2", price_cents=50, count=320000)])
        b.now += 300
        self.assertIn("WARN email", d.read()["limits"]["5_name_bids"]["would"])
        # and again the same ET day: under, over -> not twice a day
        b.sink("orders", [ev(b.now + 1, "amend", "n2", price_cents=50, count=100)])
        b.now += 300
        d.read()
        b.sink("orders", [ev(b.now + 1, "amend", "n2", price_cents=50, count=320000)])
        b.now += 300
        self.assertIsNone(d.read()["limits"]["5_name_bids"]["would"])

    def test_one_lagging_balance_read_mails_nothing(self):
        """12/11 15:49:51 ET: a fill took $3,785 of cash and Kalshi's position value caught up
        only on the next read: limit 1 read 'down $2,072' once. It now mails nothing; a drop
        that holds for the next read mails once, with no duplicated 'since the 5am-CT roll'."""
        b = self.box
        b.now = datetime(2026, 12, 9, 5, 5, tzinfo=CT).timestamp()
        b.heartbeat(b.now - 5)
        k = FakeKalshi()
        d = b.daemon(getter=k, key="ok")
        self.assertEqual(D.run_once(d)["limits"]["1_account_drop"]["state"], "ok")   # $110,000 at the roll
        for cash, pv, want in (("7500.00", "100000", "warn"),     # cash -$2,500, the position value not yet
                               ("7500.00", "102500", "ok")):      # the next read: it caught up
            b.now += 300
            b.heartbeat(b.now - 5)
            k.resp["/portfolio/balance"] = {"balance_dollars": cash, "portfolio_value_dollars": pv}
            line = D.run_once(d)
            self.assertEqual(line["limits"]["1_account_drop"]["state"], want)
            self.assertIsNone(line["email"])
        self.assertEqual(b.sent, [])
        for _ in range(2):                                 # a real drop: over on two reads
            b.now += 300
            b.heartbeat(b.now - 5)
            k.resp["/portfolio/balance"] = {"balance_dollars": "7500.00", "portfolio_value_dollars": "100000"}
            line = D.run_once(d)
        self.assertEqual(len(b.sent), 1)
        self.assertEqual(b.sent[0][0], "RISK DAEMON WARN: 1. Account drop since the 5am-CT roll: down $2,500")
        b.now += 300
        b.heartbeat(b.now - 5)
        D.run_once(d)
        self.assertEqual(len(b.sent), 1)                   # still over: no second email

    def test_the_first_read_on_the_rule_counts_what_mailed_today_as_over(self):
        b = self.box
        b.sink("orders", [place(b.now - 60, "n1", "KXDPRESPRIMARY-28AL-WMOO", "bid", 50, 320000)])
        d = b.daemon()
        d.state["limits"] = {"5_name_bids": {"warned": {"WMOO": "2026-12-09"}}}    # an older state
        self.assertIsNone(d.read()["limits"]["5_name_bids"]["would"])

    def test_the_emails_one_per_read_with_its_page(self):
        b = self.box
        b.sink("orders", [place(b.now - 60, "e1", "KXGOLDEVENT-26NOV1517-T390000", "bid", 50, 240000)])
        d = b.daemon()
        line = D.run_once(d)                              # trip_pending: nothing new
        self.assertEqual((b.sent, line["email"]), ([], None))
        b.now += 40
        line = D.run_once(d)
        self.assertEqual(len(b.sent), 1)
        subj, body, html = b.sent[0]
        self.assertTrue(subj.startswith("RISK DAEMON TRIP: 6. Resting per event: KXGOLDEVENT-26NOV1517 $120,000"), subj)
        self.assertIn("warnings only: it never cancels or halts anything", body)
        self.assertIn("Lines: warn $75,000 / trip $100,000; KXFRENCHPRES-27: $200,000 / $250,000", body)
        self.assertIn("run-logs/risk/DISABLE", body)
        self.assertIn("<table", html)
        self.assertEqual((line["email"]["sent"], line["email"]["items"]), (True, 1))
        with open(os.path.join(b.risk, "shadow_2026-12-09.jsonl"), encoding="utf-8") as fh:
            self.assertEqual(json.loads(fh.readlines()[-1])["email"]["subject"], subj)
        b.now += 300                                       # still over: the trip mailed today
        self.assertIsNone(D.run_once(d)["email"])
        self.assertEqual(len(b.sent), 1)

    def test_a_failed_send_is_queued_and_retried_and_the_off_switch_drops(self):
        b = self.box
        b.send_rc = 1
        b.sink("orders", [place(b.now - 60, "n1", "KXDPRESPRIMARY-28AL-WMOO", "bid", 50, 320000)])
        d = b.daemon()
        line = D.run_once(d)
        self.assertEqual((line["email"]["sent"], line["email"]["queued"], line["email"]["why"]), (False, 1, "SMTP down"))
        b.send_rc = 0
        b.now += 300
        b.heartbeat(b.now - 5)
        line = D.run_once(d)                               # nothing new: the queued WARN goes now
        self.assertEqual((line["email"]["sent"], line["email"]["retried"]), (True, 1))
        self.assertEqual(len(b.sent), 2)
        self.assertEqual(d.state["outbox"], [])
        # the off switch: a DISABLE file drops the items, sends nothing
        os.makedirs(b.risk, exist_ok=True)
        with open(os.path.join(b.risk, "DISABLE"), "w", encoding="utf-8") as fh:
            fh.write("x")
        b.sink("orders", [place(b.now - 60, "e1", "KXGOLDEVENT-26NOV1517-T390000", "bid", 50, 240000)])
        b.now += 300
        b.heartbeat(b.now - 5)
        D.run_once(d)
        b.now += 40
        b.heartbeat(b.now - 5)
        line = D.run_once(d)
        self.assertEqual(line["email"], {"off": "run-logs/risk/DISABLE", "items": 1})
        self.assertEqual(len(b.sent), 2)
        with unittest.mock.patch.dict(os.environ, {D.EMAIL_OFF_ENV: "0"}):
            os.remove(os.path.join(b.risk, "DISABLE"))
            self.assertEqual(D.email_off(b.risk), "RISK_DAEMON_EMAIL=0")
        with unittest.mock.patch.dict(os.environ, {D.EMAIL_OFF_ENV: "1"}):
            self.assertIsNone(D.email_off(b.risk))

    def test_the_sender_refuses_under_the_test_sandbox(self):
        rc, msg = D.send_email("RISK DAEMON test", "body", "<p>x</p>", self.box.risk)
        self.assertEqual(rc, 3)
        self.assertIn("test sandbox", msg)
        self.assertFalse(os.path.exists(os.path.join(self.box.risk, D.EMAIL_HTML_FILE)))

    def test_the_thursday_closure_reads_closed_never_an_alert(self):
        b = self.box
        b.now = datetime(2026, 12, 10, 3, 3, tzinfo=ET).timestamp()            # Thursday 03:03 ET
        b.heartbeat(b.now - 5)
        k = FakeKalshi()
        k.resp["/exchange/status"] = {"trading_active": False, "exchange_active": True}
        d = b.daemon(getter=k, key="ok")
        line = D.run_once(d)
        m8 = line["limits"]["8_venue"]
        self.assertEqual(m8["state"], "closed")
        self.assertEqual(m8["value"], "closed: trading off in Kalshi's published closure to Thu 05:00 ET")
        self.assertIsNone(m8["would"])
        k.fail = {"/exchange/status"}                       # failed reads in the closure: closed too
        for _ in range(3):
            b.now += 30
            b.heartbeat(b.now - 5)
            m8 = d.read()["limits"]["8_venue"]
        self.assertEqual((m8["state"], m8["would"]), ("closed", None))
        k.fail = set()
        b.now = datetime(2026, 12, 10, 5, 6, tzinfo=ET).timestamp()            # 6 min past: grace
        b.heartbeat(b.now - 5)
        self.assertEqual(d.read()["limits"]["8_venue"]["state"], "closed")
        b.now = datetime(2026, 12, 10, 6, 0, tzinfo=ET).timestamp()            # still off at 06:00: alert
        b.heartbeat(b.now - 5)
        line = D.run_once(d)
        self.assertEqual((line["limits"]["8_venue"]["state"], line["limits"]["8_venue"]["would"]),
                         ("alert", "alert (venue)"))
        self.assertTrue(b.sent[-1][0].startswith("RISK DAEMON ALERT: 8. Venue: trading off"), b.sent[-1][0])
        # a flap (a good read, then off again) within 6 h does not mail twice
        k.resp["/exchange/status"] = {"trading_active": True, "exchange_active": True}
        b.now += 300
        d.read()
        k.resp["/exchange/status"] = {"trading_active": False, "exchange_active": True}
        b.now += 300
        self.assertIsNone(d.read()["limits"]["8_venue"]["would"])
        self.assertEqual(sum(1 for c in k.calls if c[0] == D.SCHEDULE_PATH), 1)      # read once, kept 6 h

    def test_a_dead_bot_with_orders_resting(self):
        b = self.box
        b.sink("orders", [place(b.now - 900, "d1", "KXFOO-26DEC-T1", "bid", 40, 10)])
        b.heartbeat(b.now - 660)
        d = b.daemon()
        m = d.read()["limits"]["4_dead_bot"]
        self.assertEqual((m["state"], m["value"], m["orders_resting"]), ("trip_pending", 660.0, 1))
        b.now += 60
        m = d.read()["limits"]["4_dead_bot"]
        self.assertEqual(m["state"], "trip")
        self.assertEqual(m["would"], ["TRIP email: the IMM's heartbeat is 12.0 min old with 1 of its orders "
                                      "(client_order_id imm-) resting"])
        b.now += 1800                                   # the order's 30-min expiry passed: none rest
        self.assertEqual(d.read()["limits"]["4_dead_bot"]["state"], "ok")
        os.remove(os.path.join(b.imm, D.HEARTBEAT_FILE))
        m = d.read()["limits"]["4_dead_bot"]
        self.assertEqual(m["state"], "blind")             # never trips on missing data

    def test_the_fill_burst_counts_maker_fills_at_their_cost(self):
        b = self.box
        b.sink("fills", [fill(b.now - 200, "f1", "x", "KXFOO-26DEC-T1", "bid", 60, 10000),    # $6,000
                         fill(b.now - 100, "f2", "y", "KXFOO-26DEC-T1", "ask", 60, 12000),    # $4,800
                         fill(b.now - 90, "f3", "z", "KXFOO-26DEC-T1", "bid", 60, 50000, taker=True),
                         fill(b.now - 1500, "f4", "z", "KXFOO-26DEC-T1", "bid", 60, 50000)])  # outside
        m = b.daemon().read()["limits"]["3_fill_burst_5m"]
        self.assertEqual((m["state"], m["value"]), ("warn", 10800.0))
        self.assertEqual(D.burst([[0, 5.0, "a"], [100, 5.0, "b"], [400, 5.0, "c"]], 400, 300, 600)[0], 10.0)

    def test_group_stress_reads_the_bots_file_while_fresh_else_its_own(self):
        b = self.box
        b.corr({"rain:2026-12": {"pnl_up": -2100.0, "pnl_down": 50.0, "cap": 1000.0},
                "party:2028": {"pnl_up": 3000.0, "pnl_down": -3500.0, "cap": 5000.0}})
        b.state({"KXRAINNYCM-26DEC-4": -3000.0}, {"KXRAINNYCM-26DEC-4": 30.0})
        d = b.daemon()
        m = d.read()["limits"]["7_group_stress"]
        self.assertEqual((m["state"], m["key"], m["value"], m["src"]["used"]),
                         ("trip_pending", "rain:2026-12", 2100.0, "bot_file"))
        self.assertEqual(m["top"][0]["own"], 600.0)          # 3,000 short x 20c from its cost mark
        self.assertEqual(m["parity"]["far"], [["rain:2026-12", 600.0, 2100.0]])
        b.now += 60
        m = d.read()["limits"]["7_group_stress"]
        self.assertEqual(m["would"], ["TRIP email: group rain:2026-12 over 2x its cap (the side that loses if wetter)"])
        # the bot's file goes stale (a dead bot): the daemon's own stress stands in
        b.now += D.BOT_CORR_FRESH_S + 1
        b.heartbeat(b.now)
        m = d.read()["limits"]["7_group_stress"]
        self.assertEqual((m["src"]["used"], m["value"], m["state"]), ("own", 600.0, "ok"))

    def test_limit_2_warns_at_28x_and_trips_at_34x(self):
        # RE-PICKED (review R-261218-01; Jack 2026-12-19: "Do 1,2"): 21.4x-24.9x on 12/19 is the book
        b = self.box
        b.now = datetime(2026, 12, 9, 5, 5, tzinfo=CT).timestamp()
        b.heartbeat(b.now - 5)
        seen = []
        for contracts in (5_400_000, 6_100_000, 6_200_000, 7_400_000, 7_500_000):   # x 50c on $110,000
            k = FakeKalshi()
            k.resp["/portfolio/orders"] = {"orders": [k_order("KXFOO-26DEC-T1", "bid", 50, contracts)]}
            m2 = b.daemon(getter=k, key="ok").read()["limits"]["2_resting_ratio"]
            seen.append((m2["value"], m2["state"]))
        self.assertEqual(seen, [(24.545, "ok"), (27.727, "ok"), (28.182, "warn"), (33.636, "warn"),
                                (34.091, "trip_pending")])       # a trip is confirmed on a second read

    def test_kalshi_measures_on_fake_reads(self):
        b = self.box
        b.now = datetime(2026, 12, 9, 5, 5, tzinfo=CT).timestamp()       # just after the roll
        b.heartbeat(b.now - 5)
        k = FakeKalshi()
        k.resp["/portfolio/orders"] = {"orders": [
            k_order("KXFOO-26DEC-T1", "bid", 50, 6_400_000),                                  # $3.2M
            k_order("KXDPRESPRIMARY-28AL-WMOO", "bid", 50, 320000, coid="crypto-1"),          # $160k
            k_order("KXFOO-26DEC-T2", "ask", 90, 10, coid="imm-a-2"),
            {"order_id": "bad", "ticker": "KXFOO-26DEC-T3", "side": "no", "action": "sell",
             "price_dollars": "0.5", "remaining_count_fp": "5"}]}
        k.resp["/portfolio/fills"] = {"fills": [
            {"fill_id": "k1", "book_side": "ask", "yes_price_dollars": "0.2", "count_fp": "20000",
             "created_time": iso(b.now - 60), "is_taker": False}]}                        # $16,000
        d = b.daemon(getter=k, key="ok")
        lim = d.read()["limits"]
        m1 = lim["1_account_drop"]
        self.assertEqual((m1["state"], m1["value"], m1["baseline_usd"], m1["baseline_late"]),
                         ("ok", 0.0, 110000.0, False))
        m2 = lim["2_resting_ratio"]
        # a warn at the 12/19 levels (28x / 34x); the 12/11 levels (16x / 20x) warned at $1.8M here
        self.assertEqual((m2["state"], m2["value"], m2["unparsed"]), ("warn", 30.545, 1))
        self.assertEqual((lim["3_fill_burst_5m"]["state"], lim["3_fill_burst_5m"]["src"]["kalshi_account"]),
                         ("warn", 16000.0))
        self.assertEqual((lim["4_dead_bot"]["orders_resting"], lim["4_dead_bot"]["orders_src"]), (2, "kalshi"))
        self.assertEqual((lim["5_name_bids"]["state"], lim["5_name_bids"]["value"]), ("warn", 160000.0))
        self.assertEqual(lim["8_venue"]["state"], "ok")
        self.assertEqual(lim["2_resting_ratio"]["would"],
                         "re-read to confirm the WARN (the balance lag: 2 reads >= 240 s apart)")
        # the account falls $2,500 and $1,000 is deposited: the drop is net of it
        b.now += 300
        k.resp["/portfolio/balance"] = {"balance_dollars": "9500.00", "portfolio_value_dollars": "99000"}
        k.resp["/portfolio/deposits"] = {"deposits": [
            {"amount_cents": 100000, "status": "applied", "created_ts": b.now - 100},
            {"amount_cents": 500000, "status": "returned", "created_ts": b.now - 100}]}
        m1 = d.read()["limits"]["1_account_drop"]
        self.assertEqual((m1["state"], m1["value"], m1["transfers_since_usd"]), ("warn", 2500.0, 1000.0))
        b.now += 300
        k.resp["/portfolio/balance"] = {"balance_dollars": "8000.00", "portfolio_value_dollars": "99000"}
        self.assertEqual(d.read()["limits"]["1_account_drop"]["state"], "trip_pending")
        b.now += 40                                        # the balance lag: 40 s is not enough
        self.assertEqual(d.read()["limits"]["1_account_drop"]["state"], "trip_pending")
        b.now += 200
        m1 = d.read()["limits"]["1_account_drop"]
        self.assertEqual((m1["state"], m1["would"]), ("trip", ["TRIP email (read 4000.0)"]))
        # the venue stops trading: one alert
        k.resp["/exchange/status"] = {"trading_active": False, "exchange_active": True}
        b.now += 300
        line = d.read()
        self.assertEqual((line["limits"]["8_venue"]["state"], line["limits"]["8_venue"]["would"]),
                         ("alert", "alert (venue)"))
        b.now += 300
        self.assertIsNone(d.read()["limits"]["8_venue"]["would"])

    def test_limit5_counts_a_shorts_bids_past_flat_only(self):
        """LIMIT 5, NET OF SHORTS (review R-261212-14; Jack 2026-12-13: "yes"). The bot's name
        bid cap leaves a short market's bids out up to the short, best price first (26e3e32);
        on 12/12 the daemon counted them and sent two TRIP emails ($134,261 on ABES) while the
        bot's $100,000 cap held."""
        b = self.box
        b.now = datetime(2026, 12, 9, 5, 5, tzinfo=CT).timestamp()
        b.heartbeat(b.now - 5)
        k = FakeKalshi()
        k.resp["/portfolio/orders"] = {"orders": [
            k_order("KXDPRESPRIMARY-28AL-WMOO", "bid", 50, 320000)]}                         # $160k gross
        k.resp["/portfolio/positions"] = {"market_positions": [
            {"ticker": "KXDPRESPRIMARY-28AL-WMOO", "position": -100000}]}
        d = b.daemon(getter=k, key="ok")
        m = d.read()["limits"]["5_name_bids"]
        self.assertEqual((m["state"], m["key"], m["value"]), ("ok", "WMOO", 110000.0))  # 220k past flat x 50c
        self.assertEqual((m["src"]["positions"], m["src"]["kalshi_account_gross"], m["src"]["kalshi_account"]),
                         ("kalshi_account", [["WMOO", 160000.0]], [["WMOO", 110000.0]]))
        # flat or long: every bid counts, as before
        k.resp["/portfolio/positions"] = {"market_positions": [
            {"ticker": "KXDPRESPRIMARY-28AL-WMOO", "position": 5000}]}
        b.now += 300
        m = d.read()["limits"]["5_name_bids"]
        self.assertEqual((m["state"], m["value"]), ("warn", 160000.0))
        # the positions unread: the bot's own (imm_state own_pos), else the gross
        k.fail = {"/portfolio/positions"}
        b.state({"KXDPRESPRIMARY-28AL-WMOO": -320000}, {})
        b.now += 300
        m = d.read()["limits"]["5_name_bids"]
        self.assertEqual((m["src"]["positions"], m["value"]), ("imm_state", None))     # all a buy-back
        self.assertEqual(m["state"], "ok")
        os.remove(os.path.join(b.imm, "imm_state.json"))
        b.now += 300
        m = d.read()["limits"]["5_name_bids"]
        self.assertEqual((m["src"]["positions"], m["value"], m["state"]), ("none: gross", 160000.0, "warn"))
        self.assertNotIn("kalshi_account_gross", m["src"])

    def test_limit5_net_on_the_sink_book_and_best_price_first(self):
        b = self.box
        b.sink("orders", [place(b.now - 600, "a1", "KXDPRESPRIMARY-28AL-WMOO", "bid", 20, 1000, eb=19, ea=21),
                          place(b.now - 590, "a2", "KXDPRESPRIMARY-28AL-WMOO", "bid", 10, 1000, eb=19, ea=21)])
        b.state({"KXDPRESPRIMARY-28AL-WMOO": -1500}, {})
        m = b.daemon().read()["limits"]["5_name_bids"]
        # the short's 1,500 buys back the 20c bid's 1,000 and 500 of the 10c bid: 500 x 10c count
        self.assertEqual((m["src"]["positions"], m["value"], m["src"]["imm_sink_gross"]),
                         ("imm_state", 50.0, [["WMOO", 300.0]]))
        f = D.name_bids_past_flat
        o = [("KXDPRESPRIMARY-28AL-WMOO", "bid", 20, 1000), ("KXDPRESPRIMARY-28AL-WMOO", "bid", 10, 1000),
             ("KXDPRESPRIMARY-28AK-WMOO", "bid", 30, 100), ("KXDPRESPRIMARY-28AK-WMOO", "ask", 40, 100),
             ("KXFOO-26DEC-T1", "bid", 50, 1000), ("KXDPRESPRIMARY-28AL-WMOO", "bid", "x", 5)]
        self.assertEqual(f(o, {}), {"WMOO": 330.0})                       # no positions: gross
        self.assertEqual(f(o, {"KXDPRESPRIMARY-28AL-WMOO": -500}), {"WMOO": 230.0})   # off the 20c first
        self.assertEqual(f(o, {"KXDPRESPRIMARY-28AL-WMOO": -9999, "KXDPRESPRIMARY-28AK-WMOO": -100}), {})
        self.assertEqual(f(o, {"KXDPRESPRIMARY-28AL-WMOO": 700}), {"WMOO": 330.0})    # a long: no change

    def test_failed_kalshi_reads_go_blind_then_alert(self):
        b = self.box
        k = FakeKalshi()
        k.fail = {"*"}
        d = b.daemon(getter=k, key="ok")
        lines = []
        for _ in range(3):
            lines.append(d.read())
            b.now += 30
            b.heartbeat(b.now - 5)
        lim = lines[0]["limits"]
        self.assertEqual((lim["1_account_drop"]["state"], lim["2_resting_ratio"]["state"]), ("blind", "blind"))
        self.assertEqual(lim["8_venue"]["state"], "alert")       # 3 failed reads in 2 min
        self.assertEqual(lim["5_name_bids"]["state"], "ok")       # the sinks still read
        self.assertIn("RISK DAEMON BLIND email (3 reads in a row with a blind limit)", lines[2]["would"])
        self.assertNotIn("RISK DAEMON BLIND email (3 reads in a row with a blind limit)", lines[1]["would"])

    def test_a_late_first_read_takes_the_bots_anchor(self):
        b = self.box
        b.state({}, {}, anchor=111000.0, day="2026-12-09")
        k = FakeKalshi()
        k.resp["/portfolio/deposits"] = {"deposits": [{"amount_cents": 50000, "status": "applied",
                                                       "finalized_ts": b.now - 3600}]}
        m1 = b.daemon(getter=k, key="ok").read()["limits"]["1_account_drop"]
        self.assertTrue(m1["baseline_late"])
        self.assertTrue(m1["baseline_src"].startswith("imm_anchor"))
        self.assertEqual(m1["value"], 111000.0 - (110000.0 - 500.0))

    def test_roll_and_parsers(self):
        self.assertEqual(D.roll_of(datetime(2026, 12, 9, 4, 59, tzinfo=CT).timestamp())[0], "2026-12-08")
        self.assertEqual(D.roll_of(datetime(2026, 12, 9, 5, 0, tzinfo=CT).timestamp())[0], "2026-12-09")
        self.assertIsNone(D.parse_k_order({"ticker": "A-B", "side": "no", "action": "sell", "price_dollars": "0.4"}))
        o = D.parse_k_order(k_order("A-B", "ask", 40, 10))
        self.assertEqual((o["side"], o["yes_c"], o["n"]), ("ask", 40.0, 10.0))
        self.assertAlmostEqual(D.order_cost(o["side"], o["yes_c"], o["n"]), 6.0)
        f = D.parse_k_fill({"book_side": "ask", "side": "no", "action": "sell", "yes_price_dollars": "0.25",
                            "count": 4, "created_time": "2026-12-09T18:00:00Z", "is_taker": True})
        self.assertEqual(f[1:], (3.0, "", True))
        self.assertIsNone(D.parse_k_fill({"side": "no", "action": "sell", "yes_price_dollars": "0.25", "count": 4}))
        self.assertEqual(D.account_value({"balance_dollars": "5", "portfolio_value": 250}), (5.0, 2.5))


# ---------------------------------------------------------------------------------------
class KeyConfigTests(unittest.TestCase):
    def test_the_key_states(self):
        none = lambda _n: None  # noqa: E731
        self.assertEqual(D.key_config({}, none)["status"], "none")
        self.assertEqual(D.key_config({D.KEY_ID_ENV: "k"}, none)["status"], "half")
        f = tempfile.NamedTemporaryFile(delete=False)
        f.close()
        self.addCleanup(os.remove, f.name)
        env = {D.KEY_ID_ENV: "daemon-key", D.KEY_PATH_ENV: f.name}
        ok = D.key_config(env, none)
        self.assertEqual(ok["status"], "ok")
        self.assertNotIn("daemon-key", ok["detail"])
        self.assertEqual(D.key_config(dict(env, IMM_KALSHI_API_KEY_ID="daemon-key"), none)["status"],
                         "not_dedicated")
        self.assertEqual(D.key_config(env, none, bot_key_ids=("daemon-key",))["status"], "not_dedicated")
        self.assertEqual(D.key_config({D.KEY_ID_ENV: "daemon-key", D.KEY_PATH_ENV: f.name + ".nope"}, none)["status"],
                         "no_file")
        hkcu = {D.KEY_ID_ENV: "daemon-key", D.KEY_PATH_ENV: f.name}
        self.assertEqual(D.key_config({}, hkcu.get)["status"], "ok")      # a Task Scheduler env without it

    def test_no_getter_and_no_kalshi_import_without_the_key(self):
        for st in ("none", "half", "no_file", "not_dedicated"):
            self.assertIsNone(D.make_getter({"status": st}))

    def test_the_bots_key_id_comes_from_its_state_file(self):
        box = Box()
        self.addCleanup(box.close)
        self.assertEqual(D._bot_key_ids(box.imm), ("bot-key-id",))


# ---------------------------------------------------------------------------------------
class IndependenceTests(unittest.TestCase):
    SRC = os.path.join(HERE, "risk_daemon.py")

    def _source(self):
        with open(self.SRC, encoding="utf-8") as fh:
            return fh.read()

    def test_it_imports_no_bot_module(self):
        allowed = {"argparse", "heapq", "importlib", "json", "math", "os", "re", "sys", "time", "collections", "datetime",
                   "typing", "zoneinfo", "winreg", "psutil", "kalshi_reads",
                   "subprocess", "alert_html"}       # the emails: send_alert_email.py, the page
        mods = set()
        for node in ast.walk(ast.parse(self._source())):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                mods.add((node.module or "").split(".")[0])
        self.assertEqual(mods - allowed, set())
        self.assertNotIn("incentive_mm", mods)

    def test_it_holds_no_order_call_and_writes_no_halt(self):
        src = self._source()
        for bad in (".post(", ".put(", ".delete(", "create_order", "cancel_order", "batch_cancel",
                    "amend_order", "decrease_order", "/orders/batched", "requests.", "HALT_FILE",
                    "UNWIND_ONLY"):
            self.assertNotIn(bad, src, bad)
        # every write goes to the risk folder: the line file and the state file
        writes = [ln.strip() for ln in src.splitlines() if 'open(' in ln and ('"w"' in ln or '"a"' in ln)]
        self.assertEqual(len(writes), 3, writes)          # + email_last.html, beside the state

    def test_the_limits_mirror_section_4_as_picked(self):
        L = D.LIMITS
        self.assertEqual(list(L), ["1_account_drop", "2_resting_ratio", "3_fill_burst_5m", "4_dead_bot",
                                   "5_name_bids", "6_event_resting", "7_group_stress", "8_venue"])
        self.assertEqual((L["1_account_drop"]["warn"], L["1_account_drop"]["trip"]), (2000.0, 3000.0))
        self.assertEqual((L["2_resting_ratio"]["warn"], L["2_resting_ratio"]["trip"]), (28.0, 34.0))
        self.assertEqual((L["3_fill_burst_5m"]["warn"], L["3_fill_burst_5m"]["trip"],
                          L["3_fill_burst_5m"]["window_s"]), (10000.0, 30000.0, 300.0))
        self.assertEqual((L["4_dead_bot"]["warn"], L["4_dead_bot"]["trip"]), (None, 600.0))
        self.assertEqual((L["5_name_bids"]["warn"], L["5_name_bids"]["trip"]), (155000.0, 175000.0))
        self.assertEqual((L["6_event_resting"]["warn"], L["6_event_resting"]["trip"],
                          L["6_event_resting"]["by_key"]), (75000.0, 100000.0,
                                                            {"KXFRENCHPRES-27": [200000.0, 250000.0]}))
        self.assertEqual((L["7_group_stress"]["warn_x_cap"], L["7_group_stress"]["trip_x_cap"]), (1.5, 2.0))
        self.assertEqual((L["8_venue"]["failed_reads"], L["8_venue"]["failed_window_s"]), (3, 120.0))
        self.assertEqual((D.CONFIRM_MIN_GAP_S, D.INTERVAL_S, D.MODE), (30.0, 300.0, "warn"))


if __name__ == "__main__":
    unittest.main()
