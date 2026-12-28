"""imm_families: the family rules the bot reads without the page builder."""
import imm_test_sandbox  # never the live run-logs
imm_test_sandbox.install()
import ast
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import imm_dashboard as dash
import imm_families as F

HERE = os.path.dirname(os.path.abspath(__file__))


def source(name):
    with open(os.path.join(HERE, name), encoding="utf-8", errors="replace") as f:
        return f.read()


class TheBotReadsThisFileAlone(unittest.TestCase):
    """Jack 2026-12-28: "Do all", to "stop dashboard edits restarting the
    bot": the bot restarts when a module it loaded changes, and it loaded the
    5,800-line page builder for one function."""

    def test_it_needs_nothing_but_the_standard_library(self):
        names = set()
        for n in ast.walk(ast.parse(source("imm_families.py"))):
            if isinstance(n, ast.Import):
                names |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                names.add((n.module or "").split(".")[0])
        self.assertEqual(names, {"json", "os", "re", "sys", "time"})

    def test_no_module_the_bot_loads_imports_the_page_builder(self):
        for name in ("incentive_mm.py", "imm_defense.py", "imm_families.py"):
            for n in ast.walk(ast.parse(source(name))):
                mods = ([a.name for a in n.names] if isinstance(n, ast.Import)
                        else [n.module or ""] if isinstance(n, ast.ImportFrom) else [])
                self.assertFalse([m for m in mods if m.split(".")[0] == "imm_dashboard"], (name, getattr(n, "lineno", 0)))

    def test_the_page_builder_hands_every_name_back(self):
        tops = [n for n in vars(F) if not n.startswith("__")]
        own = {"json", "os", "re", "sys", "time", "STATUS_DIR", "DASH_DIR", "CACHE_DIR", "_imm_mod", "_OWN", "LOAD_TRIES",
               "LOAD_RETRY_SECS", "_page", "_at", "_load_json"}
        for n in tops:
            if n in own:
                continue
            self.assertIs(getattr(dash, n, None), getattr(F, n), n)
        self.assertIs(dash.family_of, F.family_of)
        self.assertTrue(dash.FAMILY_HOST)


class TheSameAnswerEitherWay(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.cache = os.path.join(self.d, "dashboard", "cache")
        os.makedirs(self.cache)
        self._old = (dash.STATUS_DIR, dash.CACHE_DIR, dash._imm_mod)
        dash.STATUS_DIR, dash.CACHE_DIR, dash._imm_mod = self.d, self.cache, None
        self.addCleanup(self.restore)

    def restore(self):
        dash.STATUS_DIR, dash.CACHE_DIR, dash._imm_mod = self._old
        F.series_meta(force=True)

    def meta(self, series):
        with open(os.path.join(self.cache, F.SERIES_META_CACHE), "w", encoding="utf-8") as f:
            json.dump({"series": series}, f)
        F.series_meta(force=True)

    def test_the_rules_follow_the_page_modules_folders_while_it_is_loaded(self):
        self.assertIs(F._page(), dash)
        self.assertEqual(F._at("CACHE_DIR"), self.cache)
        self.assertEqual(F.family_of("KXZZZQ")[0], "Other prints")
        self.meta({"KXZZZQ": {"c": "Elections", "t": [], "s": []}})
        self.assertEqual(F.family_of("KXZZZQ")[0], "Elections")
        self.assertEqual(dash.family_of("KXZZZQ"), F.family_of("KXZZZQ"))

    def test_the_bots_election_list_rules_when_the_build_imported_the_bot(self):
        class Bot:
            ELECTION_EXCLUDE = frozenset()

            @staticmethod
            def election_series(s):
                return s == "KXZZZBOT"
        self.assertNotEqual(F.family_of("KXZZZBOT")[0], "Elections")
        dash._imm_mod = Bot
        self.assertEqual(F.family_of("KXZZZBOT")[0], "Elections")

    def test_without_the_page_module_it_reads_its_own_folders(self):
        """The bot's process: imm_dashboard is never loaded there."""
        self.meta({"KXZZZQ": {"c": "Elections", "t": [], "s": []}})
        own = {"STATUS_DIR": self.d, "CACHE_DIR": self.cache, "_imm_mod": None}
        with mock.patch.dict(sys.modules, {"imm_dashboard": None}), mock.patch.dict(F._OWN, own):
            self.assertIsNone(F._page())
            self.assertEqual(F._at("STATUS_DIR"), self.d)
            self.assertEqual(F._load_json(os.path.join(self.cache, F.SERIES_META_CACHE))["series"]["KXZZZQ"]["c"], "Elections")
            self.assertEqual(F._load_json(os.path.join(self.cache, "none.json"), {"a": 1}), {"a": 1})
            F.series_meta(force=True)
            self.assertEqual(F.family_of("KXZZZQ")[0], "Elections")
            self.assertEqual(F.family_of("KXRT"), ("Rotten Tomatoes", "KXRT"))
            self.assertEqual(F.family_of("KXWCMENTION")[0], "Other mentions")

    def test_the_builds_own_copy_outranks_an_importers(self):
        """python imm_dashboard.py: the page module is __main__, and a module it
        imports may load a second copy named imm_dashboard."""
        class Main:
            FAMILY_HOST = True
            STATUS_DIR, CACHE_DIR, _imm_mod = "S", "C", None
        with mock.patch.dict(sys.modules, {"__main__": Main}):
            self.assertIs(F._page(), Main)
            self.assertEqual(F._at("CACHE_DIR"), "C")
        self.assertIs(F._page(), dash)

    def test_its_own_folders_are_the_page_builders(self):
        self.assertEqual((F.STATUS_DIR, F.CACHE_DIR), (self._old[0], self._old[1]))


if __name__ == "__main__":
    unittest.main()
