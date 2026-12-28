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


def unpack(p):
    """The template's unpack(), in Python."""
    rows = [{} for _ in range(p["n"] if p["at"] == 0 else len(p["at"]))]
    for k, (ix, vals) in p["k"].items():
        j = 0
        for i, v in enumerate(vals):
            j = i if ix == 0 else j + ix[i]
            rows[j][k] = v
    if p["at"] == 0:
        return rows
    out, j = [None] * p["n"], 0
    for i, d in enumerate(p["at"]):
        j += d
        out[j] = rows[i]
    return out


class Pack(unittest.TestCase):
    def test_nothing_is_lost(self):
        for rows in ([], [None], [None, None], [{}], [{"a": 1}], [{"a": None}, {"b": [1, {"c": 2}]}, {"a": 0, "b": ""}],
                     [None, {"a": 1}, None, None, {"b": 2, "a": 3}, {"b": 4}, None], [{"a": 1}, {"a": 2}]):
            self.assertEqual(unpack(json.loads(json.dumps(L.pack(rows)))), rows)


class Stage(unittest.TestCase):
    def setUp(self):
        self.m = model()
        a, e = self.m["markets"]["KXA-1-X"], self.m["markets"]["KXE-1-X"]
        a["w"].update({"today": {"rew": 1, "pnl": -30, "fills": 2}, "yesterday": {"rew": 4, "pnl": 5},
                       "7d": {"rew": 6, "pnl": 7}, "h1": {"rew": 0.5}})
        a["cur"] = {"q": 2, "usd": 36.0}
        e.update({"sel": True, "guard": [], "u": -3, "risk": 8})
        e["w"]["today"] = {"rew": None, "pnl": 12}
        self.m["events"]["KXE-1"].update(wc=[-9, -10, "strikes"], fam="Alpha", grp="Other group")
        self.m["windows"].update({"7d": {}, "h1": {}})
        self.m["curves"] = {"today": [[1, 2, 3]], "all": [[4, 5, 6]]}
        self.m["days"]["2026-12-24"]["fc"] = {"f": 1}
        self.m.update(cash={"path": 1}, evq=[1], fday={"rest": 2}, changes=[3], new_key={"kept": 1},
                      opp={"new_groups": {"72": [{"ser": "KXN", "flag": "promising", "g_est": 5, "note": "long"}, {"ser": "KXO"}], "24": []},
                           "unquoted": {"rows": [{"series": "KXU", "x1": 3, "promising": True, "z": 1}, {"series": "KXV"}]}})
        self.split = L.split(self.m)
        self.first, self.parts = L.stage(*self.split)

    def test_the_inputs_are_not_changed(self):
        page, parts = L.split(self.m)
        self.assertEqual((page, parts), self.split)

    def test_the_first_screen_holds_no_market(self):
        for k in ("markets", "events", "inc", "fills", "cash", "evq", "fday", "changes"):
            self.assertNotIn(k, self.first)
        self.assertEqual(self.first["new_key"], {"kept": 1})         # a key no part names stays
        self.assertEqual(self.first["curves"], {"today": [[1, 2, 3]]})
        self.assertEqual(self.first["days"], {"2026-12-24": {"s": 100.0, "e": 200.0, "ok": True},
                                              "2026-12-25": {"s": 200.0, "e": 300.0, "ok": True}})
        self.assertEqual(self.first["opp"], {"new_groups": {"72": [{"ser": "KXN", "flag": "promising", "g_est": 5}]},
                                             "unquoted": {"rows": [{"series": "KXU", "x1": 3, "promising": True}]}, "errors": None})

    def test_the_parts_give_the_page_back(self):
        page, p = self.split[0], json.loads(json.dumps(self.parts))
        b = p["base"]
        events, rows, got = {}, iter(zip(b["t"], unpack(b["m"]))), {}
        for ev, n, e in zip(b["ev"], b["n"] + [0] * len(b["ev"]), unpack(b["e"])):
            for s, m in [next(rows) for _ in range(n)]:
                got[s[1:] if s[:1] == "=" else ev + s] = {**{k: e[k] for k in L.EVENT_KEYS if k in e}, **m, "ev": ev, "w": {}}
            events[ev] = {"mkts": [t for t in got if got[t]["ev"] == ev], **e}
        order = list(got)
        for t, c in zip(order, unpack(b["cur"])):
            if c:
                got[t]["cur"] = c
        p7 = {t: m.pop("p7") for t, m in got.items()}
        self.assertEqual(p7, {"KXA-1-X": 7, "KXE-1-X": None, "KXE-1-Y": None})
        for part in p.values():
            for k, rows in (part.get("win") or {}).items():
                for t, r in zip(order, unpack(rows)):
                    if r is not None:
                        got[t]["w"][k] = r
        self.assertEqual(got, page["markets"])
        self.assertEqual(events, page["events"])
        self.assertEqual(unpack(p["fills"]["fills"]), page["fills"])
        days = {iso: dict(d) for iso, d in self.first["days"].items()}
        for n in L.BG:
            for iso, d in p[n].get("days", {}).items():
                days[iso].update(d)
        for iso, d in days.items():
            d["c"] = p["d" + iso.replace("-", "")]["c"]
        self.assertEqual(days, json.loads(json.dumps(page["days"])))
        top = {**self.first, **{k: v for n in L.BG for k, v in p[n].get("top", {}).items()}}
        for k in ("cash", "evq", "fday", "changes", "opp", "new_key"):
            self.assertEqual(top[k], self.m[k])
        self.assertEqual({**top["curves"], **p["mk"]["curves"]}, self.m["curves"])

    def test_an_events_own_list_of_markets_is_sent_when_it_differs(self):
        self.m["events"]["KXE-1"]["mkts"].reverse()
        _, parts = L.stage(*L.split(self.m))
        e = dict(zip(parts["base"]["ev"], unpack(parts["base"]["e"])))
        self.assertEqual(e["KXE-1"]["mkts"], ["KXE-1-Y", "KXE-1-X"])
        self.assertNotIn("mkts", e["KXA-1"])

    def test_a_market_repeats_nothing_of_its_event(self):
        b = self.parts["base"]
        self.assertEqual((b["ev"], b["n"], b["t"]), (["KXA-1", "KXE-1"], [1, 2], ["-X", "-X", "-Y"]))
        self.assertEqual(unpack(b["m"])[1], {"grp": "G", "pos": 10, "sel": True, "guard": [], "u": -3, "risk": 8, "p7": None})

    def test_a_ticker_that_is_not_its_events_name_and_more(self):
        self.m["markets"]["KXODD"] = {"ev": "KXA-1", "fam": "Alpha", "grp": "G", "w": {"today": {"rew": 1}}}
        self.m["markets"]["KXLONE-1"] = {"ev": "KXLONE-1", "fam": "Alpha", "grp": "G", "w": {"today": {"rew": 1}}}    # no event row
        b = L.stage(*L.split(self.m))[1]["base"]
        self.assertEqual(b["t"], ["-X", "=KXODD", "-X", "-Y", ""])
        self.assertEqual(unpack(b["e"])[2], None)

    def test_the_summarys_sums(self):
        lite = self.first["lite"]
        t = lite["tot"]["today"]
        self.assertEqual({k: v for k, v in t.items() if v}, {"rew": 1, "pnl": -18, "fills": 2, "q2": 1, "qev": 1, "restNow": 36,
                                                            "held": 1, "u": -3, "risk": 8, "npos": 1})
        self.assertEqual(lite["tot"]["yesterday"]["rew"], 4)
        self.assertEqual(lite["big"]["today"], ["KXA-1-X", -30])
        self.assertEqual(lite["wc"], -9)
        self.assertNotIn("30d", lite["tot"])

    def test_lite_names_the_parts_and_what_each_window_needs(self):
        lite = self.first["lite"]
        self.assertEqual(lite["parts"], sorted(self.parts))
        self.assertEqual(lite["bg"][0], "base")
        self.assertTrue(set(lite["bg"]) < set(self.parts))
        self.assertEqual(lite["win"], {"yesterday": ["wy"], "7d": ["w7"], "h1": ["wm"]})

    def test_an_empty_model(self):
        first, parts = L.stage(*L.split({"generated": GEN}))
        self.assertEqual(set(parts), {"mk", "cold"} | set(L.BG))
        self.assertEqual(first["lite"]["tot"], {})

    def test_every_background_part_is_one_the_page_and_the_server_know(self):
        path = os.path.join(os.path.dirname(os.path.abspath(D.__file__)), "imm_dashboard_template.html")
        with open(path, encoding="utf-8") as f:
            needs = re.search(r"const NEEDS = \{(.*?)\};", f.read(), re.S).group(1)
        self.assertEqual(set(re.findall(r'"(\w+)"', needs)) - {"W", "M"} - set(L.BG), set())
        for p in self.parts:
            self.assertTrue(S.PART_RE.match(f"/imm_dashboard/{GEN}/{p}.json"), p)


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
        return L.write_light(m, self.d, L.open_page(D.render(m))[1])

    def apps(self):
        return sorted(n for n in os.listdir(os.path.join(self.d, "light")) if n.startswith("app-"))

    def off(self):
        with open(os.path.join(self.d, L.OFF_FILE), "w"):
            pass

    def test_the_folder_holds_the_page_and_every_part(self):
        r = self.write()
        folder = os.path.join(self.d, "light", str(GEN))
        _, parts = L.stage(*L.split(model()))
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
                         [str(GEN + i) for i in range(2, L.KEEP_BUILDS + 2)] + self.apps())
        self.assertEqual(len(self.apps()), 1)                        # the same program, build after build

    def test_the_page_names_its_program(self):
        self.write()
        light = os.path.join(self.d, "light")
        with gzip.open(os.path.join(light, str(GEN), L.INDEX), "rt", encoding="utf-8") as f:
            html = f.read()
        src = re.search(r'<script defer src="([^"]+)" onerror="appAgain\(\)">', html).group(1)
        self.assertEqual(S.APP_RE.match(src).group(1) + ".gz", self.apps()[0])
        self.assertLess(html.index(src), html.index("<style>"))
        self.assertEqual(json.loads(re.search(r"const D = (.*?);\n</script>", html).group(1))["lite"]["build"], str(GEN))
        with gzip.open(os.path.join(light, self.apps()[0]), "rt", encoding="utf-8") as f:
            app = f.read()
        self.assertTrue(app.startswith('"use strict";'))
        self.assertIn("function renderAll()", app)
        self.assertNotIn("function renderAll()", html)

    def test_the_last_programs_are_kept_for_pages_still_open(self):
        root = os.path.join(self.d, "light")
        os.makedirs(root)
        shells = [L.Shell("<style>", f"; v{i}()</script>") for i in range(L.KEEP_APPS + 1)]
        for i, sh in enumerate(shells):
            L.write_app(root, sh)
            os.utime(os.path.join(root, f"app-{sh.app_id}.js.gz"), (GEN + i,) * 2)
        self.assertEqual(self.apps(), sorted(f"app-{sh.app_id}.js.gz" for sh in shells[1:]))
        L.write_app(root, shells[1])                                 # back to an older one: it is the newest again
        L.write_app(root, L.Shell("<style>", "; w()</script>"))
        self.assertIn(f"app-{shells[1].app_id}.js.gz", self.apps())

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
        got, shell = L.open_page(html)
        self.assertEqual(got, json.loads(json.dumps(m)))
        self.assertEqual(shell.full(got), html)
        data = re.search(r"const D = (.*?);\n</script>", shell.light(got)).group(1)
        self.assertNotIn("</script>", data)
        self.assertEqual(json.loads(data.replace("<\\!--", "<!--")), got)

    def test_a_page_from_an_older_template_is_refused(self):
        for code in ("start();", "const LITE = D.lite;"):            # before the light page, and its first version
            with self.assertRaises(ValueError):
                L.open_page('<script>const D = {"generated":1};\n' + code + "</script>")

    def test_run_on_a_page(self):
        with open(self.full, "w", encoding="utf-8") as f:
            f.write(D.render(model()))
        with mock.patch("builtins.print") as out, mock.patch.object(D, "fast_cores"), \
                mock.patch("imm_dash_cards.cards", return_value=None), mock.patch("imm_dash_cards.scoreboard", return_value=None):
            self.assertEqual(L.main([self.full]), 0)
        self.assertIn("light copy " + str(GEN), out.call_args[0][0])
        self.assertEqual(L.current(self.d, self.full), str(GEN))

    def test_the_reviews_cards_are_on_the_first_screen_and_never_stop_the_page(self):
        """Jack 2026-12-28: "Do all" -- the capital map and the decisions
        waiting, from the daily review's books (imm_dash_cards)."""
        with open(self.full, "w", encoding="utf-8") as f:
            f.write(D.render(model()))
        cards = {"capital": {"d": "2026-12-28", "rows": [{"key": "imm_pays", "label": "pays", "markets": 1, "value": 5.0}]},
                 "decisions": {"n": 2, "p1": 1, "top": []}}
        for got, want in ({"return_value": cards}, cards), ({"side_effect": OSError("no ledger")}, None):
            with mock.patch("builtins.print") as out, mock.patch.object(D, "fast_cores"), \
                    mock.patch("imm_dash_cards.scoreboard", return_value=None), \
                    mock.patch("imm_dash_cards.cards", **got) as read:
                self.assertEqual(L.main([self.full]), 0)
            self.assertEqual(read.call_args[0][0], self.d)
            with gzip.open(os.path.join(self.d, L.LIGHT_DIR, str(GEN), "index.html.gz"), "rt", encoding="utf-8") as f:
                first = json.loads(re.search(r"const D = (.*?);\n</script>", f.read(), re.S).group(1))
            self.assertEqual(first["cards"], want)
            said = [c[0][0] for c in out.call_args_list]
            self.assertEqual(any("no review cards: OSError: no ledger" in s for s in said), want is None)

    def test_the_scoreboard_joins_the_cards_and_either_goes_out_without_the_other(self):
        """Jack 2026-12-28: "Build all" -- paid, tax, firm, limits and the sections opened."""
        with open(self.full, "w", encoding="utf-8") as f:
            f.write(D.render(model()))
        cap, board = {"capital": {"d": "2026-12-28"}, "decisions": None}, {"paid": {"wins": []}, "tax": None}
        for cards, sb, want, word in (
                ({"return_value": cap}, {"return_value": board}, dict(cap, **board), None),
                ({"side_effect": OSError("no ledger")}, {"return_value": board}, board, "no review cards: OSError"),
                ({"return_value": cap}, {"side_effect": ValueError("bad csv")}, cap, "no scoreboard: ValueError: bad csv")):
            with mock.patch("builtins.print") as out, mock.patch.object(D, "fast_cores"), \
                    mock.patch("imm_dash_cards.cards", **cards), mock.patch("imm_dash_cards.scoreboard", **sb) as read:
                self.assertEqual(L.main([self.full]), 0)
            self.assertEqual(read.call_args[0][0], self.d)
            with gzip.open(os.path.join(self.d, L.LIGHT_DIR, str(GEN), "index.html.gz"), "rt", encoding="utf-8") as f:
                first = json.loads(re.search(r"const D = (.*?);\n</script>", f.read(), re.S).group(1))
            self.assertEqual(first["cards"], want)
            said = [c[0][0] for c in out.call_args_list]
            mine = [x for x in said if "review cards" in x or "scoreboard" in x]
            self.assertEqual(len(mine), 0 if word is None else 1, said)
            self.assertTrue(word is None or word in mine[0], said)

    def test_a_page_left_open_for_two_hours_still_finds_its_parts(self):
        self.assertEqual(L.KEEP_BUILDS, 12)              # 6 until 2026-12-28: one hour of 10-minute builds

    def test_kalshis_share_goes_out_with_base_and_never_stops_the_page(self):
        with open(self.full, "w", encoding="utf-8") as f:
            f.write(D.render(model()))
        sh = {"f": ["mkts"], "asof": 1, "d": {"2026-12-25": [1]}}
        for got, want in ({"return_value": sh}, sh), ({"side_effect": OSError("no list")}, None):
            with mock.patch("builtins.print") as out, mock.patch.object(D, "fast_cores"), \
                    mock.patch("imm_dash_cards.cards", return_value=None), mock.patch("imm_dash_cards.scoreboard", return_value=None), \
                    mock.patch("imm_share_days.share_days", **got):
                self.assertEqual(L.main([self.full]), 0)
            with gzip.open(os.path.join(self.d, L.LIGHT_DIR, str(GEN), "base.json.gz")) as f:
                self.assertEqual(json.load(f)["top"]["shares"], want)
            said = [c[0][0] for c in out.call_args_list]
            self.assertEqual(any("no share of Kalshi's programs: OSError: no list" in s for s in said), want is None)

    def test_the_real_template_takes_the_light_data(self):
        m = model()
        m["fills"][0]["note"] = "</script>"
        page, _ = L.split(m)
        data = re.search(r"const D = (.*?);\n", D.render(page)).group(1)
        self.assertEqual(json.loads(data)["lite"]["build"], str(GEN))
        self.assertNotIn("</script>", data)


if __name__ == "__main__":
    unittest.main()
