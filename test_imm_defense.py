"""imm_defense.py: P5's risk classes, the loss halt's arithmetic, the registry of new
series and the weekly score's overrides (Jack 2026-12-06: "build p5 and 7")."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import imm_defense as d


class ClassTests(unittest.TestCase):
    def test_classes_by_name_rules(self):
        # name rules the dashboard and the module read without any series meta
        self.assertEqual(d.defense_class("KXEURUSD"), "live_price")
        self.assertEqual(d.defense_class("KXGOLDD"), "live_price")
        self.assertEqual(d.defense_class("KXBTCD"), "live_price")
        self.assertEqual(d.defense_class("KXTRUMPMENTION"), "mention")
        self.assertEqual(d.defense_class("KXEARNINGSMENTIONNVDA"), "mention")
        self.assertIn(d.defense_class("KXWHATEVER"), d.CLASSES)

    def test_the_standard_sets(self):
        for c in d.CLASSES:
            self.assertEqual(d.class_default(c, "join_wait"), "on")
            self.assertEqual(d.class_default(c, "loss_halt"), "on")
        # Jack's MENTION word exemptions, carried by class
        self.assertEqual(d.class_default("mention", "toxic"), "exempt")
        self.assertEqual(d.class_default("mention", "sweep"), "exempt")
        self.assertEqual(d.class_default("weather", "toxic"), "on")
        self.assertEqual(d.class_default("nope", "toxic"), "on")


class LossHaltTests(unittest.TestCase):
    def test_limit(self):
        self.assertEqual(d.loss_limit(0.0, 0.05, 50.0, 0.0), 50.0)            # the floor
        self.assertEqual(d.loss_limit(4000.0, 0.05, 50.0, 0.0), 200.0)        # 5% of size
        self.assertEqual(d.loss_limit(400000.0, 0.05, 50.0, 1000.0), 1000.0)  # the cap
        self.assertEqual(d.loss_limit(None, 0.05, 25.0, 0.0), 25.0)

    def test_new_fill_pnl(self):
        # buy 10 at 40, sell 10 at 45, mark 50: the round trip's +$0.50
        self.assertAlmostEqual(d.new_fill_pnl([("A", 10, 40), ("A", -10, 45)], {"A": 50}), 0.5)
        # a bid filled and the price fell: a loss; an open fill with no mark counts 0
        self.assertAlmostEqual(d.new_fill_pnl([("A", 100, 30), ("B", 5, 10)], {"A": 22}), -8.0)
        # a sale (ask filled) and the price rose: a loss
        self.assertAlmostEqual(d.new_fill_pnl([("A", -200, 60)], {"A": 65}), -10.0)
        # no mark yet: marked at its own last fill, so a round trip keeps what it realized
        self.assertAlmostEqual(d.new_fill_pnl([("B", 10, 40), ("B", -10, 45)], {}), 0.5)
        self.assertAlmostEqual(d.new_fill_pnl([("B", -10, 45), ("B", 10, 50)], {}), -0.5)
        self.assertAlmostEqual(d.new_fill_pnl(iter([("B", 10, 40)]), {}), 0.0)   # any iterable


class RegistryTests(unittest.TestCase):
    def test_seed_then_new(self):
        reg = d.seed_registry(["KXA", "KXB", ""], "2026-12-14")
        self.assertEqual(reg["seeded"], "2026-12-14")
        self.assertFalse(d.is_new(reg, "KXA"))
        self.assertFalse(d.is_new(reg, "KXC"))                 # never seen: not yet new
        self.assertTrue(d.note_series(reg, "KXC", "2026-12-15"))
        self.assertFalse(d.note_series(reg, "KXC", "2026-12-16"))
        self.assertTrue(d.is_new(reg, "KXC"))
        self.assertEqual(reg["series"]["KXC"]["first"], "2026-12-15")
        self.assertFalse(d.note_series(reg, "KXA", "2026-12-15"))
        self.assertFalse(d.is_new(reg, "KXA"))

    def test_save_load(self):
        sd = tempfile.mkdtemp(prefix="p5_reg_")
        self.assertEqual(d.load_registry(sd), {})
        reg = d.seed_registry(["KXA"], "2026-12-14")
        d.note_series(reg, "KXB", "2026-12-15")
        d.save_registry(sd, reg)
        self.assertEqual(d.load_registry(sd), reg)
        with open(os.path.join(sd, d.REGISTRY_FILE), "w") as f:
            f.write("{broken")
        self.assertEqual(d.load_registry(sd), {})


class OverrideTests(unittest.TestCase):
    def _write(self, sd, defenses):
        with open(os.path.join(sd, d.OVERRIDES_FILE), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "defenses": defenses}, f)

    def test_live_actions_only(self):
        sd = tempfile.mkdtemp(prefix="p5_ov_")
        now = datetime(2026, 12, 20, tzinfo=timezone.utc)
        live = (now + timedelta(days=3)).isoformat()
        gone = (now - timedelta(days=1)).isoformat()
        self._write(sd, {
            "toxic": {"all": None, "classes": {"weather": {"mode": "dry", "until": live},
                                               "politics": {"mode": "dry", "until": gone}}},
            "join_wait": {"all": {"mode": "dry", "until": live}, "classes": {}},
            "sweep": {"all": {"mode": "dry", "until": live}},             # a tail defense: never
            "loss_halt": {"all": {"mode": "dry", "until": live}}})
        ov = d.load_overrides(sd, now.timestamp())
        self.assertEqual(sorted(ov), ["join_wait", "toxic"])
        self.assertEqual(d.override_mode(ov, "toxic", "weather"), "dry")
        self.assertIsNone(d.override_mode(ov, "toxic", "politics"))      # expired
        self.assertIsNone(d.override_mode(ov, "toxic", "mention"))
        self.assertEqual(d.override_mode(ov, "join_wait", "anything"), "dry")
        self.assertIsNone(d.override_mode(ov, "sweep", "weather"))
        self.assertIsNone(d.override_mode({}, "toxic", "weather"))

    def test_missing_or_broken_file(self):
        sd = tempfile.mkdtemp(prefix="p5_ov_")
        self.assertEqual(d.load_overrides(sd), {})
        with open(os.path.join(sd, d.OVERRIDES_FILE), "w") as f:
            f.write("nope")
        self.assertEqual(d.load_overrides(sd), {})


if __name__ == "__main__":
    unittest.main()
