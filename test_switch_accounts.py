"""THE SWITCH-OVER'S FILE STEPS (switch_accounts.py) and THE CRYPTO BOTS' OWN KEY
(crypto_touch_mm.build_bot_client). Temp folders, throwaway keys, no network."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ed25519

import crypto_touch_mm as ctm
import imm_single_instance as one
import imm_two_accounts as two
import switch_accounts as sw

OLD, NEW = "c3204983-77fc-491b-99f7-136600698178", "bbbbbbbb-0000-0000-0000-000000000002"
NOW = datetime(2027, 1, 8, 15, 0, tzinfo=timezone.utc)


class Folders(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="switch_acc_")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.said = []

    def put(self, rel, text):
        p = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text if isinstance(text, str) else json.dumps(text))
        return p

    def tree(self, *skip):
        out = {}
        for r, _d, fs in os.walk(self.root):
            for f in fs:
                rel = os.path.relpath(os.path.join(r, f), self.root).replace("\\", "/")
                if not any(s in rel for s in skip):
                    with open(os.path.join(r, f), "rb") as h:
                        out[rel] = h.read()
        return out


class TestBots(Folders):
    def setUp(self):
        super().setUp()
        self.a, self.b = os.path.join(self.root, "imm"), os.path.join(self.root, "imm-b")
        self.put("imm/imm_state.json", {"account_key_id": OLD})
        self.put("imm-b/imm_state.json", {"account_key_id": NEW})
        self.put("imm/comp_hedge_jobs.json", "old jobs")
        self.put("imm/market_stop.json", "stops")
        self.put("imm-b/market_stop.json", "a copy")
        self.put("imm/mirror_sibling.txt", "b")
        self.put("imm/mirror/registry.sqlite", "orders")
        self.put(f"imm/fills_{datetime.now(timezone.utc).date()}.jsonl", "old fills")
        self.put("imm/fills_2026-12-01.jsonl", "history")

    def step(self, do, key):
        return sw.step_bots(do, self.a, self.b, key, self.said.append)

    def test_each_account_takes_its_files_and_the_same_command_is_the_way_back(self):
        was = self.tree(".lock", ".holder", "holder", "switch-", "registry")
        self.assertEqual(self.step(True, NEW), 0, self.said)
        self.assertEqual((sw.state_key(self.a), sw.state_key(self.b)), (NEW[:8], OLD[:8]))
        now = self.tree("switch-")
        self.assertEqual(now["imm-b/comp_hedge_jobs.json"], b"old jobs")          # the old account's record
        self.assertNotIn("imm/comp_hedge_jobs.json", now)
        self.assertEqual(now["imm/market_stop.json"], b"stops")                   # an input stays
        self.assertEqual(now["imm/fills_2026-12-01.jsonl"], b"history")
        self.assertNotIn("imm/mirror/registry.sqlite", now)
        self.assertNotIn("imm/mirror_sibling.txt", now)                           # the main bot runs alone
        with mock.patch.object(sw.time, "strftime", return_value="switch-back"):
            self.assertEqual(self.step(True, OLD), 0, self.said)
        self.assertEqual(self.tree(".lock", ".holder", "holder", "switch-", "registry"), was)

    def test_it_says_only_until_do_and_does_nothing_twice(self):
        was = self.tree()
        self.assertEqual(self.step(False, NEW), 0)
        self.assertIn("nothing moved", self.said[-1])
        self.assertEqual(self.step(True, OLD), 0)                                 # the key pairs not swapped yet
        self.assertIn("already match", self.said[-1])
        self.assertEqual(self.step(True, "dddddddd"), 2)                          # somebody else's key
        self.assertEqual(self.tree(), was)

    def test_refused_while_either_bot_runs(self):
        for folder, inst in ((self.a, "a"), (self.b, "b")):
            lock, _ = one.acquire(folder, inst, "live", wait=0)
            try:
                self.assertEqual(self.step(True, NEW), 2)
                self.assertIn(f"bot {inst} is running", self.said[-1])
                self.assertEqual(sw.state_key(self.a), OLD[:8])
            finally:
                lock.release()
        self.assertEqual(self.step(True, NEW), 0)                                 # and the locks were let go

    def test_one_file_that_will_not_move_puts_everything_back(self):
        pairs = sw.bot_pairs(self.a, self.b)
        was, real = self.tree("keep"), os.replace
        for bad in range(1, 6):
            n = [0]

            def flaky(x, y):
                n[0] += 1
                if n[0] == bad:
                    raise PermissionError(13, "in use")
                real(x, y)
            with mock.patch.object(sw.os, "replace", flaky), self.assertRaises(OSError):
                sw.exchange(pairs, os.path.join(self.root, f"keep{bad}"))
            self.assertEqual(self.tree("keep"), was, f"move {bad}")


class TestEmail(Folders):
    def setUp(self):
        super().setUp()
        self.put("pd/balance_history.csv", "old")
        self.put("pd/account_b_history.csv", "new")
        for d in ("2027-01-06", "2027-01-07"):
            self.put(f"pd/pf_snapshot_{d}.json", {"date": d, "account": ["c2283936", "aaaaaaaa"]})
        self.put("pd/account_b_snapshot_2027-01-07.json", {"date": "2027-01-07", "account": ["bbbbbbbb"]})
        self.put("cache/cash_seg_2027-01-06.json", "{}")
        self.put("cache/other.json", "{}")

    def step(self, do, letter, now=NOW):
        return sw.step_email(do, os.path.join(self.root, "pd"), os.path.join(self.root, "cache"), letter, now,
                             self.said.append)

    def test_the_mornings_change_places_and_back(self):
        was = self.tree("account_b_switch", "cash_seg")
        self.assertEqual(self.step(True, "B"), 0, self.said)
        now = self.tree("account_b_switch")
        self.assertEqual((now["pd/balance_history.csv"], now["pd/account_b_history.csv"]), (b"new", b"old"))
        self.assertIn(b"bbbbbbbb", now["pd/pf_snapshot_2027-01-07.json"])
        self.assertNotIn("pd/pf_snapshot_2027-01-06.json", now)                   # the new account had none
        self.assertIn(b"c2283936", now["pd/account_b_snapshot_2027-01-06.json"])
        self.assertNotIn("cache/cash_seg_2027-01-06.json", now)
        self.assertIn("cache/other.json", now)
        self.assertEqual(self.step(True, "B"), 0)
        self.assertIn("already match", self.said[-1])
        with mock.patch.object(sw.time, "strftime", return_value="account_b_switch-back"):
            self.assertEqual(self.step(True, "A"), 0, self.said)
        self.assertEqual(self.tree("account_b_switch", "cash_seg"), was)

    def test_refused_unnamed_at_seven_and_silent_without_do(self):
        was = self.tree()
        self.assertEqual(self.step(False, "B"), 0)
        self.assertEqual(self.step(True, "B", datetime(2027, 1, 8, 12, 5, tzinfo=timezone.utc)), 2)
        self.assertEqual(self.tree(), was)
        self.put("pd/pf_snapshot_2027-01-07.json", {"date": "2027-01-07"})
        self.assertEqual(self.step(True, "B"), 2)
        self.assertIn("does not name its account", self.said[-1])

    def test_a_letter_stays_with_its_account(self):
        none = lambda _n: None                                                    # noqa: E731
        path = {"IMM_KALSHI_PRIVATE_KEY_PATH": "x"}
        self.assertEqual(two.letters({}, none), ("A", "B"))
        self.assertEqual(two.letters({**path, "IMM_KALSHI_API_KEY_ID": OLD}, none), ("A", "B"))
        self.assertEqual(two.letters({**path, "IMM_KALSHI_API_KEY_ID": "C2283936-1"}, none), ("A", "B"))
        self.assertEqual(two.letters({**path, "IMM_KALSHI_API_KEY_ID": NEW}, none), ("B", "A"))
        self.assertEqual(two.letters({"IMM_KALSHI_API_KEY_ID": NEW}, none), ("A", "B"))   # half-set: an error


class TestCryptoKey(Folders):
    def setUp(self):
        super().setUp()
        self.key = ed25519.Ed25519PrivateKey.generate()
        pem = self.key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode()
        self.named = self.put("named.txt", f"Kalshi-Key-Id: {NEW}\n{pem}")
        self.bare = self.put("bare.txt", pem)
        self.empty = self.put("empty.txt", f"Kalshi-Key-Id: {NEW}\n")
        self.client, self.logs = mock.Mock(), []
        for p in (mock.patch.object(ctm, "ExchangeClient", self.client),
                  mock.patch.object(ctm, "build_client", mock.Mock(return_value="the old way")),
                  mock.patch.object(ctm, "log", self.logs.append), mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)

    def build(self, value):
        return ctm.build_bot_client(read_user=lambda n: value if n == ctm.CRYPTO_KEY_VAR else None)

    def test_unset_is_exactly_as_before(self):
        for v in (None, "", "  "):
            self.assertEqual(self.build(v), "the old way")
        self.client.assert_not_called()

    def test_the_named_file_signs_and_is_checked_once(self):
        self.build(self.named)
        kw = self.client.call_args.kwargs
        self.assertEqual(kw["key_id"], NEW)
        raw = lambda k: k.public_key().public_bytes_raw()                         # noqa: E731
        self.assertEqual(raw(kw["private_key"]), raw(self.key))
        self.client.return_value.get_balance.assert_called_once_with()
        self.assertIn("signing with key bbbbbbbb...", self.logs[-1])
        ctm.build_client.assert_not_called()

    def test_missing_unnamed_or_empty_is_refused_and_no_other_key_is_tried(self):
        for p in (self.bare, self.empty, self.named + ".typo", self.root):
            with self.assertRaises(ValueError):
                self.build(p)
            self.assertIn("start REFUSED", self.logs[-1])
        self.client.assert_not_called()
        ctm.build_client.assert_not_called()

    def test_a_key_kalshi_refuses_stops_the_start(self):
        self.client.return_value.get_balance.side_effect = RuntimeError("HTTP 401")
        with self.assertRaises(RuntimeError):
            self.build(self.named)
        self.assertIn("start REFUSED", self.logs[-1])

    def test_a_setting_the_process_inherited_does_not_count(self):
        os.environ[ctm.CRYPTO_KEY_VAR] = self.named
        self.assertEqual(self.build(None), "the old way")

    def test_every_crypto_bot_and_their_email_ask_for_it(self):
        here = os.path.dirname(os.path.abspath(ctm.__file__))
        for n in ("crypto_touch_mm.py", "crypto_annual_mm.py", "crypto_updown_mm.py",
                  "crypto_touch_mm_weekly.py", "send_daily_digest.py"):
            with open(os.path.join(here, n), encoding="utf-8") as f:
                src = f.read()
            self.assertIn("client = mm.build_bot_client()" if "import crypto_touch_mm as mm" in src
                          else "client = build_bot_client()", src, n)


if __name__ == "__main__":
    unittest.main()
