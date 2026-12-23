"""Base contracts per rung in high_temp_trading.py (2026-10-12).

high_temp_trading.py talks to Kalshi on import, so -- like
test_high_temp_run_slot.py -- this lifts the sizing blocks out of the source
and executes them. What it pins down:
  - the 25-vs-40 morning size test is OFF by default (Jack 2026-11-23: "Yes,
    end at 25"), so every slot rungs at its base: morning 25, west_late 25,
    evening 15;
  - SIZE_EXP_ENABLED=true restarts it: morning markets split sticky 50/50
    (Jack 2026-11-01: "Test a bigger morning size, 25 vs 40"), control rungs
    at the slot base, 25, treatment rungs at 40; evening and west_late stay
    out at their slot base;
  - BASE_CONTRACTS_DAY / BASE_CONTRACTS_EVENING / SIZE_EXP_TREATMENT_CONTRACTS
    override the sizes.

    python -m unittest test_high_temp_sizing
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import hashlib
import os
import unittest
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "high_temp_trading.py")


def _slice(src, start_marker, end_marker):
    start = src.index(start_marker)
    end = src.index(end_marker, start)
    return src[start:src.index("\n", end) + 1]


def sizing(run_slot, env=None):
    """Execute the sizing config + helpers for one run slot under `env`."""
    with open(SRC, encoding="utf-8") as f:
        src = f.read()
    config = _slice(src, "SIZE_EXP_NAME = ",
                    'return BASE_CONTRACTS_EVENING if run_slot == "evening" else BASE_CONTRACTS_DAY')
    helpers = _slice(src, "def _size_exp_assign_arm(market_ticker):",
                     'return SIZE_EXP_TREATMENT_CONTRACTS if arm == "treatment" else slot_base_contracts(RUN_SLOT)')
    g = {"os": os, "hashlib": hashlib, "starting_contracts": 15, "RUN_SLOT": run_slot}
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("SIZE_EXP_", "BASE_CONTRACTS_"))}
    clean.update(env or {})
    with mock.patch.dict(os.environ, clean, clear=True):
        exec(config + helpers, g)
    return g


def base_for(g, ticker):
    return g["_size_exp_base_contracts"](g["_size_exp_assign_arm"](ticker))


class TestBaseContracts(unittest.TestCase):
    TICKERS = [f"KXHIGHNY-26OCT{d:02d}-B{t}.5" for d in range(1, 29) for t in (60, 62, 64)]

    ON = {"SIZE_EXP_ENABLED": "true"}

    def test_test_ended_every_morning_market_rungs_at_25(self):
        # default, empty, and junk values all leave the test off
        for env in ({}, {"SIZE_EXP_ENABLED": ""}, {"SIZE_EXP_ENABLED": "false"}, {"SIZE_EXP_ENABLED": "nope"}):
            g = sizing("morning", env)
            self.assertFalse(g["SIZE_EXP_ACTIVE"], env)
            self.assertEqual({g["_size_exp_assign_arm"](t) for t in self.TICKERS}, {"off"}, env)
            self.assertEqual({base_for(g, t) for t in self.TICKERS}, {25}, env)

    def test_mornings_split_25_vs_40_when_enabled(self):
        g = sizing("morning", self.ON)
        self.assertTrue(g["SIZE_EXP_ACTIVE"])
        arms = {t: g["_size_exp_assign_arm"](t) for t in self.TICKERS}
        treated = sum(a == "treatment" for a in arms.values())
        self.assertEqual(set(arms.values()), {"treatment", "control"})
        self.assertTrue(0.3 < treated / len(arms) < 0.7, treated)
        for t, arm in arms.items():
            self.assertEqual(base_for(g, t), 40 if arm == "treatment" else 25)
        # sticky: a later run gives every market the same arm
        self.assertEqual(arms, {t: sizing("morning", self.ON)["_size_exp_assign_arm"](t) for t in self.TICKERS})

    def test_evening_and_west_late_stay_out(self):
        for slot, want in (("west_late", 25), ("evening", 15)):
            g = sizing(slot, self.ON)
            self.assertFalse(g["SIZE_EXP_ACTIVE"])
            self.assertEqual({g["_size_exp_assign_arm"](t) for t in self.TICKERS}, {"off"}, slot)
            self.assertEqual({base_for(g, t) for t in self.TICKERS}, {want}, slot)

    def test_switched_off_every_slot_is_its_base(self):
        for slot, want in (("morning", 25), ("west_late", 25), ("evening", 15)):
            g = sizing(slot, {"SIZE_EXP_ENABLED": "false"})
            self.assertEqual({g["_size_exp_assign_arm"](t) for t in self.TICKERS}, {"off"}, slot)
            self.assertEqual({base_for(g, t) for t in self.TICKERS}, {want}, slot)

    def test_env_overrides_each_size(self):
        env = {"BASE_CONTRACTS_DAY": "30", "BASE_CONTRACTS_EVENING": "10",
               "SIZE_EXP_TREATMENT_CONTRACTS": "50", "SIZE_EXP_ENABLED": "true"}
        g = sizing("morning", env)
        self.assertEqual({base_for(g, t) for t in self.TICKERS}, {30, 50})
        g = sizing("evening", env)
        self.assertEqual({base_for(g, t) for t in self.TICKERS}, {10})


def caps(env=None):
    """Execute the per-market cap config + market_position_cap under `env`."""
    with open(SRC, encoding="utf-8") as f:
        src = f.read()
    code = (_slice(src, "max_contracts = 100", "max_contracts = 100")
            + _slice(src, "MARKET_CASH_CAP_DOLLARS = float(", "MARKET_CASH_CAP_DOLLARS = float(")
            + _slice(src, "CITY_MAX_CONTRACTS = {", "}\n")
            + _slice(src, "MORNING_CAP_MULT = float(", "            cap = int(round(cap * MORNING_CAP_MULT))")
            + "    return cap\n")
    g = {"os": os}
    clean = {k: v for k, v in os.environ.items()
             if k not in ("MORNING_CAP_MULT", "MARKET_CASH_CAP_DOLLARS")}
    clean.update(env or {})
    with mock.patch.dict(os.environ, clean, clear=True):
        exec(code, g)
    return g


class TestCaps(unittest.TestCase):
    """Live workflow: MORNING_CAP_MULT=1.5 (37e11bf)."""

    def test_morning_overrides_and_base_caps(self):
        cap = caps({"MORNING_CAP_MULT": "1.5"})["market_position_cap"]
        for city in ("Boston", "New Orleans", "Phoenix"):
            self.assertEqual(cap(city, "morning"), 225, city)
            self.assertEqual(cap(city, "evening"), 100, city)
            self.assertEqual(cap(city, "west_late"), 100, city)     # Phoenix runs west_late: base cap
        self.assertEqual(cap("New York City", "morning"), 225)
        self.assertEqual(cap("New York City", "evening"), 150)
        self.assertEqual(cap("Miami", "morning"), 150)              # not overridden
        self.assertEqual(cap("Atlanta", "morning"), 150)
        self.assertEqual(cap("San Diego", "morning"), 75)
        self.assertEqual(cap("San Diego", "evening"), 50)
        # Jack 2026-11-01: "Cut OKC" -- back to the 100 base x 1.5 on mornings
        self.assertEqual(cap("Oklahoma City", "morning"), 150)
        self.assertEqual(cap("Oklahoma City", "evening"), 100)

    def test_city_size_multipliers(self):
        with open(SRC, encoding="utf-8") as f:
            src = f.read()
        g = {}
        exec(_slice(src, "CITY_SIZE_MULT = {", "}" + chr(10)), g)
        mult = g["CITY_SIZE_MULT"]
        self.assertEqual(mult["San Francisco"], 1.5)               # Jack 2026-11-01: "raise SFO"
        self.assertEqual(mult["Oklahoma City"], 0.5)               # "Cut OKC"
        self.assertEqual(mult["Boston"], 1.25)
        self.assertEqual(mult.get("Atlanta", 1.0), 1.0)

    def test_reverting_the_morning_multiplier_still_reverts_the_scale(self):
        cap = caps({"MORNING_CAP_MULT": "1.0"})["market_position_cap"]
        self.assertEqual(cap("Boston", "morning"), 150)
        self.assertEqual(cap("New York City", "morning"), 150)
        self.assertEqual(cap("Boston", "evening"), 100)

    def test_cash_cap_default_and_override(self):
        self.assertEqual(caps()["MARKET_CASH_CAP_DOLLARS"], 175.0)
        self.assertEqual(caps({"MARKET_CASH_CAP_DOLLARS": "125"})["MARKET_CASH_CAP_DOLLARS"], 125.0)



def rain(env=None):
    """Execute the rain-day sizing knobs + wx_size_mult under `env`."""
    with open(SRC, encoding="utf-8") as f:
        src = f.read()
    code = _slice(src, "WET_SIZE_MULT = float(", "    return max(0.0, WET_SIZE_MULT if is_wet else DRY_SIZE_MULT)")
    g = {"os": os}
    clean = {k: v for k, v in os.environ.items() if k not in ("WET_SIZE_MULT", "DRY_SIZE_MULT")}
    clean.update(env or {})
    with mock.patch.dict(os.environ, clean, clear=True):
        exec(code, g)
    return g


class TestRainDaySizing(unittest.TestCase):
    """RAIN-DAY SIZING (Jack 2026-12-02: "Scale up to 1.25x on rainy day
    forecasts in cities, scale down to 0.75x on dry forecast days in cities";
    2026-12-22: "Also cut dry to .5 while keeping wet at 1.25"): a market whose
    run's NWS forecast mentions rain ('Is Wet') trades x1.25 -- rungs, position
    cap and cash cap -- and every other market x0.5."""

    def src(self):
        with open(SRC, encoding="utf-8") as f:
            return f.read()

    def loop(self):
        s = self.src()
        start = s.index("for index, row in combined_table.iterrows():\n  ticker = row['market_ticker']")
        return s[start:s.index('print(f"TOTAL ORDERS PLACED: {orders_placed}")', start)]

    def test_wet_x125_dry_x05_by_default_and_both_1_is_off(self):
        g = rain()
        self.assertEqual((g["WET_SIZE_MULT"], g["DRY_SIZE_MULT"]), (1.25, 0.5))
        self.assertEqual(g["wx_size_mult"](True), 1.25)
        self.assertEqual(g["wx_size_mult"](False), 0.5)
        off = rain({"WET_SIZE_MULT": "1.0", "DRY_SIZE_MULT": "1.0"})["wx_size_mult"]
        self.assertEqual((off(True), off(False)), (1.0, 1.0))
        self.assertEqual(rain({"DRY_SIZE_MULT": "-1"})["wx_size_mult"](False), 0.0)   # never negative

    def test_the_numbers_it_trades(self):
        # base 25 a rung, a 225 morning cap, the $175 cash cap
        for mult, rung, cap, cash in ((1.25, 31, 281, 218.75), (0.5, 12, 112, 87.5)):
            self.assertEqual(max(1, int(round(25 * 1.0 * 1.0 * 1.0 * 1.0 * mult))), rung)
            self.assertEqual(int(round(225 * mult)), cap)
            self.assertAlmostEqual(175.0 * mult, cash)

    def test_every_rung_the_position_cap_and_the_cash_cap_scale(self):
        body = self.loop()
        self.assertIn("_wx_mult = wx_size_mult(bool(row.get('Is Wet')))", body)
        self.assertIn("_cash_cap = MARKET_CASH_CAP_DOLLARS * _wx_mult", body)
        self.assertIn("_cap = int(round(market_position_cap(row['City'], RUN_SLOT) * _wx_mult))", body)
        self.assertRegex(body, r"contracts = max\(1, int\(round\(_base_contracts \* night_size_mult \* "
                               r"ladder_mult \* city_mult \* band_mult\s*\* _wx_mult\)\)\)")
        # the cash cap is compared as the market's own everywhere in the loop;
        # MARKET_CASH_CAP_DOLLARS only says whether there is a cash cap at all
        code = [ln for ln in body.splitlines() if not ln.strip().startswith("#")]
        uses = [ln.strip() for ln in code if "MARKET_CASH_CAP_DOLLARS" in ln]
        self.assertEqual(uses, ["_cash_cap = MARKET_CASH_CAP_DOLLARS * _wx_mult",
                                "if MARKET_CASH_CAP_DOLLARS > 0:", "if MARKET_CASH_CAP_DOLLARS > 0:",
                                "if MARKET_CASH_CAP_DOLLARS > 0 and \\"])
        self.assertIn("if _filled_cash >= _cash_cap:", body)
        self.assertIn("_filled_cash + _run_placed_cash + _rung_cost > _cash_cap:", body)

    def test_logged_on_every_order_ladder_row_and_run(self):
        s = self.src()
        self.assertEqual(s.count("'wx_size_mult': float(_wx_mult),"), 2)        # order + ladder row
        self.assertIn('bigquery.SchemaField("wx_size_mult", "FLOAT")', s)       # the ladder's explicit schema
        self.assertIn("wet_size_mult=float(WET_SIZE_MULT),", s)
        self.assertIn("dry_size_mult=float(DRY_SIZE_MULT),", s)

    def test_the_workflow_runs_it_with_a_no_deploy_switch(self):
        wf = os.path.join(os.path.dirname(SRC), ".github", "workflows", "run_high_temp_trading.yml")
        with open(wf, encoding="utf-8") as f:
            y = f.read()
        self.assertIn("WET_SIZE_MULT: ${{ vars.KXHIGH_WET_SIZE_MULT || '1.25' }}", y)
        self.assertIn("DRY_SIZE_MULT: ${{ vars.KXHIGH_DRY_SIZE_MULT || '0.5' }}", y)


if __name__ == "__main__":
    unittest.main()
