"""pvd_waves.py pick-off gates (Jack 2026-11-08: "the pickoffs yesterday were
unacceptable", "Ensure this doesn't happen again"): preflight, add --auto,
pickoffs, setarg --unset VALUE. No network: kalshi_reads and incentive_mm are
stand-ins; every path points into a temp dir."""
import argparse
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
import contextlib
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest import mock

TMP = tempfile.mkdtemp(prefix="pvdw_test_")
os.environ["PVD_WAVES_REGISTRY"] = os.path.join(TMP, "waves.json")
os.environ["PVD_PICKOFF_STATE"] = os.path.join(TMP, "pickoff_state.json")
import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import pvd_waves as pw  # noqa: E402

INC = os.path.join(TMP, "inc")
os.makedirs(INC, exist_ok=True)
pw.INC = INC
pw.STATE_FILE = os.path.join(INC, "imm_state.json")
pw.LIST = os.path.join(INC, "post_vote_dead_books.json")
pw.LAUNCHER = os.path.join(TMP, "run_incentive_mm.ps1")
pw.TASK_CMD = os.path.join(TMP, "run_pvd_scan_waves.cmd")

BOOKS = {}          # ticker -> orderbook response
ORDERS = []         # resting orders
BAL = {"balance_breakdown": [{"exchange_index": 0, "balance": 9000.0}], "balance_dollars": "9500"}


def _fake_reads():
    m = types.ModuleType("kalshi_reads")
    m.read = lambda path, params=None, timeout=None: BOOKS[path.split("/")[2]]
    m.kalshi_get = lambda path, params=None, prefer="signed", timeout=None: BAL
    m.kalshi_get_all = lambda path, params=None, items_key="markets", **k: list(ORDERS)
    return m


sys.modules["kalshi_reads"] = _fake_reads()
_imm = types.ModuleType("incentive_mm")
_imm.company_kpi_series = lambda s: s in ("KXCCLA",)
_imm.series_blocklisted = lambda s: s in ("KXCCLA", "KXBLOCKED")
sys.modules["incentive_mm"] = _imm

NOW = datetime.now(timezone.utc)
STAMP = NOW.strftime("%Y-%m-%d %H:%M:%SZ")
GOOD_START = [
    f"{STAMP} [IMM] account balance $10,000.00 cash, $70,000.00 account value",
    f"{STAMP} event sweep breaker (2026-10-04): on -- a maker fill that clears our order pulls ...",
    f"{STAMP} tape trigger (2026-11-01): ab -- THE LIVE A/B ...",
    f"{STAMP} bait-fingerprint stop (2026-10-22): on -- a fill that takes our whole rung ...",
    f"{STAMP} join wait (2026-11-02): on -- an at-ref rung joins ...; penny and sub-penny books "
    f"(2026-11-08); a side with no rung starts from where it last rested (24 h memory)",
    f"{STAMP} company KPIs (2026-11-08): OFF -- every series Kalshi tags KPIs ...",
    f"{STAMP} net halt (2026-11-08): off (IMM_NET_LOSS_LIMIT=0)",
    f"{STAMP} off-usual size (2026-11-08): on -- a listed market's side ...",
    f"{STAMP} close clamp (2026-11-08): on -- the side that reduces a position ...",
    f"{STAMP} lone-reference guard on the wave list (2026-11-08): on -- a listed wave market runs ...",
    f"{STAMP} unwind-only waves scope (2026-11-08): existing waves -- UNWIND_ONLY_WAVES covers ...",
    f"{STAMP} [IMM] 1036/1204 mkts quoted, 1815 resting, 8 amend",
]


def write_bot(lines=GOOD_START, halted_until=0.0, own_pos=None):
    with open(os.path.join(INC, "incentive-mm-2026-11-08.log"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(pw.STATE_FILE, "w", encoding="utf-8") as fh:
        json.dump({"halted_until": halted_until, "own_pos": own_pos or {}}, fh)
    for fn in ("HALT", "UNWIND_ONLY", "UNWIND_ONLY_WAVES", "UNWIND_ONLY_EXCEPT_WAVES"):
        p = os.path.join(INC, fn)
        if os.path.exists(p):
            os.remove(p)


def detect(**over):
    rows = {"KXGOOD": ("FIT", 8), "KXNEAR": ("NEAR", 6), "KXONE": ("FEW", 1), "KXCCLA": ("FIT", 1),
            "KXTV": ("CHECK", 9)}
    rows.update(over)
    return {"series": [{"series": s, "verdict": v, "events": n, "markets": n * 3, "pool_day": 100.0,
                        "why": [], "category": "Politics"} for s, (v, n) in rows.items()]}


def statuses(checks, prefix):
    return [c[0] for c in checks if c[1].startswith(prefix)]


class PreflightTests(unittest.TestCase):
    def setUp(self):
        write_bot()
        with open(pw.LAUNCHER, "w", encoding="utf-8") as fh:
            fh.write('$ProbeEnv = ""\n    $ProbeEnv = "set IMM_DAILY_LOSS_LIMIT=5000&& set IMM_SWEEP_BREAKER=on&&"\n')

    def test_the_launcher_env_takes_the_size_overrides_too(self):
        # 2026-11-30: env_overrides.txt is what the bot runs with, appended last by the launcher
        p = os.path.join(pw.INC, "env_overrides.txt")      # where pvd_waves reads it, as setUp writes pw.LAUNCHER
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("IMM_DAILY_LOSS_LIMIT=1\nIMM_SNOW_DAYS_SIZE_MULT=10\n")
        try:
            env = pw.launcher_env()
        finally:
            os.remove(p)
        self.assertEqual(env["IMM_SNOW_DAYS_SIZE_MULT"], "10")
        self.assertEqual(env["IMM_DAILY_LOSS_LIMIT"], "5000")   # only *_SIZE_MULT lines count
        self.assertEqual(pw.launcher_env(), {"IMM_DAILY_LOSS_LIMIT": "5000", "IMM_SWEEP_BREAKER": "on"})

    def test_guards_are_read_however_far_back_the_bot_started(self):
        # 2026-12-22: the startup lines stood 170 MB from the log's end, past the 80 MB window, and
        # 9 guards that were on FAILed the gate (Jack: "Yes all 3")
        run = f"{STAMP} === incentive_mm_v1.2 run=aaaa mode=LIVE config=bbbb ==="
        filler = [f"{STAMP} [IMM] filler line {i} " + "x" * 60 for i in range(400)]
        cycle = GOOD_START[-1]
        for block in (150, 4096, 16_000_000):       # lines split across blocks, and one whole read
            with mock.patch.object(pw, "LOG_BLOCK", block), mock.patch.object(pw, "LOG_WINDOW", 5000):
                write_bot([run] + GOOD_START[:-1] + filler + [cycle])
                cs = pw.guard_checks()
                self.assertFalse([c for c in cs if c[0] == pw.FAIL], (block, cs))
                self.assertEqual(pw.bot_lines([pw.RUN_MARK])[pw.RUN_MARK], run)

    def test_a_guard_line_of_an_earlier_run_does_not_count(self):
        run = [f"{STAMP} === incentive_mm_v1.2 run={r} mode=LIVE config=cc ===" for r in ("old", "new")]
        no_clamp = [ln for ln in GOOD_START[:-1] if "close clamp" not in ln]
        for block in (150, 16_000_000):
            with mock.patch.object(pw, "LOG_BLOCK", block):
                write_bot([run[0]] + GOOD_START + [run[1]] + no_clamp)
                cs = pw.guard_checks()
                self.assertEqual(statuses(cs, "close clamp"), [pw.FAIL], block)
                self.assertEqual(statuses(cs, "join wait"), [pw.PASS], block)
                # the last cycle line is the old run's: a bot just restarted still reads as cycling
                self.assertEqual(statuses(cs, "bot cycling"), [pw.PASS], block)

    def test_a_healthy_bot_passes(self):
        cs = pw.guard_checks()
        self.assertFalse([c for c in cs if c[0] == pw.FAIL], cs)
        for name in ("join wait", "off-usual size", "sweep breaker", "tape trigger", "company KPIs off",
                     "bot cycling", "shard-0 cash"):
            self.assertEqual(statuses(cs, name), [pw.PASS], name)

    def test_switch_files_halt_and_a_missing_guard_fail(self):
        # UNWIND_ONLY_WAVES: a bot that scopes it to the existing waves lets a new one quote
        open(os.path.join(INC, "UNWIND_ONLY_WAVES"), "w").close()
        self.assertEqual(statuses(pw.guard_checks(), "switch UNWIND_ONLY_WAVES"), [pw.INFO])
        write_bot([ln for ln in GOOD_START if "unwind-only waves scope" not in ln])
        open(os.path.join(INC, "UNWIND_ONLY_WAVES"), "w").close()
        self.assertEqual(statuses(pw.guard_checks(), "switch UNWIND_ONLY_WAVES"), [pw.FAIL])
        # the close clamp and the lone-ref guard on the wave list are guards too
        write_bot([ln for ln in GOOD_START if "close clamp" not in ln])
        self.assertEqual(statuses(pw.guard_checks(), "close clamp"), [pw.FAIL])
        write_bot([ln.replace("wave list (2026-11-08): on", "wave list (2026-11-08): dry") for ln in GOOD_START])
        self.assertEqual(statuses(pw.guard_checks(), "lone-ref guard on waves"), [pw.FAIL])
        write_bot(halted_until=time.time() + 3600)
        self.assertEqual(statuses(pw.guard_checks(), "bot halted"), [pw.FAIL])
        # the join wait without sub-penny books (11/07's gap) or without rest memory
        write_bot([ln.replace("penny and sub-penny books", "penny books only") for ln in GOOD_START])
        self.assertEqual(statuses(pw.guard_checks(), "join wait"), [pw.FAIL])
        write_bot([ln for ln in GOOD_START if "off-usual" not in ln])
        self.assertEqual(statuses(pw.guard_checks(), "off-usual size"), [pw.FAIL])

    def test_low_shard0_cash_fails(self):
        # the floor is $1,000 since 2026-11-19 (Jack: "Waves stop auto-listing under $1,000 free")
        BAL["balance_breakdown"][0]["balance"] = 900.0
        try:
            self.assertEqual(statuses(pw.guard_checks(), "shard-0 cash"), [pw.FAIL])
            BAL["balance_breakdown"][0]["balance"] = 1500.0
            self.assertEqual(statuses(pw.guard_checks(), "shard-0 cash"), [pw.PASS])
        finally:
            BAL["balance_breakdown"][0]["balance"] = 9000.0

    def test_wave_args(self):
        w = {"series": ["KXGOOD"], "tune": list(pw.PRESETS["default"]), "near": [], "near_tune": pw.PRESETS["near"]}
        self.assertFalse([c for c in pw.wave_checks("w", w, auto=True) if c[0] == pw.FAIL])
        w28 = dict(w, tune=list(pw.PRESETS["2028"]))
        fails = [c[1] for c in pw.wave_checks("w", w28, auto=True) if c[0] == pw.FAIL]
        self.assertTrue(any("--no-halts" in f for f in fails) and any("--size-mult" in f for f in fails))
        self.assertTrue(any("cheap tiers" in f for f in fails))
        # manual mode: the same are WARNs (Jack's word), not FAILs
        self.assertFalse([c for c in pw.wave_checks("w", w28) if c[0] == pw.FAIL])
        # the old default's mid-price tiers are now above the default
        old = dict(w, tune=[x if x != "2:10,5:5" else "2:10,5:5,15:3,30:2,70:1.5" for x in pw.PRESETS["default"]])
        self.assertEqual(statuses(pw.wave_checks("w", old, auto=True), "w main cheap tiers"), [pw.FAIL])
        # an uncapped re-anchor always fails
        unc = dict(w, tune=list(pw.PRESETS["default"]) + ["--reanchor-step", "0"])
        self.assertEqual(statuses(pw.wave_checks("w", unc), "w main re-anchor cap"), [pw.FAIL])

    def test_90c_side_cap(self):
        """Jack 2026-11-08: "dont preset that" -- no preset caps 90c+ sides; a cap
        that rests a probe-sized lot there (1-9, under first fit) still fails, the
        1-lot the 11/07 bait sweeps took ("why even have a probe?")"""
        w = {"series": ["KXGOOD"], "tune": list(pw.PRESETS["default"]), "near": [], "near_tune": pw.PRESETS["near"]}
        self.assertFalse(any("--side-cap" in pw.PRESETS[k] for k in ("default", "near", "2028")))
        self.assertTrue(all("--twin-block" in pw.PRESETS[k] for k in ("default", "near", "2028")))
        # 500, the general rule since 2026-12-06 (Jack: "this should be a general rule"; was 200)
        for k in ("default", "near", "2028"):
            self.assertEqual(pw.PRESETS[k][pw.PRESETS[k].index("--twin-block") + 1], "500", k)
        cap = lambda *v: dict(w, tune=[x for c in v for x in ("--side-cap", c)] + list(pw.PRESETS["default"]))
        st = lambda ww, auto=True: statuses(pw.wave_checks("w", ww, auto=auto), "w main 90c+ side cap")
        self.assertEqual(st(w), [pw.PASS])                       # no cap: full size
        self.assertEqual(st(cap("ALL:90:1")), [pw.FAIL])
        self.assertEqual(st(cap("ALL:90:1"), auto=False), [pw.WARN])
        # first fit: a 95c cap at 1 listed ahead of the 90c one still leaves 95-99c a 1-lot
        self.assertEqual(st(cap("ALL:95:1", "ALL:90:0")), [pw.FAIL])
        self.assertEqual(st(cap("ALL:90:0")), [pw.PASS])          # off
        self.assertEqual(st(cap("ALL:90:50")), [pw.PASS])         # a real size
        # a market on its own cap (TICKER:C:N, Jack 2026-12-26 "Do 2") is a line of its own
        own = lambda *v, auto=True: [r for r in pw.wave_checks("w", cap(*v), auto=auto) if r[1] == "w main own side caps"]
        self.assertEqual(own("ALL:90.01:0"), [])
        got = own("ALL:90.01:0", "KXGOOD-28PA-ABC:50:1000", "KXGOOD-28FL-DEF:50:500")
        self.assertEqual([r[0] for r in got], [pw.PASS])
        self.assertIn("2 market(s) on their own: KXGOOD-28PA-ABC 1000 from 50c, KXGOOD-28FL-DEF 500 from 50c", got[0][2])
        self.assertEqual(st(cap("ALL:90.01:0", "KXGOOD-28PA-ABC:50:1000")), [pw.PASS])
        self.assertEqual([r[0] for r in own("KXGOOD-28PA-ABC:50:5")], [pw.FAIL])       # a probe lot
        self.assertEqual([r[0] for r in own("KXGOOD-28PA-ABC:50:5", auto=False)], [pw.WARN])
        # ...and so is one side's own cap on every market (ALL.ask:C:N, Jack 2026-12-27 "quote at 300 size")
        one = lambda *v, auto=True: [r for r in pw.wave_checks("w", cap(*v), auto=auto) if r[1] == "w main one-side caps"]
        self.assertEqual(one("ALL:90.01:0", "KXGOOD-28PA-ABC:50:1000"), [])
        got = one("ALL:90.01:0", "ALL.ask:90.01:300")
        self.assertEqual([(r[0], r[2]) for r in got], [(pw.PASS, "ALL.ask 300 from 90.01c")])
        self.assertEqual(st(cap("ALL:90.01:0", "ALL.ask:90.01:300")), [pw.PASS])
        self.assertEqual([r[0] for r in one("ALL.ask:90.01:5")], [pw.FAIL])            # a probe lot
        self.assertEqual([r[0] for r in one("ALL.asks:90.01:300")], [pw.FAIL])         # no such side
        self.assertEqual([r[0] for r in one("ALL.asks:90.01:300", auto=False)], [pw.WARN])

    def test_tune_stamps_the_wave_added_and_the_report_lists_every_lever(self):
        """the bot's UNWIND_ONLY_WAVES covers only waves added before it (the tune
        writes wave_added); Step 7 (Jack 2026-11-08: "make sure to provide a table of
        the presets of all the parameters to tune, be thorough")"""
        w = {"series": ["KXGOOD"], "near": ["KXNEAR"], "since": "2026-11-09T00:00:00Z", "port": 8790,
             "dir": "pvd-watch-w", "scan_size": 200, "budget": 50000, "stop_cap": None, "preset": "default",
             "tune": list(pw.PRESETS["default"]) + ["--pin", "KXGOOD-X:200"], "near_tune": list(pw.PRESETS["near"]),
             "near_scan": {"live": 80, "dead": 120, "decided": 300}, "enabled": True,
             "added": "2026-11-09T01:00:00Z"}
        cmd = pw.tune_cmd("w", w, False)
        self.assertEqual(cmd[cmd.index("--wave-added") + 1], "2026-11-09T01:00:00Z")
        self.assertNotIn("--wave-added", pw.tune_cmd("w", dict(w, added=None), False))
        txt = "\n".join(pw.param_table("w", w))
        for flag, *_r in pw.LEVERS:
            self.assertEqual(txt.count(f"| `{flag}` |"), 2, flag)    # main and near
        self.assertIn("| `--side-cap` | not set: none: sides tying up 90c+ quote like any other |", txt)
        self.assertIn("| `--pin` | KXGOOD-X:200 |", txt)
        self.assertIn("| `--cheap-tiers` | 2:10,5:5 |", txt)
        for nm, _mk in pw.BOT_PARAM_LINES:
            self.assertIn(f"| {nm} |", txt)
        self.assertIn("| close clamp | on -- the side that reduces a position ... |", txt)
        self.assertIn("| daily-loss halt ($ of P&L today) | 5000 |", txt)
        self.assertIn("| switch HALT | off |", txt)

    def test_every_stepping_wave_steps_by_the_need(self):
        """Jack 2026-12-23: "Don't step up by just 500, step up the amount needed up to 2.5"."""
        w = {"series": ["KXGOOD"], "near": [], "since": "2026-11-09T00:00:00Z", "port": 8790, "dir": "pvd-watch-w",
             "tune": ["--cap-usd", "1000", "--cap-usd-step", "500"], "added": None}
        val = lambda cmd: [cmd[i + 1] for i, x in enumerate(cmd) if x == "--cap-usd-step-aim"]
        self.assertEqual(val(pw.tune_cmd("w", w, False)), ["1.2"])
        self.assertEqual(val(pw.tune_cmd("w", dict(w, tune=["--cap-usd", "1000"]), False)), [])  # it never steps
        for own in ("1.1", "0"):
            self.assertEqual(val(pw.tune_cmd("w", dict(w, tune=w["tune"] + ["--cap-usd-step-aim", own]), False)), [own])
        self.assertNotIn("--cap-usd-step-aim", w["tune"])                       # the registry is not written
        with mock.patch.object(pw, "STEP_AIM_DEFAULT", 0.0):
            self.assertEqual(val(pw.tune_cmd("w", w, False)), [])

    def test_every_wave_paces_off_under_the_default(self):
        """P4 (Jack 2026-12-03, "build P2, 4, 6"): "The wave pacer's rule (off after two reads
        under $0.75) runs for every family paced against the $1 floor, and it reports what it
        did instead of asking". A main group that names no --pace-off runs PACE_OFF_DEFAULT."""
        w = {"series": ["KXGOOD"], "near": ["KXNEAR"], "since": "2026-11-09T00:00:00Z", "port": 8790,
             "dir": "pvd-watch-w", "scan_size": 200, "budget": 50000, "stop_cap": None, "preset": "default",
             "tune": list(pw.PRESETS["default"]), "near_tune": list(pw.PRESETS["near"]),
             "near_scan": {"live": 80, "dead": 120, "decided": 300}, "enabled": True,
             "added": "2026-11-09T01:00:00Z"}
        val = lambda cmd: [cmd[i + 1] for i, x in enumerate(cmd) if x == "--pace-off"]
        self.assertEqual(pw.PACE_OFF_DEFAULT, 0.75)
        self.assertEqual(val(pw.tune_cmd("w", w, False)), ["0.75"])
        self.assertEqual(val(pw.tune_cmd("w", w, True, group="near")), [])     # the near group: not paced
        # a wave's own value wins, 0 keeps it out; the registry is not written
        for own in ("0.5", "0"):
            ww = dict(w, tune=list(w["tune"]) + ["--pace-off", own])
            self.assertEqual(val(pw.tune_cmd("w", ww, False)), [own])
        self.assertNotIn("--pace-off", w["tune"])
        with mock.patch.object(pw, "PACE_OFF_DEFAULT", 0.0):
            self.assertEqual(val(pw.tune_cmd("w", w, False)), [])
        # the report says what each group runs
        txt = "\n".join(pw.param_table("w", w))
        self.assertIn("| `--pace-off` | not set: $0.75, every wave's default (PVD_PACE_OFF_DEFAULT; "
                      "`setarg w pace-off 0` keeps this wave out) |", txt)
        self.assertIn("| `--pace-off` | not set: off: the near group is not paced |", txt)
        txt = "\n".join(pw.param_table("w", dict(w, tune=list(w["tune"]) + ["--pace-off", "0"])))
        self.assertIn("| `--pace-off` | 0 |", txt)

    def test_scope(self):
        cs = pw.scope_checks(["KXGOOD", "KXONE", "KXCCLA", "KXTV", "KXNEW"], ["KXNEAR"], detect(), auto=True)
        by = {c[1]: c[0] for c in cs}
        self.assertEqual(by["scope KXGOOD"], pw.PASS)
        self.assertEqual(by["scope KXNEAR"], pw.PASS)
        self.assertEqual(by["scope KXONE"], pw.FAIL)        # 1 event: not a wave
        self.assertEqual(by["scope KXCCLA"], pw.FAIL)       # company KPI
        self.assertEqual(by["scope KXTV"], pw.FAIL)         # CHECK: Jack's call
        self.assertEqual(by["scope KXNEW"], pw.FAIL)        # not in the detector output

    def test_legacy_passes_are_reported(self):
        with open(pw.TASK_CMD, "w", encoding="utf-8") as fh:
            fh.write('echo ===== %date% %time% pass 4: 2028 band >> "%LOG%"\n'
                     '"%PY%" "%KL%\\pvd_wave_tune.py" --series %W28% --no-halts --size-mult 1.5 '
                     '--series-tier KXDPRESPRIMARY:bid:2:135 --cheap-tiers 2:20 --write >> "%LOG%" 2>&1\n')
        (row,) = pw.legacy_checks()
        self.assertIn("--no-halts", row[2])
        self.assertIn("x135", row[2])


class ReportEmailTests(unittest.TestCase):
    """report --email (Jack 2026-11-08: "send me a test email report for wave-tool")."""

    TEXT = "\n".join([
        "# Wave `w` -- parameters (2026-11-09 02:30Z)",
        "",
        "## Listing",
        "- Series (2): KXA, KXB",
        "  - pacing 2h: 3",
        "- listed now **4** markets",
        "",
        "| status | check | detail |",
        "|---|---|---|",
        "| PASS | sweep breaker | on <fast> |",
        "| FAIL | 90c+ side cap | `--side-cap ALL:90:1` |",
        "",
        "1. Size: `--size-mult`",
        "2. Breakers",
    ])

    def test_html(self):
        h = pw.md_to_html(self.TEXT, banner="TEST -- by hand")
        self.assertIn("TEST -- by hand", h)
        self.assertIn(">Wave <code", h)
        self.assertIn("<h2 ", h)
        self.assertIn("<b>4</b>", h)
        self.assertIn("margin-left:16px", h)                     # the nested item
        self.assertEqual(h.count("<tr>"), 3)                       # head + 2 rows, no separator row
        self.assertIn("on &lt;fast&gt;", h)                        # escaped
        self.assertIn("color:#b91c1c", h)                          # FAIL in red
        self.assertIn("--side-cap ALL:90:1</code>", h)
        self.assertEqual(h.count("<ol "), 1)
        self.assertEqual(h.count("<ul "), 1)

    def test_subject(self):
        now = datetime(2026, 11, 9, 2, 30, tzinfo=timezone.utc)
        s = pw.report_subject("w", {"preflight": "PASS", "quoted": 3, "listed": 5, "rate": 120.4,
                                    "pickoffs": 1, "pickoffs_usd": 40}, now, test=True)
        self.assertEqual(s, "[TEST] Wave w report 11/08 9:30 PM ET: preflight PASS, quoting 3 of 5, "
                            "est $120/day, 1 pick-off flagged ($40)")
        s = pw.report_subject("w", {"preflight": "FAIL", "pickoffs": 0}, now)
        self.assertEqual(s, "Wave w report 11/08 9:30 PM ET: preflight FAIL, dashboard down, 0 pick-offs flagged")

    def test_send(self):
        sent = []

        class FakeAlerter:
            enabled = True

            def send_message(self, body, subject="", html=None):
                sent.append((body, subject, html))
                return True
        old = pw._report_alerter
        pw._report_alerter = lambda: FakeAlerter()
        try:
            with redirect_stdout(io.StringIO()):
                rc = pw.send_report_email("w", self.TEXT, {"preflight": "PASS"}, test=True)
            self.assertEqual(rc, 0)
            (body, subj, html), = sent
            self.assertEqual(body, self.TEXT)
            self.assertTrue(subj.startswith("[TEST] Wave w report "))
            self.assertIn("<table", html)
            self.assertIn("sent by hand", html)
            FakeAlerter.enabled = False
            with redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(pw.send_report_email("w", self.TEXT, {}), 1)
            self.assertEqual(len(sent), 1)                           # nothing more sent
        finally:
            pw._report_alerter = old


class AutoAddTests(unittest.TestCase):
    def setUp(self):
        write_bot()
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {}}, fh)
        self.det = os.path.join(TMP, "detect.json")
        with open(self.det, "w", encoding="utf-8") as fh:
            json.dump(detect(), fh)

    def add(self, *argv):
        ap = argparse.Namespace(name="w1108-x", series="", since="2026-11-08T04:30:00Z", go_live=None, port=8790,
                                budget=50000.0, scan_size=200, stop_cap=None, preset="default", tune_extra=None,
                                near="", near_live=80, near_dead=120, note="auto", replace=False, auto=True,
                                detect=self.det)
        for k, v in argv:
            setattr(ap, k, v)
        with redirect_stdout(io.StringIO()) as out:
            rc = pw.cmd_add(ap)
        return rc, out.getvalue(), pw.load()["waves"]

    def test_a_clean_wave_is_added(self):
        rc, out, waves = self.add(("series", "KXGOOD"), ("near", "KXNEAR"))
        self.assertEqual(rc, 0, out)
        self.assertIn("w1108-x", waves)

    def test_a_failed_gate_writes_nothing(self):
        for argv in ([("series", "KXGOOD,KXONE")],                 # a 1-event series
                     [("series", "KXGOOD"), ("preset", "2028")],   # Jack-only preset
                     [("series", "KXGOOD"), ("budget", 90000.0)],
                     [("series", "KXGOOD"), ("tune_extra", "--no-halts")]):
            rc, out, waves = self.add(*argv)
            self.assertEqual(rc, 1, argv)
            self.assertIn("NOT ADDED", out)
            self.assertEqual(waves, {}, argv)
        open(os.path.join(INC, "HALT"), "w").close()
        rc, out, waves = self.add(("series", "KXGOOD"))
        self.assertEqual((rc, waves), (1, {}))


def fill(t, side, n, px, pb, ts_off=600, fid=None):
    pa = pb + n if side == "bid" else pb - n
    return {"ts": time.time() - ts_off, "ticker": t, "our_book_side": side, "count": n, "yes_price_cents": px,
            "pos_before": pb, "pos_after": pa, "fill_id": fid or f"{t}-{side}-{px}-{n}"}


def book(bids, asks):
    """bids / asks in YES cents -> an orderbook_fp response (asks as NO bids)."""
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.4f}", str(q)] for p, q in bids],
                             "no_dollars": [[f"{(100 - p) / 100:.4f}", str(q)] for p, q in asks]}}


class PickoffTests(unittest.TestCase):
    def setUp(self):
        write_bot(own_pos={"KXHOUSERACE-IN04-28-D": 1273})
        reg = {"waves": {"wtest": {"series": ["KXWAVE"], "since": "2026-11-08T00:00:00Z", "go_live": "2026-11-08T00:00:00Z",
                                   "port": 8790, "dir": "pvd-watch-wtest", "scan_size": 200, "budget": 0,
                                   "stop_cap": None, "preset": "default", "tune": list(pw.PRESETS["default"]),
                                   "near": [], "near_tune": list(pw.PRESETS["near"]), "enabled": True}}}
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump(reg, fh)
        with open(pw.LIST, "w", encoding="utf-8") as fh:
            json.dump({"markets": {"KXHOUSERACE-IN04-28-D": {"event": "KXHOUSERACE-IN04-28", "stop": "2026-12-01T00:00:00Z"}}}, fh)
        with open(pw.TASK_CMD, "w", encoding="utf-8") as fh:
            fh.write("set W28=KXHOUSERACE,KXDPRESPRIMARY\n")
        day = datetime.now(timezone.utc).date().isoformat()
        fills = [fill("KXHOUSERACE-IN04-28-D", "bid", 1273, 40.0, 0),          # baited: book back at 4-7
                 fill("KXWAVE-A-1", "ask", 300, 60.0, 0),                       # 30c against us
                 fill("KXWAVE-B-1", "bid", 200, 10.0, 0),                       # fine: 1c against
                 fill("KXWAVE-A-1", "bid", 300, 50.0, -300, ts_off=300),        # REDUCING: not counted
                 fill("KXOTHER-X", "bid", 500, 50.0, 0)]                        # not a wave market
        with open(os.path.join(INC, f"fills_{day}.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(f) for f in fills) + "\n")
        BOOKS.clear()
        BOOKS["KXHOUSERACE-IN04-28-D"] = book([(3.9, 500), (40.0, 1)], [(7.1, 400)])   # our 40c... and a 1-lot
        BOOKS["KXWAVE-A-1"] = book([(89, 100)], [(91, 100)])
        BOOKS["KXWAVE-B-1"] = book([(8.5, 100)], [(9.5, 100)])
        ORDERS[:] = [{"ticker": "KXHOUSERACE-IN04-28-D", "side": "yes", "action": "buy",
                      "yes_price_dollars": "0.4000", "remaining_count_fp": "1"}]     # OUR 40c bid: taken out
        if os.path.exists(os.environ["PVD_PICKOFF_STATE"]):
            os.remove(os.environ["PVD_PICKOFF_STATE"])

    def args(self, **kw):
        a = argparse.Namespace(name="all", hours=6.0, min_c=5.0, min_usd=25.0, series_trip=3, act=False,
                               update_state=True, top=10, json=os.path.join(TMP, "po.json"))
        for k, v in kw.items():
            setattr(a, k, v)
        return a

    def test_flags_adding_fills_marked_without_our_orders(self):
        with redirect_stdout(io.StringIO()):
            rc = pw.cmd_pickoffs(self.args())
        self.assertEqual(rc, 3)
        res = json.load(open(os.path.join(TMP, "po.json")))
        got = {g["ticker"]: g for g in res["rows"]}
        self.assertNotIn("KXOTHER-X", got)
        hr = got["KXHOUSERACE-IN04-28-D"]
        self.assertEqual(hr["ext_bid"], 3.9)              # our 40c bid is not the market
        self.assertAlmostEqual(hr["mark_c"], 5.5)
        self.assertTrue(hr["flag"])
        self.assertAlmostEqual(hr["adverse_usd"], 1273 * 34.5 / 100, places=2)
        self.assertEqual(hr["wave"], "2028 election wave (pass 4)")
        self.assertFalse(hr["registry"])
        a = got["KXWAVE-A-1"]
        self.assertEqual((a["contracts"], a["flag"]), (300, True))   # the reducing buy is left out
        self.assertFalse(got["KXWAVE-B-1"]["flag"])
        # the state remembers them: a second run has nothing new
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pw.cmd_pickoffs(self.args()), 0)

    def test_act_pins_a_registry_market_at_base_only(self):
        pw.run_one = lambda cmd, env=None, tail=4: 0        # no real re-tune
        with redirect_stdout(io.StringIO()):
            pw.cmd_pickoffs(self.args(act=True))
        tune = pw.load()["waves"]["wtest"]["tune"]
        self.assertIn("KXWAVE-A-1:200", pw._vals(tune, "--pin"))
        self.assertNotIn("KXHOUSERACE-IN04-28-D:200", " ".join(tune))     # legacy: hand edit only
        res = json.load(open(os.path.join(TMP, "po.json")))
        self.assertEqual([x["ticker"] for x in res["acted"]], ["KXWAVE-A-1"])

    def test_series_trip_pins_its_markets_never_the_series(self):
        # Jack 2026-12-11: "keep the 3 per-strike pins. that should be the general rule"
        # -- three flagged strikes in one series pin those three, the series keeps quoting
        day = datetime.now(timezone.utc).date().isoformat()
        with open(os.path.join(INC, f"fills_{day}.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(fill(t, "ask", 300, 60.0, 0))
                               for t in ("KXWAVE-A-1", "KXWAVE-C-1", "KXWAVE-D-1")) + "\n")
        for t in ("KXWAVE-A-1", "KXWAVE-C-1", "KXWAVE-D-1"):
            BOOKS[t] = book([(89, 100)], [(91, 100)])                 # 30c against us each
        pw.run_one = lambda cmd, env=None, tail=4: 0                    # no real re-tune
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pw.cmd_pickoffs(self.args(act=True)), 3)
        res = json.load(open(os.path.join(TMP, "po.json")))
        self.assertEqual([t_["series"] for t_ in res["series_trips"]], ["KXWAVE"])   # still a trip
        tune = pw.load()["waves"]["wtest"]["tune"]
        self.assertEqual(sorted(pw._vals(tune, "--pin")), ["KXWAVE-A-1:200", "KXWAVE-C-1:200", "KXWAVE-D-1:200"])
        self.assertEqual(pw._vals(tune, "--pin-series"), [])
        self.assertEqual(sorted(x.get("ticker") for x in res["acted"]), ["KXWAVE-A-1", "KXWAVE-C-1", "KXWAVE-D-1"])
        self.assertNotIn("S:KXWAVE", json.load(open(os.environ["PVD_PICKOFF_STATE"])).get("acted") or {})

    def test_external_touch_and_adding_count(self):
        self.assertEqual(pw.external_touch([[5.9, 100.0], [6.0, 30.0]], [[93.9, 50.0], [90.0, 10.0]],
                                           [("bid", 6.0, 30.0)]), (5.9, 6.1))
        self.assertEqual(pw.adding_count({"pos_before": 0, "pos_after": 200}), 200)
        self.assertEqual(pw.adding_count({"pos_before": -100, "pos_after": 150}), 150)
        self.assertEqual(pw.adding_count({"pos_before": 300, "pos_after": 100}), 0)


def rtf(t, d, px, pb, ts, avg=0.0):
    """a fill moving the YES position by d at px (YES cents), at unix time ts"""
    return {"ts": ts, "ticker": t, "yes_price_cents": px, "pos_before": pb, "pos_after": pb + d,
            "avg_before": avg, "our_book_side": "bid" if d > 0 else "ask", "count": abs(d),
            "fill_id": f"{t}-{ts}-{d}"}


class RoundTripTests(unittest.TestCase):
    """Jack 2026-11-20: "Yes, add it" -- alert on a wave market's round-trip losses ($25+
    in 24 h). AZ Kelly lost ~$79 in four trips 11/19-11/20 with no pick-off flag: the
    adding fills were under 5c / $25 against us and the loss was on the closing fill."""
    T = "KXWAVE-RT-1"

    def test_legs_lifo_both_in_window(self):
        t0 = 1000.0
        fills = [rtf(self.T, -200, 7.4, 200, 1100, avg=12.0),    # closes a lot from before t0: an unwind
                 rtf(self.T, -200, 5.9, 0, 1200),                 # short 200 @5.9 ...
                 rtf(self.T, 200, 11.0, -200, 1300),              # ... bought back @11: -$10.20
                 rtf(self.T, 750, 12.0, 0, 1400),
                 rtf(self.T, -750, 5.2, 750, 1500)]               # bought 750 @12, sold @5.2: -$51
        legs = pw.roundtrip_legs(fills, t0)[self.T]
        self.assertEqual([(g["dir"], g["contracts"], g["usd"]) for g in legs],
                         [("short", 200, -10.2), ("long", 750, -51.0)])

    def test_newest_lot_closes_first_and_old_inventory_never_counts(self):
        fills = [rtf(self.T, 200, 12.0, 200, 1100, avg=30.0),    # held 200 from before; adds 200 @12
                 rtf(self.T, -200, 7.0, 400, 1200),               # closes the NEW lot: -$10
                 rtf(self.T, -200, 6.0, 200, 1300)]               # closes the old lot: not a round trip
        legs = pw.roundtrip_legs(fills, 1000.0)[self.T]
        self.assertEqual([(g["open_c"], g["close_c"], g["usd"]) for g in legs], [(12.0, 7.0, -10.0)])

    def test_flip_and_log_order_and_chain_break(self):
        fills = [rtf(self.T, 300, 10.0, 0, 1100),
                 rtf(self.T, -500, 8.0, 300, 1200),               # closes 300 (-$6), opens short 200 @8
                 rtf(self.T, 180, 9.0, -200, 1301),               # logged before the 20 with an EARLIER ts:
                 rtf(self.T, 20, 9.0, -20, 1300),                 # the log order is the chain (-$2 together)
                 rtf(self.T, -100, 50.0, 500, 1400)]              # a break (500, not 0): a lot from before
        legs = pw.roundtrip_legs(fills, 1000.0)[self.T]
        self.assertEqual([g["usd"] for g in legs], [-6.0, -1.8, -0.2])

    def _write(self, fills):
        day = datetime.now(timezone.utc).date().isoformat()
        with open(os.path.join(INC, f"fills_{day}.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(f) for f in fills) + "\n")

    def setUp(self):
        write_bot(own_pos={})
        reg = {"waves": {"wtest": {"series": ["KXWAVE"], "since": "2026-11-08T00:00:00Z", "go_live": "2026-11-08T00:00:00Z",
                                   "port": 8790, "dir": "pvd-watch-wtest", "scan_size": 200, "budget": 0,
                                   "stop_cap": None, "preset": "default", "tune": list(pw.PRESETS["default"]),
                                   "near": [], "near_tune": list(pw.PRESETS["near"]), "enabled": True}}}
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump(reg, fh)
        with open(pw.LIST, "w", encoding="utf-8") as fh:
            json.dump({"markets": {}}, fh)
        BOOKS.clear()
        ORDERS[:] = []
        if os.path.exists(os.environ["PVD_PICKOFF_STATE"]):
            os.remove(os.environ["PVD_PICKOFF_STATE"])
        now = time.time()
        # 8-10 h ago: outside the 6 h pick-off window, inside the 24 h round-trip one
        self.fills = [rtf(self.T, 750, 12.0, 0, now - 10 * 3600), rtf(self.T, -750, 5.2, 750, now - 9 * 3600),
                      rtf("KXOTHER-X", 500, 50.0, 0, now - 9 * 3600), rtf("KXOTHER-X", -500, 10.0, 500, now - 8 * 3600)]
        self._write(self.fills)

    def args(self, **kw):
        a = argparse.Namespace(name="all", hours=6.0, min_c=5.0, min_usd=25.0, series_trip=3, act=False,
                               update_state=True, top=10, json=os.path.join(TMP, "rt.json"),
                               rt_hours=24.0, rt_usd=25.0)
        for k, v in kw.items():
            setattr(a, k, v)
        return a

    def test_alerts_once_then_on_another_25(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pw.cmd_pickoffs(self.args()), 3)
        rt = json.load(open(os.path.join(TMP, "rt.json")))["roundtrips"]
        self.assertEqual([g["ticker"] for g in rt["flagged"]], [self.T])     # not a wave market: left out
        self.assertEqual((rt["new"][0]["net_usd"], rt["new"][0]["legs"]), (-51.0, 1))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pw.cmd_pickoffs(self.args()), 0)                 # remembered
        now = time.time()
        more = [rtf(self.T, -200, 5.0, 0, now - 7 * 3600), rtf(self.T, 200, 10.0, -200, now - 7 * 3600 + 60)]
        self._write(self.fills + more)                                        # -$10 more: under another $25
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pw.cmd_pickoffs(self.args()), 0)
        more += [rtf(self.T, 300, 10.0, 0, now - 7 * 3600 + 120), rtf(self.T, -300, 5.0, 300, now - 7 * 3600 + 180)]
        self._write(self.fills + more)                                        # -$15 more: -$76, $25 past -$51
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pw.cmd_pickoffs(self.args()), 3)
        rt = json.load(open(os.path.join(TMP, "rt.json")))["roundtrips"]
        self.assertEqual(rt["new"][0]["net_usd"], -76.0)

    def test_off_switch(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pw.cmd_pickoffs(self.args(rt_usd=0.0)), 0)
        self.assertTrue(json.load(open(os.path.join(TMP, "rt.json")))["roundtrips"]["off"])

    def test_report_namespace_without_rt_args(self):
        rt = pw.roundtrip_scan(argparse.Namespace(name="all"), pw.load())
        self.assertEqual((rt["hours"], rt["min_usd"]), (24.0, 25.0))


class SetargTests(unittest.TestCase):
    def test_unset_one_pin_of_several(self):
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"w": {"series": ["S"], "tune": ["--pin", "A:200", "--pin", "B:200"]}}}, fh)
        with redirect_stdout(io.StringIO()):
            pw.cmd_setarg(argparse.Namespace(name="w", flag="pin", value="A:200", unset=True, group="main"))
        self.assertEqual(pw.load()["waves"]["w"]["tune"], ["--pin", "B:200"])


class StopTests(unittest.TestCase):
    def test_stop_moves_live_entries_and_disables(self):
        pw.SCAN_LOCK = os.path.join(TMP, "scan.lock")
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"w": {"series": ["KXA"], "near": ["KXN"], "enabled": True}}}, fh)
        with open(pw.LIST, "w", encoding="utf-8") as fh:
            json.dump({"markets": {"KXA-1-X": {"stop": "2099-01-01T00:00:00Z"},
                                   "KXN-1-X": {"stop": "2099-01-01T00:00:00Z"},
                                   "KXA-2-X": {"stop": "2001-01-01T00:00:00Z"},
                                   "KXB-1-X": {"stop": "2099-01-01T00:00:00Z"}}}, fh)
        write_bot(own_pos={"KXA-1-X": 50})
        with redirect_stdout(io.StringIO()) as out:
            pw.cmd_stop(argparse.Namespace(name="w", reason="test", dry_run=False))
        d = json.load(open(pw.LIST, encoding="utf-8"))
        self.assertEqual(sorted(d["markets"]), ["KXA-2-X", "KXB-1-X"])
        self.assertEqual(sorted(d["stopped"]), ["KXA-1-X", "KXN-1-X"])
        self.assertIn("1 held position(s) ride", out.getvalue())
        self.assertFalse(pw.load()["waves"]["w"]["enabled"])
        self.assertFalse(os.path.exists(pw.SCAN_LOCK))


class PagesTests(unittest.TestCase):
    """Jack 2026-12-08, of "Build the keepalive change so a wave's page comes up by itself
    while that wave has a live period?": "Yes, build it". w1119-inx's page (:8784) was on
    the keepalive's off list from 11/27 and its $1-floor resize failed every pass; `pages`
    tells the keepalive which waves have list entries in a running period (stop's test)."""

    REG = {"waves": {
        "w-a": {"series": ["KXA"], "near": ["KXN"], "port": 8784, "enabled": True},
        "w-b": {"series": ["KXB"], "port": 8781, "enabled": False},
        "w-c": {"series": ["KXC"], "port": 8790},
        "w-d": {"series": ["KXD"], "port": 8779, "enabled": True}}}
    MARKETS = {"KXA-26DEC09-T1": {"stop": "2026-12-10T05:00:00Z"},
               "KXA-26DEC09-T2": {"stop": "2026-12-11T05:00:00Z"},
               "KXN-26DEC09-X": {"stop": "2026-12-09T05:00:00Z"},
               "KXA-26NOV22-T1": {"stop": "2026-11-22T05:00:00Z"},    # an ended period
               "KXC-1-X": {"size": 300},                               # no stop: not a period
               "KXB-1-X": {"stop": "2026-12-10T05:00:00Z"},            # a disabled wave's
               "KXD-1-X": {"stop": "2026-12-08T23:00:00Z"},            # ended an hour ago
               "KXZ-1-X": {"stop": "2026-12-10T05:00:00Z"},            # no wave's series
               "KXAB-1-X": {"stop": "2026-12-10T05:00:00Z"},           # a longer series, not KXA
               "KXA-junk": "not an entry"}
    NOW = "2026-12-09T00:00:00Z"

    def test_live_counts_are_the_waves_entries_whose_stop_is_ahead(self):
        rows = pw.live_counts(self.REG, self.MARKETS, self.NOW)
        self.assertEqual(rows, {"w-a": (8784, 3, "2026-12-11T05:00:00Z"),
                                "w-c": (8790, 0, ""),
                                "w-d": (8779, 0, "")})
        # a stop exactly now has ended (stop's own test: stop > now)
        self.assertEqual(pw.live_counts(self.REG, {"KXD-1-X": {"stop": self.NOW}}, self.NOW)["w-d"][1], 0)
        self.assertEqual(pw.live_counts({"waves": {}}, self.MARKETS, self.NOW), {})

    def _write(self, markets):
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump(self.REG, fh)
        with open(pw.LIST, "w", encoding="utf-8") as fh:
            if isinstance(markets, str):
                fh.write(markets)
            else:
                json.dump({"markets": markets}, fh)

    def test_pages_prints_one_line_a_wave_by_port(self):
        self._write(self.MARKETS)
        with mock.patch.object(pw, "now_z", return_value=self.NOW), \
                redirect_stdout(io.StringIO()) as out:
            rc = pw.cmd_pages(argparse.Namespace())
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue().splitlines(),
                         ["8779 w-d 0 -", "8784 w-a 3 2026-12-11T05:00:00Z", "8790 w-c 0 -"])
        # the keepalive's own parse of a line
        import re
        for line in out.getvalue().splitlines():
            self.assertRegex(line, r"^(\d+)\s+(\S+)\s+(\d+)\s+(\S+)$")
        self.assertIsNone(re.search(r"\s{2,}", out.getvalue()))

    def test_an_unreadable_list_exits_2_and_prints_no_lines(self):
        for bad in ("{not json", None):
            with self.subTest(bad=bad):
                if bad is None:
                    if os.path.exists(pw.LIST):
                        os.remove(pw.LIST)
                    with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
                        json.dump(self.REG, fh)
                else:
                    self._write(bad)
                with redirect_stdout(io.StringIO()) as out, \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    rc = pw.cmd_pages(argparse.Namespace())
                self.assertEqual(rc, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("cannot read the wave list", err.getvalue())

    def test_pages_is_a_command(self):
        self._write(self.MARKETS)
        with mock.patch.object(sys, "argv", ["pvd_waves.py", "pages"]), \
                mock.patch.object(pw, "now_z", return_value=self.NOW), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pw.main(), 0)
        self.assertIn("8784 w-a 3 2026-12-11T05:00:00Z", out.getvalue())


class DarkcheckTests(unittest.TestCase):
    """Jack 2026-11-11: "ELI5 why market-wave didnt autoquote last night, and what
    needs to be fixed so that never happens again" -> "yes build all 3. make no
    mistakes, this is serious". The 11/11 relight listed 724 markets that the
    old-wave lock kept dark; darkcheck compares the list with Kalshi."""

    def setUp(self):
        write_bot()
        self.now = datetime.now(timezone.utc)
        z = lambda h: (self.now - __import__("datetime").timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.z = z
        sw = os.path.join(INC, "UNWIND_ONLY_WAVES")
        open(sw, "w").close()
        t_sw = self.now.timestamp() - 3 * 86400
        os.utime(sw, (t_sw, t_sw))
        stop = z(-48)
        L = {
            "KXAAA-28-A": {"stop": stop, "period_start": z(2)},                           # old wave, flat: LOCK
            "KXAAA-28-B": {"stop": stop, "period_start": z(2), "wave_added": z(1)},       # stamped, two-sided
            "KXCCC-28-C": {"stop": stop, "period_start": z(2), "wave_added": z(1)},       # stamped, dark: selection
            "KXAAA-28-D": {"stop": stop, "period_start": z(2), "price_min": 99, "price_max": 1,
                           "tpause": {"mode": "off", "pc": 0}},                             # paused: on purpose
            "KXBBB-28-E": {"stop": stop, "period_start": z(2)},                           # old wave, held
            "KXBBB-28-F": {"stop": stop, "period_start": z(0.05)},                        # 3 min old: too new
            "KXBBB-28-G": {"stop": z(1), "period_start": z(30)},                          # ended
            "KXBBB-28-H": {"stop": stop, "period_start": z(2), "wave_added": z(1)},       # one side
            "KXBBB-28-I": {"stop": stop, "period_start": z(2)},                           # old wave, flat: LOCK
        }
        with open(pw.LIST, "w", encoding="utf-8") as fh:
            json.dump({"markets": L}, fh)
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"wtest": {"series": ["KXAAA"], "near": [], "since": z(30), "enabled": True,
                                           "tune": list(pw.PRESETS["default"]), "port": 8790,
                                           "dir": "pvd-watch-wtest", "added": z(1)}}}, fh)
        self.resting = {"KXAAA-28-B": {"bid", "ask"}, "KXBBB-28-H": {"bid"}}
        self.bot = {"started": self.now.timestamp() - 3600, "cycled": self.now.timestamp() - 30}

    def tearDown(self):
        sw = os.path.join(INC, "UNWIND_ONLY_WAVES")
        if os.path.exists(sw):
            os.remove(sw)

    def scan(self, **kw):
        a = argparse.Namespace(min_age=20.0)
        args = dict(now=self.now, resting=self.resting, own_pos={"KXBBB-28-E": 40.0},
                    selection={"KXCCC-28-C": "payout_floor"}, bot=self.bot, guards={}, statuses={},
                    holds={}, pauses={})
        args.update(kw)
        return pw.dark_scan(a, pw.load(), **args)

    def test_a_candidate_the_bot_buys_back_is_its_own_reason(self):
        # THE CANDIDATE UNWIND (2026-12-23): 16 flat DeSantis states rest nothing while he is bought
        # back (no asks, the bid under a 15c ceiling in a 20c book): the bot's decision, not a mystery
        p = os.path.join(INC, "corr_groups.json")
        L = json.load(open(pw.LIST, encoding="utf-8"))
        stop, on = self.z(-48), self.z(1)
        for t in ("KXRPRESPRIMARY-28TX-RDES", "KXRPRESPRIMARY-28TX-JDV"):
            L["markets"][t] = {"stop": stop, "period_start": self.z(2), "wave_added": on}
        json.dump(L, open(pw.LIST, "w", encoding="utf-8"))
        sel = {"KXRPRESPRIMARY-28TX-RDES": "selected", "KXRPRESPRIMARY-28TX-JDV": "selected"}
        kinds = lambda: {r["ticker"][-4:]: (r["kind"], r["reason"]) for r in self.scan(selection=sel)["dark_rows"]
                         if r["ticker"] in sel}
        self.assertEqual({k for k, _w in kinds().values()}, {"unexplained"})
        try:
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"generated_at": self.now.isoformat(),
                           "groups": {"person:2028:RDES": {"unwinding": True}, "person:2028:JDV": {}}}, fh)
            got = kinds()
        finally:
            os.remove(p)
        self.assertEqual(got["RDES"], ("bot", pw.PERSON_UNWIND_WHY))
        self.assertEqual(got["-JDV"][0], "unexplained")

    def test_a_market_sized_0_on_both_sides_names_what_sized_it(self):
        """12/27 20:03Z: 17 markets the pace rule had switched off read "both sides sized 0 (--side-cap)"
        (Jack: "Yes on dark alert")"""
        L = json.load(open(pw.LIST, encoding="utf-8"))
        zero = {"stop": self.z(-48), "period_start": self.z(2), "wave_added": self.z(1), "bid_size": 0, "ask_size": 0}
        off = lambda pc: {"set": {"bid_size": 0, "ask_size": 0}, "proj": pc, "why": f"pacing ${pc} this period"}
        L["markets"].update({
            "KXPOFF-28-A": dict(zero, pace_off=off(0.44)), "KXPOFF-28-B": dict(zero, pace_off=off(0.31)),
            "KXPOFF-28-C": dict(zero, pace_off={"reads": 1}),                       # one read: not the pace rule yet
            "KXPOFF-28-D": dict(zero, pre_off={"size": 40}), "KXPOFF-28-E": dict(zero, pinned="2026-12-27: 0 a side"),
            "KXPOFF-28-F": dict(zero, bid_size=300, pace_off={"reads": 1})})        # one side: not off
        json.dump(L, open(pw.LIST, "w", encoding="utf-8"))
        got = {r["ticker"][-1]: (r["kind"], r["reason"]) for r in self.scan()["dark_rows"]
               if r["ticker"].startswith("KXPOFF")}
        self.assertEqual({k for k, _w in (got[c] for c in "ABCDE")}, {"off"})
        self.assertIn("--pace-off", got["A"][1])
        self.assertEqual(got["A"], got["B"])                      # one text a cause: the alert groups by it
        self.assertIn("a side cap or the twin block", got["C"][1])
        self.assertIn("its multiple is 0", got["D"][1])
        self.assertIn("pinned at 0", got["E"][1])
        self.assertNotEqual(got["F"][0], "off")

    def test_it_sorts_every_listed_market_and_names_the_reason(self):
        res = self.scan()
        self.assertIsNone(res["deferred"])
        self.assertEqual((res["listed"], res["checked"], res["too_new"]), (8, 7, 1))
        self.assertEqual((res["two_sided"], res["one_sided"], res["dark"]), (1, 1, 5))
        kinds = {r["ticker"]: r["kind"] for r in res["dark_rows"]}
        self.assertEqual(kinds, {"KXAAA-28-A": "lock", "KXBBB-28-I": "lock", "KXCCC-28-C": "bot",
                                 "KXAAA-28-D": "off", "KXBBB-28-E": "held"})
        why = {r["ticker"]: r["reason"] for r in res["dark_rows"]}
        self.assertTrue(why["KXAAA-28-A"].startswith(pw.LOCK_REASON))
        self.assertTrue(why["KXCCC-28-C"].startswith("under the payout floor"))
        # a guard standing it aside (guard_skips) is the bot's own reason; selected with
        # no guard on record, or no record at all, is unexplained
        os.remove(os.path.join(INC, "UNWIND_ONLY_WAVES"))
        res = self.scan(selection={"KXAAA-28-A": "selected", "KXBBB-28-I": "selected"},
                        guards={"KXAAA-28-A": "cannot_qualify"})
        got = {r["ticker"]: (r["kind"], r["reason"]) for r in res["dark_rows"]}
        self.assertEqual(got["KXAAA-28-A"][0], "bot")
        self.assertTrue(got["KXAAA-28-A"][1].startswith("the bot's depth gate"))
        self.assertEqual(got["KXBBB-28-I"][0], "unexplained")
        self.assertEqual(self.scan(selection={})["dark_rows"][0]["kind"], "unexplained")
        # a market closed on Kalshi (settled, still listed until its old stop): nothing to
        # quote -- never an alert (11/11 14:17Z: 17 settled KXSTATELEG / KXPASEN texted)
        res = self.scan(selection={}, statuses={"KXAAA-28-A": "finalized", "KXBBB-28-I": "active"})
        got = {r["ticker"]: (r["kind"], r["reason"]) for r in res["dark_rows"]}
        self.assertEqual(got["KXAAA-28-A"], ("off", "closed on Kalshi (finalized): nothing to quote"))
        self.assertEqual(got["KXBBB-28-I"][0], "unexplained")

    def test_a_breaker_hold_on_the_event_is_the_bots_reason(self):
        """11/11 15:21Z: the sweep breaker held KXDPRESPRIMARY-28KY 600 s after ABES's
        200 ask filled; the 15:31Z check, seconds after the hold ended, texted 10 dark"""
        nts = self.now.timestamp()
        st = {"sweep_esc": {"KXCCC-28": {"n": 1, "hold_until": nts - 30, "reset_at": nts + 1800}},
              "sweep_until": {"KXOLD-1": nts - 3600},
              "toxic_halt_until": {"KXDDD-28-X|bid": nts + 600}}
        holds = pw.active_holds(st, nts)
        self.assertEqual(sorted(holds), ["KXCCC-28", "KXDDD-28-X|bid"])     # an hour-old one is gone
        self.assertEqual(pw.hold_for("KXCCC-28-C", holds)[0], "sweep_esc")
        self.assertEqual(pw.hold_for("KXDDD-28-X", holds)[0], "toxic_halt_until")
        self.assertIsNone(pw.hold_for("KXEEE-28-A", holds))
        res = self.scan(selection={"KXCCC-28-C": "selected"}, holds=holds)
        got = {r["ticker"]: (r["kind"], r["reason"]) for r in res["dark_rows"]}
        self.assertEqual(got["KXCCC-28-C"][0], pw.HOLD_KIND)
        self.assertTrue(got["KXCCC-28-C"][1].startswith("the bot's sweep_esc hold on its event"))

    def test_the_fairs_hold_on_a_whole_ladder_explains_its_dark_markets(self):
        """Jack 2026-12-18: "Build both fixes": the weekend yield hold takes every yield strike off at
        once, up to two days -- on purpose, so it never counts toward a WAVE-WIDE text."""
        nts, p = self.now.timestamp(), os.path.join(INC, "fx_event_fair.json")
        self.addCleanup(lambda: os.path.exists(p) and os.remove(p))
        os.remove(os.path.join(INC, "UNWIND_ONLY_WAVES"))
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"series": {"KXCCC": {"hold_until": nts + 7200, "hold_why": "S&P -0.71% since ..."},
                                  "KXAAA": {"hold_until": nts - 3600, "hold_why": "jump hold"},
                                  "KXBBB": {"hold_until": None}}}, fh)
        self.assertEqual(sorted(pw.fair_holds(nts)), ["KXCCC"])                  # an hour-old one is gone
        res = self.scan(selection={"KXCCC-28-C": "selected", "KXAAA-28-A": "selected"}, holds=None,
                        guards={"KXCCC-28-C": "fx_event_fair"})                  # holds read from the files
        got = {r["ticker"]: (r["kind"], r["reason"]) for r in res["dark_rows"]}
        self.assertEqual(got["KXCCC-28-C"][0], pw.HOLD_KIND)
        self.assertIn("holds the series out: S&P -0.71% since", got["KXCCC-28-C"][1])
        self.assertEqual(got["KXAAA-28-A"][0], "unexplained")
        for body in ("", "[]", '{"series": {"KXCCC": {"hold_until": "x"}}}'):
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(body)
            self.assertEqual(pw.fair_holds(nts), {}, body)

    def test_group_and_candidate_breaker_holds_explain_dark_markets(self):
        """Jack 2026-12-08: "Yes, build it". 18:45Z the group breaker held every bid of
        "US general elections" 20 min; 669 bid-only wave markets went dark, read as
        "selected, resting nothing" (its "GROUP\\tside" key never matched a ticker) and the
        19:03Z check texted DARK, WAVE-WIDE. The candidate breaker's holds were not read."""
        nts = self.now.timestamp()
        os.remove(os.path.join(INC, "UNWIND_ONLY_WAVES"))
        st = {"grp_hold": {"US general elections\tbid": nts + 600},
              "cand_hold": {"KXBBB\tI\task": nts - 60, "KXOLD\tX\tbid": nts - 3600}}
        holds = pw.active_holds(st, nts)
        self.assertEqual(sorted(holds), ["KXBBB\tI\task", "US general elections\tbid"])  # an hour-old one is gone
        group_of = lambda t: "US general elections" if t.startswith("KXAAA") else None
        cand_of = lambda t: ("KXBBB", "I") if t == "KXBBB-28-I" else None
        # the lookups map a ticker onto the bot's keys; nothing else matches them
        self.assertEqual(pw.hold_for("KXAAA-28-A", holds, group_of, cand_of)[2], "US general elections bids")
        self.assertEqual(pw.hold_for("KXBBB-28-I", holds, group_of, cand_of)[2], "I asks in KXBBB")
        self.assertIsNone(pw.hold_for("KXAAA-28-A", holds))
        self.assertIsNone(pw.hold_for("KXCCC-28-C", holds, group_of, cand_of))
        sel = {"KXAAA-28-A": "selected", "KXBBB-28-I": "selected", "KXCCC-28-C": "selected"}
        orig = pw.bot_hold_keys
        pw.bot_hold_keys = lambda: (group_of, cand_of)
        try:
            res = self.scan(selection=sel, holds=holds)
        finally:
            pw.bot_hold_keys = orig
        got = {r["ticker"]: (r["kind"], r["reason"]) for r in res["dark_rows"]}
        self.assertEqual(got["KXAAA-28-A"], (pw.HOLD_KIND, "the group breaker's hold on US general elections "
                                             "bids to " + datetime.fromtimestamp(nts + 600, timezone.utc)
                                             .strftime("%H:%MZ") + " (re-quotes when it ends)"))
        self.assertEqual(got["KXBBB-28-I"][0], pw.HOLD_KIND)                  # ended 1 min ago: re-placing
        self.assertTrue(got["KXBBB-28-I"][1].startswith("the candidate breaker's hold on I asks in KXBBB"))
        self.assertEqual(got["KXCCC-28-C"][0], "unexplained")                 # not in the group
        self.assertEqual(res["holds_now"], ["candidate breaker KXBBB I ask",
                                            "group breaker US general elections bid"])
        # the lookups come from the caller, else the bot -- loaded only when such a hold runs
        calls = []
        pw.bot_hold_keys = lambda: calls.append(1) or (None, None)
        try:
            self.scan(selection=sel, holds=pw.active_holds({"sweep_esc": {"KXCCC-28": nts + 60}}, nts))
            self.assertEqual(calls, [])
            res = self.scan(selection=sel, holds=holds)
            self.assertEqual(calls, [1])
            # a failed load leaves them unexplained, never explained
            self.assertEqual({r["kind"] for r in res["dark_rows"] if r["ticker"] in sel}, {"unexplained"})
            self.scan(selection=sel, holds=holds, hold_keys=(group_of, cand_of))
            self.assertEqual(calls, [1])
        finally:
            pw.bot_hold_keys = orig

    def test_kalshis_trading_pause_explains_dark_markets(self):
        """Jack 2026-12-08: "Yes, build it". Kalshi pauses trading every Thursday 03:00-05:00
        ET; the dark check texted DARK, WAVE-WIDE through it 8 times 11/12-12/03."""
        nts = self.now.timestamp()
        js = lambda overall, *off: {"trading_active": overall, "exchange_active": True,
                                    "exchange_index_statuses": [
                                        {"exchange_index": i, "trading_active": i not in off,
                                         "exchange_active": True} for i in range(4)]}
        self.assertEqual(pw.status_paused(js(True)), set())
        self.assertEqual(pw.status_paused(js(False)), {-1})
        self.assertEqual(pw.status_paused(js(True, 0, 1, 2, 3)), {-1})        # every shard off
        self.assertEqual(pw.status_paused(js(True, 3)), {3})
        self.assertIsNone(pw.status_paused(None))
        self.assertEqual(pw.exchange_pauses(nts, status=js(False)),
                         {-1: ("trading paused now (GET /exchange/status)", float("inf"))})
        self.assertEqual(pw.exchange_pauses(nts, status=None), {})           # unreadable: explains nothing
        # after the reopen, the bot's log of the pause covers DARK_HOLD_GRACE_MIN
        day = self.now.strftime("%Y-%m-%d")
        path = os.path.join(INC, f"exchange_pauses_{day}.jsonl")
        try:
            with open(path, "w", encoding="utf-8") as fh:
                for rec in ({"shard": 0, "ended": nts - 120, "closure": [nts - 7320, nts - 120]},
                            {"shard": 3, "ended": nts - 90, "closure": None},
                            {"shard": 2, "ended": nts - 3600, "closure": None}):
                    fh.write(json.dumps(rec) + "\n")
            got = pw.exchange_pauses(nts, status=js(True))
            self.assertEqual(sorted(got), [-1, 3])                             # a closure = the exchange
            self.assertTrue(got[-1][0].startswith("trading paused, resumed "))
            os.remove(path)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"shard": 3, "ended": nts - 90, "closure": None}) + "\n")
            self.assertEqual(sorted(pw.exchange_pauses(nts, status=js(True))), [3])
        finally:
            if os.path.exists(path):
                os.remove(path)
        os.remove(os.path.join(INC, "UNWIND_ONLY_WAVES"))
        sel = {"KXAAA-28-A": "selected", "KXBBB-28-I": "selected", "KXCCC-28-C": "payout_floor"}
        res = self.scan(selection=sel, pauses={-1: ("trading paused now (GET /exchange/status)", float("inf"))})
        got = {r["ticker"]: (r["kind"], r["reason"]) for r in res["dark_rows"]}
        self.assertEqual(got["KXAAA-28-A"], (pw.HOLD_KIND, "Kalshi's trading paused now (GET /exchange/status)"))
        self.assertEqual(got["KXCCC-28-C"][0], pw.HOLD_KIND)
        self.assertEqual(got["KXAAA-28-D"][0], "off")                         # on purpose stays on purpose
        self.assertEqual(got["KXBBB-28-E"][0], "held")
        # one shard: only its markets, and only where the market's shard was read
        res = self.scan(selection=sel, pauses={3: ("trading paused now", float("inf"))},
                        shards={"KXAAA-28-A": 3, "KXBBB-28-I": 0})
        got = {r["ticker"]: r["kind"] for r in res["dark_rows"]}
        self.assertEqual((got["KXAAA-28-A"], got["KXBBB-28-I"], got["KXCCC-28-C"]),
                         (pw.HOLD_KIND, "unexplained", "bot"))

    def test_no_verdict_right_after_a_restart_or_with_the_bot_down(self):
        res = self.scan(bot={"started": self.now.timestamp() - 120, "cycled": self.now.timestamp() - 10})
        self.assertIn("restarted", res["deferred"])
        self.assertEqual(res["dark_rows"], [])
        res = self.scan(bot={"started": self.now.timestamp() - 9000, "cycled": self.now.timestamp() - 1200})
        self.assertIn("not logged a cycle", res["deferred"])

    def test_act_retunes_a_registry_series_and_adopts_the_rest(self):
        res = self.scan()
        calls = []
        orig = pw.run_one
        pw.run_one = lambda cmd, env=None, tail=4: calls.append(cmd) or 0
        try:
            with redirect_stdout(io.StringIO()):
                dry = pw.dark_act(res, pw.load(), write=False)
                self.assertEqual(calls, [])
                done = pw.dark_act(res, pw.load(), write=True)
        finally:
            pw.run_one = orig
        self.assertEqual([(x["action"], x["series"]) for x in dry],
                         [("retuned", ["KXAAA"]), ("adopted", ["KXBBB"])])
        self.assertEqual([(x["action"], x["wave"], x["series"], x["markets"]) for x in done],
                         [("retuned", "wtest", ["KXAAA"], 1), ("adopted", done[1]["wave"], ["KXBBB"], 1)])
        # the retune runs the wave's own tune, on the dark series only, stamping wave_added
        self.assertEqual(len(calls), 2)
        self.assertIn("--wave-added", calls[0])
        self.assertEqual(calls[0][calls[0].index("--series") + 1], "KXAAA")
        # the adoption is a registry wave on the default preset, stamped by its tune
        w = pw.load()["waves"][done[1]["wave"]]
        self.assertTrue(done[1]["wave"].endswith("-adopt"))
        self.assertEqual((w["series"], w["preset"], w["tune"], w["enabled"]),
                         (["KXBBB"], "default", list(pw.PRESETS["default"]), True))
        self.assertEqual(calls[1][calls[1].index("--series") + 1], "KXBBB")
        self.assertIn("--wave-added", calls[1])

    def test_a_failed_preflight_adopts_nothing(self):
        res = self.scan()
        open(os.path.join(INC, "HALT"), "w").close()
        orig = pw.run_one
        pw.run_one = lambda cmd, env=None, tail=4: 0
        try:
            with redirect_stdout(io.StringIO()):
                done = pw.dark_act(res, pw.load(), write=True)
        finally:
            pw.run_one = orig
            os.remove(os.path.join(INC, "HALT"))
        self.assertEqual([x["action"] for x in done], ["retuned", "not adopted"])
        self.assertNotIn("adopt", " ".join(pw.load()["waves"]))

    def _twice(self, res1, res2=None, gap_min=20.0):
        """cmd_darkcheck on res1, then -- the state's previous check moved gap_min
        back -- on res2 (default res1); returns (rc1, rc2, output)."""
        st_path = os.path.join(TMP, "darkcheck_state.json")
        orig_scan, orig_state = pw.dark_scan, pw.DARK_STATE
        pw.DARK_STATE = st_path
        rcs = []
        try:
            a = argparse.Namespace(min_age=20.0, act=False, update_state=True, json=None)
            with redirect_stdout(io.StringIO()) as out:
                for i, res in enumerate((res1, res2 or res1)):
                    if i == 1:
                        st = json.load(open(st_path, encoding="utf-8"))
                        st["prev_at"] = datetime.fromtimestamp(time.time() - gap_min * 60, timezone.utc
                                                               ).strftime("%Y-%m-%dT%H:%M:%SZ")
                        json.dump(st, open(st_path, "w", encoding="utf-8"))
                    pw.dark_scan = lambda a_, reg, _r=res: json.loads(json.dumps(_r))
                    rcs.append(pw.cmd_darkcheck(a))
        finally:
            pw.dark_scan, pw.DARK_STATE = orig_scan, orig_state
            if os.path.exists(st_path):
                os.remove(st_path)
        return rcs[0], rcs[1], out.getvalue()

    def test_the_command_alerts_only_on_darkness_seen_twice(self):
        """Jack 2026-11-11: "stop false alarming" -- the first sight never alerts (--act
        gets its try); the old-wave lock still there at the next check does, once"""
        res = self.scan()
        rc1, rc2, out = self._twice(res)
        self.assertEqual((rc1, rc2), (0, 3), out)
        self.assertIn("ALERT 2", out)                 # the two lock markets, not the payout-floor one
        # ...and once only: a third look at the same markets says nothing new
        st_path = os.path.join(TMP, "darkcheck_state.json")
        orig_scan, orig_state = pw.dark_scan, pw.DARK_STATE
        pw.DARK_STATE = st_path
        try:
            a = argparse.Namespace(min_age=20.0, act=False, update_state=True, json=None)
            pw.dark_scan = lambda a_, reg: json.loads(json.dumps(res))
            ago = lambda m: datetime.fromtimestamp(time.time() - m * 60, timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ")
            with redirect_stdout(io.StringIO()):
                pw.cmd_darkcheck(a)
                for _ in range(2):
                    st = json.load(open(st_path, encoding="utf-8"))
                    st["prev_at"] = ago(20)
                    json.dump(st, open(st_path, "w", encoding="utf-8"))
                    rc = pw.cmd_darkcheck(a)
            self.assertEqual(rc, 0)
        finally:
            pw.dark_scan, pw.DARK_STATE = orig_scan, orig_state
            if os.path.exists(st_path):
                os.remove(st_path)
        # a previous check too old (or too recent) does not count: no alert
        self.assertEqual(self._twice(res, gap_min=90)[1], 0)
        self.assertEqual(self._twice(res, gap_min=2)[1], 0)
        # fixed by --act between the checks: no alert
        fixed = json.loads(json.dumps(res))
        fixed["dark_rows"] = [r for r in fixed["dark_rows"] if r["kind"] != "lock"]
        self.assertEqual(self._twice(res, fixed)[1], 0)

    def test_only_wave_wide_darkness_alerts_whatever_the_reason(self):
        def res(rows, checked=774):
            return {"at": "2026-11-11T13:00:00Z", "deferred": None, "listed": checked, "checked": checked,
                    "too_new": 0, "two_sided": checked - len(rows), "one_sided": 0, "dark": len(rows),
                    "by_reason": {}, "dark_rows": rows, "one_rows": [], "new": [], "acted": []}
        row = lambda i, k: {"ticker": f"KXX-E{i % 7}-{i}", "series": "KXX", "wave": None, "registry": False,
                            "reason": k, "kind": k, "pos": 0.0, "listed_at": None}
        quiet = [
            [row(i, "bot") for i in range(33)],                 # 33 dead books
            [row(i, "unexplained") for i in range(10)],         # one primary under a breaker hold
            [row(i, "unexplained") for i in range(60)],         # 60 across events: still under 100
            [row(i, "bot") for i in range(150)],                # 150 < a quarter of 774
            [dict(row(i, "off"), kind="off") for i in range(400)],     # settled / paused
        ]
        for rows in quiet:
            self.assertEqual(self._twice(res(rows))[1], 0, (len(rows), rows[0]["kind"]))
        # 11/11 05:00Z-12:13Z: 723 of 724 listed dark -- whatever the reason, twice = alert
        big = [row(i, "unexplained") for i in range(723)]
        rc1, rc2, out = self._twice(res(big, 724))
        self.assertEqual((rc1, rc2), (0, 3), out)
        self.assertIn("WAVE-WIDE", out)
        # ...but not when the second check found them quoting
        self.assertEqual(self._twice(res(big, 724), res([], 724))[1], 0)
        # 12/08 (Jack: "Yes, build it"): a breaker hold or Kalshi's pause is never WAVE-WIDE,
        # however many and however long (11/26: 788 dark at three checks in the pause)
        held = [dict(row(i, pw.HOLD_KIND), reason="the group breaker's hold on G bids") for i in range(723)]
        rc1, rc2, out = self._twice(res(held, 724))
        self.assertEqual((rc1, rc2), (0, 0), out)
        self.assertIn("723 under a breaker hold or Kalshi's pause (not counted)", out)
        self.assertNotIn("WAVE-WIDE", out)
        # ...but still dark at the first check after the hold (and its grace) ended, it counts
        # as seen twice: held at the last check, unexplained now
        rc1, rc2, out = self._twice(res(held, 724), res(big, 724))
        self.assertEqual((rc1, rc2), (0, 3), out)
        self.assertIn("(723 after a hold or pause ended)", out)
        self.assertIn("WAVE-WIDE", out)
        # ...and re-placed by then: quiet
        self.assertEqual(self._twice(res(held, 724), res([], 724))[1], 0)
        # 12/26: a market our own bid limit prices out is on purpose: never WAVE-WIDE either
        lim = [dict(row(i, pw.LIMIT_KIND), reason="our own bid limit") for i in range(723)]
        rc1, rc2, out = self._twice(res(lim, 724))
        self.assertEqual((rc1, rc2), (0, 0), out)
        self.assertIn("723 priced out by our own bid limit (not counted)", out)
        self.assertNotIn("WAVE-WIDE", out)

    def test_a_market_our_own_bid_limit_prices_out_says_so(self):
        """12/26: 315 of 318 "unexplained" dark markets were bid-only presidential ones whose bid the
        bot holds under the national price's ceiling, or our fair, with the book's bid above it."""
        nts = self.now.timestamp()
        L = json.load(open(pw.LIST, encoding="utf-8"))
        ts = {"NAT": 0, "PSP": 0, "MID": 0, "MIDOVER": 0, "OVER": 0, "BOTH": 5, "OLD": 0, "NONE": 0, "NOBID": 0}
        for k, ask in ts.items():
            L["markets"][f"KXAAA-29-{k}"] = {"stop": self.z(-48), "period_start": self.z(2), "wave_added": self.z(1),
                                             "bid_size": 300, "ask_size": ask}
        json.dump(L, open(pw.LIST, "w", encoding="utf-8"))
        nat = {"mode": "on", "side": "bid", "ceiling": 1.12, "national": "KXNAT-28-A", "national_ref": 0.8,
               "ref": "ask", "frac": 0.4, "buf_c": 3.0}
        rows = {"natnom_floor": [
                    dict(nat, ts=nts - 900, ticker="KXAAA-29-NAT", ceiling=9.0),
                    dict(nat, ts=nts - 600, ticker="KXAAA-29-NAT"),
                    dict(nat, ts=nts - 500, ticker="KXAAA-29-NAT", side="ask", ceiling=50.0),
                    {"mode": "on", "side": "bid", "short": 300, "ceiling": 40.0, "ts": nts - 400,
                     "ticker": "KXAAA-29-NAT", "national": "KXNAT-28-A"},
                    dict(nat, ts=nts - 600, ticker="KXAAA-29-OVER", ceiling=6.0, national="KXNAT-28-B"),
                    dict(nat, ts=nts - 600, ticker="KXAAA-29-BOTH"),
                    dict(nat, ts=nts - 7200, ticker="KXAAA-29-OLD")],              # before the bot's start
                "psp_fair": [{"mode": "on", "ts": nts - 600, "ticker": "KXAAA-29-PSP", "lo": 3.2, "hi": 9.0},
                             # since 12/26 the row says the bid's own limit, over the low end
                             {"mode": "on", "ts": nts - 600, "ticker": "KXAAA-29-MID", "lo": 3.2, "bid": 4.4,
                              "hi": 9.0},
                             {"mode": "on", "ts": nts - 600, "ticker": "KXAAA-29-MIDOVER", "lo": 3.2, "bid": 6.1,
                              "hi": 9.0},
                             {"mode": "on", "ts": nts - 600, "ticker": "KXAAA-29-NOBID", "lo": None, "hi": 9.0}]}
        paths = [os.path.join(INC, f"{s}_{self.now:%Y-%m-%d}.jsonl") for s in rows]
        for p, s in zip(paths, rows):
            with open(p, "w", encoding="utf-8") as fh:
                for r in rows[s]:
                    print(json.dumps(r), file=fh)
                print('{"ticker": "KXAAA-29-NAT", cut', file=fh)
        books = {f"KXAAA-29-{k}": (5.0, 9.0) for k in ts}
        kinds = lambda **kw: {r["ticker"].rsplit("-", 1)[-1]: r for r in self.scan(
            selection={f"KXAAA-29-{k}": "selected" for k in ts}, books=dict(books, **kw))["dark_rows"]
            if r["ticker"].startswith("KXAAA-29-")}
        try:
            got = kinds()
            self.assertEqual({k: r["kind"] for k, r in got.items()},
                             {"NAT": pw.LIMIT_KIND, "PSP": pw.LIMIT_KIND, "MID": pw.LIMIT_KIND,
                              "MIDOVER": "unexplained", "OVER": "unexplained",
                              "BOTH": "unexplained", "OLD": "unexplained", "NONE": "unexplained",
                              "NOBID": "unexplained"})
            self.assertEqual((got["NAT"]["limit_c"], got["NAT"]["book_bid_c"]), (1.12, 5.0))
            self.assertIn("national nominee price's ceiling", got["NAT"]["reason"])
            self.assertIn("our fair", got["PSP"]["reason"])
            self.assertEqual((got["PSP"]["limit_c"], got["MID"]["limit_c"]), (3.2, 4.4))
            # the ceiling on the national price NOW: 0.8c -> 6c lifts it over the book's 5c bid
            self.assertEqual(kinds(**{"KXNAT-28-A": (5.0, 6.0)})["NAT"]["kind"], "unexplained")
            self.assertEqual(kinds(**{"KXNAT-28-A": (2.0, None)})["NAT"]["limit_c"], 2.8)      # no ask: its bid
            # a book with no bid is not one we are priced out of
            self.assertEqual(kinds(**{"KXAAA-29-PSP": (None, 9.0)})["PSP"]["kind"], "unexplained")
        finally:
            for p in paths:
                os.remove(p)

    def test_a_wave_wide_episode_emails_once(self):
        """Jack 2026-12-26 ("Why so many market wave dark emails"): 344 dark against a threshold of
        338 sent an email for each newly dark market, 61 in a day."""
        def row(t, kind="unexplained"):
            return {"ticker": t, "series": "KXX", "wave": None, "registry": False, "reason": kind, "kind": kind,
                    "pos": 0.0, "listed_at": None}
        t = [f"KXX-{i}" for i in range(1353)]
        st_path, out_path = os.path.join(TMP, "darkcheck_state.json"), os.path.join(TMP, "dark_out.json")
        ago = lambda m: datetime.fromtimestamp(time.time() - m * 60, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        a = argparse.Namespace(min_age=20.0, act=False, update_state=True, json=out_path)

        def step(tickers, quiet_min=20, lock=()):
            """One check, the last one 20 min ago and the episode's last wave-wide one quiet_min ago."""
            rows = [row(x) for x in tickers] + [row(x, "lock") for x in lock]
            res = {"at": pw.now_z(), "deferred": None, "listed": 1353, "checked": 1353, "too_new": 0,
                   "two_sided": 1353 - len(rows), "one_sided": 0, "dark": len(rows), "by_reason": {},
                   "dark_rows": rows, "one_rows": [], "new": [], "acted": []}
            if os.path.exists(st_path):
                st = json.load(open(st_path, encoding="utf-8"))
                st["prev_at"] = ago(20)
                if st.get("episode"):
                    st["episode"]["last"] = ago(quiet_min)
                json.dump(st, open(st_path, "w", encoding="utf-8"))
            with mock.patch.object(pw, "dark_scan", lambda a_, reg: res), mock.patch.object(
                    pw, "DARK_STATE", st_path), redirect_stdout(io.StringIO()):
                rc = pw.cmd_darkcheck(a)
            return rc, json.load(open(out_path, encoding="utf-8"))
        try:
            self.assertEqual(step(t[:340])[0], 0)                        # the first sight
            rc, r = step(t[:344])
            self.assertEqual((rc, len(r["new"]), r["episode"]["again"]), (3, 340, False))
            for n in (350, 344, 360, 600):                               # it creeps: quiet
                rc, r = step(t[:n])
                self.assertEqual((rc, r["wave_wide"], r["episode"]["email"]), (0, True, False), n)
            self.assertEqual(step(t[:300])[0], 0)                        # under the threshold a while: the same one
            self.assertEqual(step(t[:345], quiet_min=60)[0], 0)
            self.assertEqual(step(t[:345], quiet_min=90)[0], 0)
            # a real outage inside it: another wave-wide amount, none of it emailed yet
            self.assertEqual(step(t)[0], 0)                              # seen once
            rc, r = step(t)
            self.assertEqual((rc, len(r["new"]), r["episode"]["again"]), (3, 1013, True))
            self.assertEqual(step(t)[0], 0)
            # two hours after its last wave-wide check it is over: the next is a new one
            self.assertEqual(step(t[:10], quiet_min=130)[0], 0)
            self.assertEqual(step(t[:344])[0], 0)
            rc, r = step(t[:344])
            self.assertEqual((rc, len(r["new"]), r["episode"]["again"]), (3, 344, False))
            # the old-wave lock keeps its own alert inside an episode, once
            got = [step(t[:344], lock=["KXL-1"]) for _ in range(3)]
            self.assertEqual([(rc, [x["ticker"] for x in r["new"]]) for rc, r in got],
                             [(0, []), (3, ["KXL-1"]), (0, [])])
        finally:
            for p in (st_path, out_path):
                if os.path.exists(p):
                    os.remove(p)


class BotStartTests(unittest.TestCase):
    """Jack 2026-12-19 ("Yes fix pacing tool"): the latest restart is found however much log came
    after it. Before, once it left the last 4 MB the day log's FIRST start stood in for it."""
    FIRST, LAST = "2026-11-08 10:52:08Z", "2026-11-08 18:53:01Z"
    CYCLE = "2026-11-08 21:38:08Z [IMM] 1036/1204 mkts quoted, 1815 resting, 8 amend"

    def setUp(self):
        self.p = os.path.join(INC, "incentive-mm-2026-11-08.log")
        self.now = datetime(2026, 11, 8, 21, 39, tzinfo=timezone.utc)
        self.addCleanup(write_bot)

    def start(self, at):
        return f"{at} === incentive_mm_v1.2 run=a1 mode=LIVE config=b2 ==="

    def write(self, *lines):
        with open(self.p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")

    def filler(self, n):
        return [f"2026-11-08 19:00:00Z [IMM] line {i} " + "x" * 60 for i in range(n)]

    def test_the_latest_start_is_found_past_the_tail(self):
        self.write(self.start(self.FIRST), *self.filler(40), self.start(self.LAST), *self.filler(400), self.CYCLE)
        with mock.patch.object(pw, "BOT_LOG_CHUNK", 4000):
            st = pw.bot_status(self.now)
        self.assertEqual(st["started"], pw._ts_of(self.LAST))
        self.assertEqual(st["cycled"], pw._ts_of(self.CYCLE))

    def test_past_the_real_chunk(self):
        n = pw.BOT_LOG_CHUNK // 80 + 2000
        self.write(self.start(self.FIRST), self.start(self.LAST), *self.filler(n), self.CYCLE)
        self.assertGreater(os.path.getsize(self.p), pw.BOT_LOG_CHUNK)
        self.assertEqual(pw.bot_status(self.now)["started"], pw._ts_of(self.LAST))

    def test_a_start_line_across_two_chunks(self):
        self.write(self.start(self.FIRST), *self.filler(5), self.start(self.LAST), *self.filler(5))
        for size in range(20, 700):         # every way a chunk's edge can cut the line
            with mock.patch.object(pw, "BOT_LOG_CHUNK", size):
                self.assertEqual(pw.last_bot_start(self.p), pw._ts_of(self.LAST), size)

    def test_in_the_tail_and_none(self):
        self.write(self.start(self.FIRST), self.start(self.LAST), self.CYCLE)
        self.assertEqual(pw.bot_status(self.now)["started"], pw._ts_of(self.LAST))
        self.write("2026-11-08 10:52:05Z launcher: starting incentive_mm live", self.CYCLE)
        self.assertIsNone(pw.bot_status(self.now)["started"])
        self.write("")
        self.assertIsNone(pw.last_bot_start(self.p))


class ScanEnvTests(unittest.TestCase):
    """Jack 2026-11-11: "should quote larger size if <=5c, otherwise if still under the
    $1.1 bar then yes dont quote it" -- a wave's scan judges markets at the group's own
    cheap tiers, band, cushion and follow-the-book; pins take no tiers; NEAR has none."""

    def test_the_wave_args_reach_the_scan(self):
        w = {"series": ["KXA"], "near": ["KXN"], "since": "2026-11-11T00:00:00Z", "scan_size": 200,
             "budget": 1000, "tune": list(pw.PRESETS["default"]) + ["--pin-series", "KXP:300",
                                                                     "--pin", "KXQ-1-A:200:flat"],
             "near_tune": list(pw.PRESETS["near"])}
        _cmd, env = pw.scan_cmd(w, False)
        self.assertEqual({k: env.get(k) for k in ("PVD_SCAN_CHEAP_TIERS", "PVD_SCAN_PRICE_MIN",
                                                  "PVD_SCAN_PRICE_MAX", "PVD_SCAN_CUSHION",
                                                  "PVD_SCAN_FOLLOW_BOOK", "PVD_SCAN_TIER_SKIP")},
                         {"PVD_SCAN_CHEAP_TIERS": "2:10,5:5", "PVD_SCAN_PRICE_MIN": "1",
                          "PVD_SCAN_PRICE_MAX": "99", "PVD_SCAN_CUSHION": "0",
                          "PVD_SCAN_FOLLOW_BOOK": "1", "PVD_SCAN_TIER_SKIP": "KXQ-1-A,KXP"})
        os.environ["PVD_SCAN_CHEAP_TIERS"] = "2:99"          # never inherited
        try:
            _cmd, env = pw.scan_cmd(w, False, group="near")
        finally:
            del os.environ["PVD_SCAN_CHEAP_TIERS"]
        self.assertNotIn("PVD_SCAN_CHEAP_TIERS", env)
        self.assertNotIn("PVD_SCAN_FOLLOW_BOOK", env)
        self.assertEqual(env["PVD_SCAN_LIVE_SIZE"], "80")

    def test_the_side_caps_reach_the_scan(self):
        """Jack 2026-11-25: "yes fix the scan" -- the scan judges a capped side at its cap."""
        w = {"series": ["KXA"], "near": ["KXN"], "since": "2026-11-11T00:00:00Z", "scan_size": 200,
             "budget": 1000, "tune": list(pw.PRESETS["default"]) + ["--side-cap", "KXJ:0:0",
                                                                     "--side-cap", "ALL:90.01:300"],
             "near_tune": list(pw.PRESETS["near"])}
        _cmd, env = pw.scan_cmd(w, False)
        self.assertEqual(env.get("PVD_SCAN_SIDE_CAPS"), "KXJ:0:0,ALL:90.01:300")
        os.environ["PVD_SCAN_SIDE_CAPS"] = "ALL:1:1"          # never inherited
        try:
            _cmd, env = pw.scan_cmd(w, False, group="near")
        finally:
            del os.environ["PVD_SCAN_SIDE_CAPS"]
        self.assertNotIn("PVD_SCAN_SIDE_CAPS", env)

    def test_the_series_tiers_reach_the_scan(self):
        """Jack 2026-11-28: KXPRESSTATE's own tiers -- the scan judges them as the tune rests them."""
        st = ["KXS:bid:5:30", "KXS:bid:15:20", "KXS:ask:5:30"]
        w = {"series": ["KXS"], "near": ["KXN"], "since": "2026-11-11T00:00:00Z", "scan_size": 200,
             "budget": 1000, "tune": [x for s in st for x in ("--series-tier", s)] + ["--pin", "KXS-1-A:200"],
             "near_tune": list(pw.PRESETS["near"])}
        _cmd, env = pw.scan_cmd(w, False)
        self.assertEqual((env.get("PVD_SCAN_SERIES_TIERS"), env.get("PVD_SCAN_TIER_SKIP")),
                         (",".join(st), "KXS-1-A"))
        self.assertNotIn("PVD_SCAN_CHEAP_TIERS", env)            # series tiers only: no wave tiers
        os.environ["PVD_SCAN_SERIES_TIERS"] = "KXS:bid:99:99"     # never inherited
        try:
            _cmd, env = pw.scan_cmd(w, False, group="near")
        finally:
            del os.environ["PVD_SCAN_SERIES_TIERS"]
        self.assertNotIn("PVD_SCAN_SERIES_TIERS", env)

    def test_judged_at_the_size_the_wave_quotes(self):
        """Jack 2026-12-04: "the scan checks each wave at the size it actually quotes" -- the
        crypto wave rests --bank-size 1500 but was judged at its scan_size 200 (331 of 340 denied)."""
        crypto = {"series": ["KXBTCEVENT"], "near": [], "since": "2026-11-13T17:30:00Z", "scan_size": 200,
                  "budget": 1000, "tune": ["--bank-size", "1500", "--bank-max", "1500", "--base-size", "1500"]}
        self.assertEqual(pw.quoted_size(crypto), 1500)
        os.environ["PVD_SCAN_DECIDED_SIZE"] = "7"            # never inherited on the main group
        try:
            _cmd, env = pw.scan_cmd(crypto, False)
        finally:
            del os.environ["PVD_SCAN_DECIDED_SIZE"]
        self.assertEqual((env["PVD_SCAN_LIVE_SIZE"], env["PVD_SCAN_DEAD_SIZE"], env["PVD_SCAN_DECIDED_SIZE"]),
                         ("1500", "1500", "1500"))
        # --size-mult scales it, as the tune's bank step does
        self.assertEqual(pw.quoted_size(dict(crypto, tune=crypto["tune"] + ["--size-mult", "1.5"])), 2250)
        # the default preset banks at 200 = its scan_size: unchanged, the decided side its own 300
        w = {"series": ["KXA"], "near": ["KXN"], "since": "2026-11-11T00:00:00Z", "scan_size": 200,
             "budget": 1000, "tune": list(pw.PRESETS["default"]), "near_tune": list(pw.PRESETS["near"])}
        _cmd, env = pw.scan_cmd(w, False)
        self.assertEqual((env["PVD_SCAN_LIVE_SIZE"], env.get("PVD_SCAN_DECIDED_SIZE")), ("200", None))
        # no bank step: the listing size
        self.assertEqual(pw.quoted_size({"scan_size": 250, "tune": []}), 250)
        # the NEAR group keeps its own sizes
        _cmd, env = pw.scan_cmd(dict(crypto, near=["KXN"]), False, group="near")
        self.assertEqual((env["PVD_SCAN_LIVE_SIZE"], env["PVD_SCAN_DEAD_SIZE"], env["PVD_SCAN_DECIDED_SIZE"]),
                         ("80", "120", "300"))

    def test_the_usd_max_reaches_the_scan(self):
        """Jack 2026-12-04: "democratic primaries quote up to $1k per market"."""
        w = {"series": ["KXDPRESPRIMARY", "KXRPRESPRIMARY"], "near": ["KXN"], "since": "2026-11-11T00:00:00Z",
             "scan_size": 200, "budget": 1000, "relight_carry": False,
             "tune": ["--bank-size", "200", "--bank-max", "300", "--size-mult-file", "m.json"],
             "scan_usd_max": {"KXDPRESPRIMARY": 1000.0}}
        _cmd, env = pw.scan_cmd(w, False)
        self.assertEqual((env.get("PVD_SCAN_USD_MAX"), env.get("PVD_SCAN_MULT_FILE"), env.get("PVD_SCAN_MULT_BASE"),
                          env.get("PVD_SCAN_MAX_MULT")), ("KXDPRESPRIMARY:1000", "m.json", "300", None))
        os.environ["PVD_SCAN_USD_MAX"] = "KXRPRESPRIMARY:99"     # never inherited
        try:
            _cmd, env = pw.scan_cmd(dict(w, scan_usd_max={}), False)
            self.assertNotIn("PVD_SCAN_USD_MAX", env)
            _cmd, env = pw.scan_cmd(w, False, group="near")
            self.assertNotIn("PVD_SCAN_USD_MAX", env)
        finally:
            del os.environ["PVD_SCAN_USD_MAX"]
        # no multiples file: nowhere to put the multiple, so nothing
        _cmd, env = pw.scan_cmd(dict(w, tune=["--bank-size", "200", "--bank-max", "300"]), False)
        self.assertNotIn("PVD_SCAN_USD_MAX", env)

    def test_the_hard_cap_file_reaches_the_scan(self):
        """Jack 2026-12-06: "why deny them based on $1k when they step up to 2.5k in actuality", then
        "yes, build it" -- the scan judges a hard-file market at the level its tune lists it at."""
        base = ["--bank-size", "200", "--bank-max", "300", "--size-mult-file", "m.json", "--cap-usd", "1000",
                "--cap-usd-file", "c.json"]
        w = {"series": ["KXDPRESPRIMARY"], "near": ["KXN"], "since": "2026-11-11T00:00:00Z", "scan_size": 200,
             "budget": 1000, "relight_carry": False, "tune": base + ["--cap-usd-file-hard", "--cap-usd-step", "500"]}
        _cmd, env = pw.scan_cmd(w, False)
        self.assertEqual((env.get("PVD_SCAN_CAP_FILE"), env.get("PVD_SCAN_CAP_STEP")), ("c.json", "1"))
        # no step: the file, no levels
        _cmd, env = pw.scan_cmd(dict(w, tune=base + ["--cap-usd-file-hard"]), False)
        self.assertEqual((env.get("PVD_SCAN_CAP_FILE"), env.get("PVD_SCAN_CAP_STEP")), ("c.json", None))
        _cmd, env = pw.scan_cmd(dict(w, tune=base + ["--cap-usd-file-hard", "--cap-usd-step", "0"]), False)
        self.assertEqual(env.get("PVD_SCAN_CAP_STEP"), None)
        # not hard, the $ cap off, or the NEAR group: nothing (and never inherited)
        os.environ["PVD_SCAN_CAP_FILE"], os.environ["PVD_SCAN_CAP_STEP"] = "x.json", "1"
        try:
            for w2, grp in ((dict(w, tune=base + ["--cap-usd-step", "500"]), "main"),
                            (dict(w, tune=[a if a != "1000" else "0" for a in w["tune"]]), "main"),
                            (w, "near")):
                _cmd, env = pw.scan_cmd(w2, False, group=grp)
                self.assertNotIn("PVD_SCAN_CAP_FILE", env)
                self.assertNotIn("PVD_SCAN_CAP_STEP", env)
        finally:
            del os.environ["PVD_SCAN_CAP_FILE"], os.environ["PVD_SCAN_CAP_STEP"]

    def test_the_side_and_cost_multiples_reach_the_scan(self):
        """Jack 2026-12-04: "the scan checks each wave at the size it actually quotes"."""
        w = {"series": ["KXDPRESPRIMARY", "KXRPRESPRIMARY"], "near": ["KXN"], "since": "2026-11-11T00:00:00Z",
             "scan_size": 200, "budget": 1000, "relight_carry": False,
             "tune": ["--bank-size", "200", "--side-mult-file", "s.json", "--cost-mult", "KXRPRESPRIMARY:bid:2:5",
                      "--cost-mult", "KXDPRESPRIMARY:ask:1:3"]}
        _cmd, env = pw.scan_cmd(w, False)
        self.assertEqual((env.get("PVD_SCAN_SIDE_MULT_FILE"), env.get("PVD_SCAN_COST_MULT")),
                         ("s.json", "KXRPRESPRIMARY:bid:2:5,KXDPRESPRIMARY:ask:1:3"))
        os.environ["PVD_SCAN_SIDE_MULT_FILE"], os.environ["PVD_SCAN_COST_MULT"] = "x.json", "KXA:bid:1:9"
        try:                                                    # never inherited
            _cmd, env = pw.scan_cmd(dict(w, tune=["--bank-size", "200"]), False)
            self.assertNotIn("PVD_SCAN_SIDE_MULT_FILE", env)
            self.assertNotIn("PVD_SCAN_COST_MULT", env)
        finally:
            del os.environ["PVD_SCAN_SIDE_MULT_FILE"], os.environ["PVD_SCAN_COST_MULT"]

    def test_set_scan_usd_max(self):
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"w": {"series": ["KXDPRESPRIMARY", "KXRPRESPRIMARY"],
                                       "tune": ["--size-mult-file", "m.json"]}}}, fh)
        with redirect_stdout(io.StringIO()):
            pw._set(argparse.Namespace(name="w", key="scan_usd_max", value="KXDPRESPRIMARY:1000"))
            self.assertEqual(pw.load()["waves"]["w"]["scan_usd_max"], {"KXDPRESPRIMARY": 1000.0})
            for bad in ("KXFOO:1000", "KXDPRESPRIMARY:20000", "KXDPRESPRIMARY", "KXDPRESPRIMARY:-5"):
                with self.assertRaises(SystemExit):
                    pw._set(argparse.Namespace(name="w", key="scan_usd_max", value=bad))
            pw._set(argparse.Namespace(name="w", key="scan_usd_max", value="KXDPRESPRIMARY:off"))
        self.assertNotIn("scan_usd_max", pw.load()["waves"]["w"])
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"w": {"series": ["KXDPRESPRIMARY"], "tune": []}}}, fh)
        with self.assertRaises(SystemExit):                       # no multiples file
            pw._set(argparse.Namespace(name="w", key="scan_usd_max", value="KXDPRESPRIMARY:1000"))


class EventsTests(unittest.TestCase):
    """Jack 2026-12-17: "KX30YRRATEEVENT-13JAN271315, KX2YRRATEEVENT-13JAN270845, why isnt it
    quoting? quote these with a fair": a wave of named events lists only those events."""

    def _reg(self, **w):
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"w": dict({"series": ["KX2YRRATEEVENT", "KX30YRRATEEVENT"], "near": [],
                                            "since": "2026-12-17T00:00:00Z", "scan_size": 300,
                                            "budget": 1000, "tune": []}, **w)}}, fh)

    def test_set_events_validates_and_clears(self):
        self._reg()
        with redirect_stdout(io.StringIO()):
            pw._set(argparse.Namespace(name="w", key="events",
                                       value="kx2yrrateevent-13jan270845, KX30YRRATEEVENT-13JAN271315"))
            self.assertEqual(pw.load()["waves"]["w"]["events"],
                             ["KX2YRRATEEVENT-13JAN270845", "KX30YRRATEEVENT-13JAN271315"])
            with self.assertRaises(SystemExit):                  # not one of the wave's series
                pw._set(argparse.Namespace(name="w", key="events", value="KX10YRRATEEVENT-13JAN271315"))
            self.assertEqual(len(pw.load()["waves"]["w"]["events"]), 2)
            pw._set(argparse.Namespace(name="w", key="events", value="none"))
        self.assertNotIn("events", pw.load()["waves"]["w"])

    def test_the_events_reach_the_scan_both_groups_never_inherited(self):
        self._reg(events=["KX30YRRATEEVENT-13JAN271315", "KX2YRRATEEVENT-13JAN270845"])
        w = pw.load()["waves"]["w"]
        for grp in ("main", "near"):
            _cmd, env = pw.scan_cmd(w, False, group=grp)
            self.assertEqual(env.get("PVD_SCAN_EVENTS"), "KX2YRRATEEVENT-13JAN270845,KX30YRRATEEVENT-13JAN271315")
        os.environ["PVD_SCAN_EVENTS"] = "KXZ-1"
        try:
            _cmd, env = pw.scan_cmd(dict(w, events=[]), False)
            self.assertNotIn("PVD_SCAN_EVENTS", env)
        finally:
            del os.environ["PVD_SCAN_EVENTS"]

    def test_another_waves_longer_series_name_is_left_to_it(self):
        # 2026-12-22: w1111-elec2028's KXPRESSTATE is a prefix of w1223-presperson's KXPRESSTATEPERSON
        elec = {"series": ["KXDPRESPRIMARY", "KXPRESSTATE"], "near": [], "since": "2026-11-09T16:40:00Z",
                "scan_size": 200, "budget": 2000000, "tune": [], "enabled": True}
        pers = dict(elec, series=["KXPRESSTATEPERSON"], budget=100000)
        off = dict(elec, series=["KXDPRESPRIMARYX"], enabled=False)       # a stopped wave keeps its series too
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"e": elec, "p": pers, "o": off}}, fh)
        for grp in ("main", "near"):
            self.assertEqual(pw.scan_cmd(elec, False, group=grp)[1]["PVD_SCAN_OTHER_SERIES"],
                             "KXDPRESPRIMARYX,KXPRESSTATEPERSON")
        os.environ["PVD_SCAN_OTHER_SERIES"] = "KXPRESSTATEPERSON"         # never inherited
        try:
            self.assertEqual(pw.scan_cmd(pers, False)[1]["PVD_SCAN_OTHER_SERIES"], "")
        finally:
            del os.environ["PVD_SCAN_OTHER_SERIES"]
        e = {"added": "scan 2026-12-23T20:15Z (new)", "stop": "2099-01-01T00:00:00Z", "coll_usd": 10}
        L = {"KXPRESSTATE-WI-28-D": dict(e), "KXPRESSTATEPERSON-WI-28-JOSS": dict(e, coll_usd=70)}
        self.assertEqual(pw.scan_budget_room(elec, L=L)["live_own"], 10)
        self.assertEqual(pw.scan_budget_room(pers, L=L)["live_own"], 70)


class KeepOffTests(unittest.TestCase):
    """Jack 2026-12-04, "i thought every new wave is fresh" -> "Yes, do both": a 0 in the
    multiples file ends at its market's relight, unless the wave's keep_off names it."""

    def _reg(self, **w):
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"w": dict({"series": ["KXA"], "near": [], "since": "2026-11-11T00:00:00Z",
                                            "scan_size": 200, "budget": 1000,
                                            "tune": ["--size-mult-file", "m.json"]}, **w)}}, fh)

    def test_set_keep_off_add_remove_clear(self):
        self._reg()
        with redirect_stdout(io.StringIO()):
            pw._set(argparse.Namespace(name="w", key="keep_off", value="KXA-28HI-JTAL,KXB"))
            self.assertEqual(sorted(pw.load()["waves"]["w"]["keep_off"]), ["KXA-28HI-JTAL", "KXB"])
            pw._set(argparse.Namespace(name="w", key="keep_off", value="remove:KXB"))
            self.assertEqual(sorted(pw.load()["waves"]["w"]["keep_off"]), ["KXA-28HI-JTAL"])
            pw._set(argparse.Namespace(name="w", key="keep_off", value="none"))
        self.assertNotIn("keep_off", pw.load()["waves"]["w"])

    def test_the_multiples_file_and_keep_off_reach_the_scan(self):
        self._reg(keep_off={"KXA-28HI-JTAL": "t", "KXB": "t"})
        w = pw.load()["waves"]["w"]
        _cmd, env = pw.scan_cmd(w, False)
        self.assertEqual((env.get("PVD_SCAN_OFFS_FILE"), env.get("PVD_SCAN_KEEP_OFF")),
                         ("m.json", "KXA-28HI-JTAL,KXB"))
        os.environ["PVD_SCAN_KEEP_OFF"] = "KXZ"                  # never inherited
        try:
            _cmd, env = pw.scan_cmd(dict(w, keep_off={}), False)
            self.assertNotIn("PVD_SCAN_KEEP_OFF", env)
            _cmd, env = pw.scan_cmd(dict(w, tune=[]), False)     # no multiples file: nothing to end
            self.assertNotIn("PVD_SCAN_OFFS_FILE", env)
        finally:
            del os.environ["PVD_SCAN_KEEP_OFF"]


class WindowTests(unittest.TestCase):
    """2026-11-14 (Jack: "default to running the wave for elections, after economic events, and
    things of similar shapes to what's been run on waves so far"; his 11/13 rule: FX + metals
    only while their markets are closed): an "fx-shut" wave lists only in the FX close and
    each entry stops at the Sunday reopen, every weekend."""

    def U(self, *a):
        return datetime(*a, tzinfo=timezone.utc)

    def test_fx_shut_caps_at_the_reopen_or_lists_nothing(self):
        w = {"window": "fx-shut"}
        self.assertEqual(pw.effective_stop_cap(w, self.U(2026, 11, 14, 12)), "2026-11-15T22:00:00Z")   # Sat
        self.assertEqual(pw.effective_stop_cap(w, self.U(2026, 11, 18, 15)), "2026-11-18T15:00:00Z")   # Wed: now
        self.assertEqual(pw.effective_stop_cap(w, self.U(2026, 11, 20, 22, 5)), "2026-11-22T22:00:00Z")  # Fri close
        # a fixed cap still wins when it is earlier
        w["stop_cap"] = "2026-11-15T05:00:00Z"
        self.assertEqual(pw.effective_stop_cap(w, self.U(2026, 11, 14, 12)), "2026-11-15T05:00:00Z")
        self.assertIsNone(pw.effective_stop_cap({}, self.U(2026, 11, 14, 12)))
        self.assertEqual(pw.effective_stop_cap({"stop_cap": "2026-11-15T05:00:00Z"}), "2026-11-15T05:00:00Z")

    def test_set_window_and_clear_a_stop_cap(self):
        with open(os.environ["PVD_WAVES_REGISTRY"], "w", encoding="utf-8") as fh:
            json.dump({"waves": {"w": {"series": ["KXGOLDEVENT"], "stop_cap": "2026-11-15T05:00:00Z"}}}, fh)
        with redirect_stdout(io.StringIO()):
            pw._set(argparse.Namespace(name="w", key="window", value="fx-shut"))
            pw._set(argparse.Namespace(name="w", key="stop_cap", value="off"))
        w = pw.load()["waves"]["w"]
        self.assertEqual((w["window"], w["stop_cap"]), ("fx-shut", None))
        with self.assertRaises(SystemExit):
            pw._set(argparse.Namespace(name="w", key="window", value="weekdays"))
        with self.assertRaises(ValueError):
            pw._set(argparse.Namespace(name="w", key="stop_cap", value="tomorrow"))


class RunLinesTests(unittest.TestCase):
    """Jack 2026-11-18: "i didnt get an email and text confirming the relight" -- the
    05:00Z w1111-elec2028 relight's "taking 975 by ROI" line fell out of the task log's
    tail of 3 behind 975 RELIT lines, so the relight alert counted 4 markets."""

    def test_summary_lines_survive_a_long_tail(self):
        out = ["2026-11-18 05:00:24Z programs 5869 | election family: 1 listed for this period | "
               "candidates 976 (same program runs past the listed stop 0, relit 976, new 0)",
               "2026-11-18 05:00:31Z past their voting day: 976",
               "2026-11-18 05:07:10Z PVD collateral resting now $65,347; scan adds still live $3,938",
               "2026-11-18 05:07:10Z scored 975 clearing $1.10 | skipped {'no book': 0, 'under bar': 1} | taking "
               "975 by ROI (extended 0, relit 975, new 0), new at risk if filled $231,130 (budget $400,000), ~$600/day"]
        out += [f"2026-11-18 05:07:10Z   RELIT  KXDPRESPRIMARY-28S{i}-X live" for i in range(975)]
        out += ["2026-11-18 05:07:11Z WROTE 975 entries -> post_vote_dead_books.json (now 6159 listed)"]
        got = pw.run_lines(out, 3)
        self.assertEqual(got, [out[0], out[1], out[3]] + out[-3:])
        # a short run prints as before, nothing twice
        self.assertEqual(pw.run_lines(out[:2], 3), out[:2])
        self.assertEqual(pw.run_lines(["a", "b", "c", "d"], 3), ["b", "c", "d"])
        # the tune's own WROTE line is not a scan summary
        self.assertEqual(pw.run_lines(["    WROTE 2026-11-18T05:07:12Z 4 series since ...", "x"], 1), ["x"])


class LeftOutFile(unittest.TestCase):
    """Jack 2026-12-08 ("which 43 denied?", then "yes fix both"): a wave's --write scan names the
    markets it left out in its own file, beside the registry; a dry run writes none."""

    def test_a_write_pass_hands_each_group_its_file(self):
        seen = []
        a = argparse.Namespace(write=True)
        with mock.patch.object(pw, "scan_cmd", lambda w, write, group="main": (["scan", group], {"X": "1"})),                 mock.patch.object(pw, "tune_cmd", lambda *a_, **k: ["tune"]),                 mock.patch.object(pw, "run_one", lambda cmd, env=None, tail=4: seen.append((cmd, env)) or 0),                 redirect_stdout(io.StringIO()):
            pw._run_wave("w1111-elec2028", {"series": ["KXA"], "near": ["KXB"]}, a)
            scans = [env for cmd, env in seen if cmd[0] == "scan"]
            self.assertEqual([e["PVD_SCAN_LEFT_OUT"] for e in scans],
                             [pw.left_out_path("w1111-elec2028", "main"), pw.left_out_path("w1111-elec2028", "near")])
            self.assertEqual(os.path.basename(scans[1]["PVD_SCAN_LEFT_OUT"]), "left_out_w1111-elec2028_near.json")
            self.assertEqual(os.path.dirname(scans[0]["PVD_SCAN_LEFT_OUT"]), os.path.dirname(pw.REGISTRY))
            seen.clear()
            pw._run_wave("w1111-elec2028", {"series": ["KXA"]}, argparse.Namespace(write=False))
            self.assertNotIn("PVD_SCAN_LEFT_OUT", [e for c, e in seen if c[0] == "scan"][0])


if __name__ == "__main__":
    unittest.main()
