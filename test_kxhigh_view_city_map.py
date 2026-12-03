"""The KXHIGH_model_call_snapshots view must know every city the bot trades.

analysis/kxhigh/sql/10_model_call_snapshots.sql keeps its own hard-coded
city -> cutoff-hour map. A city missing from it gets a NULL cutoff, so the
view has no rows for it, and the bot's rolling bias correction
(compute_rolling_bias, which reads the view) silently falls back to the
GLOBAL bias for that city. Boston (snapshots since 2026-05-08) and the four
cities added 2026-09-29 (San Diego, Louisville, Trenton, Newark) ran that
way until 2026-12-02.

This test reads high_temp_trading.py's source (it is a script that talks to
Kalshi on import, so it is parsed, never imported) and checks:
  - the view's map has exactly the bot's cities;
  - each city's cancel_hour is the bot's day-of cutoff hour;
  - the bias query's own city map names every city too;
  - the view pins the cutoff to CT's summer clock from the first market
    date the bot pinned (48c3940), as the bot does.

    python -m unittest test_kxhigh_view_city_map
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import ast
import os
import re
import unittest
from datetime import datetime

import pytz

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(HERE, "high_temp_trading.py")
VIEW = os.path.join(HERE, "analysis", "kxhigh", "sql", "10_model_call_snapshots.sql")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _module_literal(tree, name):
    """The value of the FIRST module-level `name = <literal>`."""
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name):
            return ast.literal_eval(node.value)
    raise AssertionError(f"no module-level literal {name} in high_temp_trading.py")


def _function_source(src, tree, name):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(src, node)
    raise AssertionError(f"no function {name} in high_temp_trading.py")


def _view_map():
    """{city: (city_abv, cancel_hour)} from the view's city_abv_map."""
    sql = _read(VIEW)
    block = sql[sql.index("city_abv_map AS ("):sql.index("snapshots AS (")]
    rows = re.findall(
        r'STRUCT\(\s*"([^"]+)"(?:\s+AS\s+city)?\s*,\s*"([^"]+)"(?:\s+AS\s+city_abv)?\s*,'
        r'\s*(\d+)(?:\s+AS\s+cancel_hour)?\s*\)', block)
    out = {}
    for city, abv, hour in rows:
        assert city not in out, f"{city} twice in the view's city_abv_map"
        out[city] = (abv, int(hour))
    return out


class ViewCityMapTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.src = _read(BOT)
        cls.tree = ast.parse(cls.src)
        cls.cities = set(_module_literal(cls.tree, "cities"))
        cls.cutoff_hour = _module_literal(cls.tree, "_CITY_CUTOFF_HOUR")
        cls.view = _view_map()

    def test_bot_city_list_is_the_full_one(self):
        # guards the parse itself: the first `cities = {...}` is the full list
        self.assertGreaterEqual(len(self.cities), 24)
        for c in ("Boston", "San Diego", "Louisville", "Trenton", "Newark", "Chicago"):
            self.assertIn(c, self.cities)

    def test_view_has_every_city_the_bot_trades(self):
        missing = sorted(self.cities - set(self.view))
        self.assertEqual(missing, [], "add these cities to city_abv_map in " + VIEW)

    def test_view_has_no_city_the_bot_does_not_know(self):
        self.assertEqual(sorted(set(self.view) - self.cities), [])

    def test_view_cancel_hour_is_the_bots_cutoff_hour(self):
        wrong = {c: (h, self.cutoff_hour.get(c, 10))
                 for c, (_, h) in self.view.items() if h != self.cutoff_hour.get(c, 10)}
        self.assertEqual(wrong, {}, "view cancel_hour vs the bot's _CITY_CUTOFF_HOUR")

    def test_new_cities_carry_their_ticker_codes(self):
        self.assertEqual(
            {c: self.view[c] for c in ("Boston", "Newark", "Trenton", "Louisville", "San Diego")},
            {"Boston": ("TBOS", 9), "Newark": ("TEWR", 9), "Trenton": ("TTTN", 9),
             "Louisville": ("TSDF", 9), "San Diego": ("TSAN", 10)})

    def test_bias_query_city_map_names_every_city(self):
        fn = _function_source(self.src, self.tree, "compute_rolling_bias")
        names = set(re.findall(r"SELECT\s+'[A-Z]+'(?:\s+AS\s+abv)?\s*,\s*'([^']+)'", fn))
        self.assertEqual(sorted(self.cities - names), [])

    def test_view_cutoff_is_pinned_like_the_bot_from_dec_3(self):
        sql = _read(VIEW)
        self.assertRegex(
            sql, r"""IF\(s\.forecast_date >= DATE '2026-12-03', "-05:00", "America/Chicago"\)""")
        # "-05:00" is CT's summer clock, the offset the bot pins its cutoffs to
        off = pytz.timezone("America/Chicago").localize(datetime(2027, 7, 1, 12)).utcoffset()
        self.assertEqual(off.total_seconds(), -5 * 3600)


if __name__ == "__main__":
    unittest.main()
