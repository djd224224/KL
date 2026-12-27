"""imm_dashboard_light: the tailnet's light copy of the IMM dashboard."""
import imm_test_sandbox  # never the live run-logs: imm_dashboard reaches incentive_mm
imm_test_sandbox.install()
import gzip
import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

import imm_dashboard as D
import imm_dashboard_light as L
import imm_dashboard_serve as S

GEN = 1798328756


def model():
    """Four events: A quotes today, B only in the 30-day window, C only in the
    saved days (an `inc` row), E has two markets and one of them is on the book."""
    return {
        "generated": GEN + 0.7,
        "day_fields": ["rew", "pnl", "fills"],
        "windows": {"today": {"start": 300.0, "end": 350.0}, "yesterday": {"start": 200.0, "end": 300.0},
                    "30d": {"start": 100.0, "end": 350.0}, "all": {"start": 0.0, "end": 350.0}},
        "markets": {
            "KXA-1-X": {"ev": "KXA-1", "fam": "Alpha", "grp": "G",
                        "w": {"today": {"rew": 1}, "30d": {"rew": 5}, "all": {"rew": 9}}},
            "KXB-1-X": {"ev": "KXB-1", "fam": "Beta", "grp": "G", "w": {"30d": {"rew": 2}, "all": {"rew": 2}}},
            "KXE-1-X": {"ev": "KXE-1", "fam": "Alpha", "grp": "G", "pos": 10, "w": {"30d": {"rew": 1}}},
            "KXE-1-Y": {"ev": "KXE-1", "fam": "Alpha", "grp": "G", "w": {"all": {"rew": 3}}},
        },
        "events": {"KXA-1": {"mkts": ["KXA-1-X"]}, "KXB-1": {"mkts": ["KXB-1-X"]},
                   "KXE-1": {"mkts": ["KXE-1-X", "KXE-1-Y"]}},
        "inc": {"f": ["rew"], "fam": {"KXC": ["Gamma", "G"]}, "m": {"KXC-1-X": [4], "KXA-1-X": [9]}},
        "paths": {"m": {"KXA-1-X": {"p": [1]}}},
        "fills": [{"t": "KXB-1-X", "ts": 120.0}],
        "days": {
            "2026-12-24": {"s": 100.0, "e": 200.0, "ok": True, "c": [1, 2], "wc": {"KXB-1": -7},
                           "m": {"KXA-1-X": [1, -2, 3], "KXB-1-X": [2, 0.5, 1], "KXC-1-X": [4, None, 0],
                                 "KXGONE-1-X": [9, 9, 9]}},
            "2026-12-25": {"s": 200.0, "e": 300.0, "ok": True, "c": [3], "wc": {"KXA-1": -5},
                           "m": {"KXE-1-X": [1, 1, 0], "KXE-1-Y": [2, -4, 0]}},
        },
    }


class Split(unittest.TestCase):
    def setUp(self):
        self.m = model()
        self.page, self.parts = L.split(self.m)

    def test_the_model_is_not_changed(self):
        self.assertEqual(self.m, model())

    def test_the_page_carries_whole_events_in_use(self):
        self.assertEqual(set(self.page["markets"]), {"KXA-1-X", "KXE-1-X", "KXE-1-Y"})
        self.assertEqual(self.page["markets"]["KXA-1-X"]["w"], {"today": {"rew": 1}})
        self.assertEqual(self.page["inc"]["m"], {})
        self.assertNotIn("paths", self.page)

    def test_every_market_and_window_is_in_exactly_one_place(self):
        mk, cold = self.parts["mk"], self.parts["cold"]
        got = {t: {**m, "w": {**m["w"], **mk["w"].get(t, {})}} for t, m in self.page["markets"].items()}
        self.assertFalse(set(got) & set(cold["markets"]))
        got.update(cold["markets"])
        self.assertEqual(got, self.m["markets"])
        self.assertEqual(cold["inc"]["m"], {"KXC-1-X": [4]})        # KXA-1-X is a market already
        self.assertEqual(mk["paths"], self.m["paths"])

    def test_a_days_rows_and_the_markets_the_page_lacks(self):
        d = self.parts["d20261224"]
        self.assertEqual(d["m"], self.m["days"]["2026-12-24"]["m"])
        self.assertEqual(d["wc"], {"KXB-1": -7})
        self.assertEqual(set(d["markets"]), {"KXB-1-X"})
        self.assertEqual(set(d["events"]), {"KXB-1"})
        self.assertEqual(d["inc"]["m"], {"KXC-1-X": [4]})
        self.assertEqual(self.parts["d20261225"]["markets"], {})

    def test_family_totals_match_the_full_pages_sums(self):
        """What the full page adds up itself: every row whose market it knows."""
        self.assertEqual(self.page["days"]["2026-12-24"]["ff"], {"Alpha": [1, -2], "Beta": [2, 0.5], "Gamma": [4, 0]})
        self.assertEqual(self.page["days"]["2026-12-25"]["ff"], {"Alpha": [3, -3]})
        for d in self.page["days"].values():
            self.assertNotIn("m", d)
            self.assertIn("c", d)

    def test_only_yesterday_keeps_its_closing_worst_case(self):
        self.assertEqual(self.page["days"]["2026-12-25"]["wc"], {"KXA-1": -5})
        self.assertNotIn("wc", self.page["days"]["2026-12-24"])

    def test_a_familys_days_by_event_and_market(self):
        a = self.parts[self.page["lite"]["spans"]["Alpha"]]
        self.assertEqual(a["m"], {"KXA-1-X": {0: [1, -2]}, "KXE-1-X": {1: [1, 1]}, "KXE-1-Y": {1: [2, -4]}})
        self.assertEqual(a["e"], {"KXA-1": {0: [1, -2]}, "KXE-1": {1: [3, -3]}})

    def test_lite_names_every_part_and_the_markets_only_named(self):
        lite = self.page["lite"]
        self.assertEqual(lite["build"], str(GEN))
        self.assertEqual(lite["parts"], sorted(self.parts))
        self.assertEqual(lite["tfam"], {"KXB-1-X": "Beta"})          # the fill's market
        self.assertEqual(lite["fams"], ["Alpha", "Beta", "Gamma"])

    def test_an_empty_model(self):
        page, parts = L.split({"generated": GEN})
        self.assertEqual((page["markets"], page["days"], set(parts)), ({}, {}, {"mk", "cold"}))

    def test_the_page_and_the_server_agree_on_a_parts_address(self):
        path = os.path.join(os.path.dirname(os.path.abspath(D.__file__)), "imm_dashboard_template.html")
        with open(path, encoding="utf-8") as f:
            self.assertIn('fetch("/imm_dashboard/" + LITE.build + "/" + n + ".json"', f.read())
        for p in self.parts:
            self.assertTrue(S.PART_RE.match(f"/imm_dashboard/{self.page['lite']['build']}/{p}.json"), p)


class Write(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.full = os.path.join(self.d, "imm_dashboard.html")
        with open(self.full, "w") as f:
            f.write("full")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, gen=GEN):
        m = model()
        m["generated"] = gen
        return L.write_light(m, self.d, lambda page: "<p>" + json.dumps(page) + "</p>")

    def off(self):
        with open(os.path.join(self.d, L.OFF_FILE), "w"):
            pass

    def test_the_folder_holds_the_page_and_every_part(self):
        r = self.write()
        folder = os.path.join(self.d, "light", str(GEN))
        _, parts = L.split(model())
        self.assertEqual(set(os.listdir(folder)), {L.INDEX} | {p + ".json.gz" for p in parts})
        self.assertEqual((r["build"], r["parts"]), (str(GEN), len(parts)))
        for name, part in parts.items():
            with gzip.open(os.path.join(folder, name + ".json.gz"), "rt", encoding="utf-8") as f:
                self.assertEqual(json.load(f), json.loads(json.dumps(part)))

    def test_old_builds_and_dead_ones_go(self):
        os.makedirs(os.path.join(self.d, "light", "1798000000.tmp"))
        for i in range(L.KEEP_BUILDS + 2):
            self.write(GEN + i)
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "light"))),
                         [str(GEN + i) for i in range(2, L.KEEP_BUILDS + 2)])

    def test_the_same_second_twice(self):
        self.write()
        self.write()
        self.assertEqual(L.builds(self.d), [str(GEN)])

    def test_current(self):
        self.assertIsNone(L.current(self.d, self.full))              # none written
        self.write()
        self.assertEqual(L.current(self.d, self.full), str(GEN))
        idx = os.path.join(self.d, "light", str(GEN), L.INDEX)
        now = os.stat(self.full).st_mtime
        os.utime(idx, (now - L.MAX_LAG_SECS - 5,) * 2)               # its builds have been failing
        self.assertIsNone(L.current(self.d, self.full))
        os.utime(idx, (now, now))
        self.off()
        self.assertIsNone(L.current(self.d, self.full))

    def test_a_full_page_gives_back_its_model_and_its_page(self):
        m = model()
        m["fills"][0]["note"] = "</script> <!-- \\u00e9"
        html = D.render(m)
        got, render = L.open_page(html)
        self.assertEqual(got, json.loads(json.dumps(m)))
        self.assertEqual(render(got), html)

    def test_a_page_from_an_older_template_is_refused(self):
        with self.assertRaises(ValueError):
            L.open_page('<script>const D = {"generated":1};\nstart();</script>')

    def test_run_on_a_page(self):
        with open(self.full, "w", encoding="utf-8") as f:
            f.write(D.render(model()))
        with mock.patch("builtins.print") as out, mock.patch.object(D, "fast_cores"):
            self.assertEqual(L.main([self.full]), 0)
        self.assertIn("light copy " + str(GEN), out.call_args[0][0])
        self.assertEqual(L.current(self.d, self.full), str(GEN))

    def test_the_real_template_takes_the_light_data(self):
        m = model()
        m["fills"][0]["note"] = "</script>"
        page, _ = L.split(m)
        data = re.search(r"const D = (.*?);\n", D.render(page)).group(1)
        self.assertEqual(json.loads(data)["lite"]["build"], str(GEN))
        self.assertNotIn("</script>", data)


if __name__ == "__main__":
    unittest.main()
