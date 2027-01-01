"""ACCOUNT B IN THE PORTFOLIO DIGEST (Jack 2027-01-01: "Build both": "Two-account
reporting"). Account A's figures stay exactly what they were; B is read by the same
code with its own key and its own files; money moved between them is no profit; and
whatever goes wrong with B, A's email goes out and says so. Two fake Kalshi accounts,
no network, every file in a temp folder."""
import contextlib
import csv
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()  # before any KL import
import imm_two_accounts as two
import send_portfolio_digest as pf

pf._SERIES_CATS = {}
REAL_BUILD_CLIENT = pf.build_client
D1 = datetime(2027, 1, 2, 12, 0, 3, tzinfo=timezone.utc)      # 7am ET
D2, D3 = D1 + timedelta(days=1), D1 + timedelta(days=2)
DAY1, DAY2, DAY3 = "2027-01-02", "2027-01-03", "2027-01-04"
HAND, BOT = "KXNBAWINS-27PHI-65", "KXDPRESPRIMARY-28NV-JOSS"


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Account:
    """One Kalshi account, as the digest reads it: GETs only."""

    def __init__(self, cash, positions=(), px=None):
        self.cash, self.px = cash, dict(px or {})
        self.positions = {t: list(v) for t, v in dict(positions).items()}   # ticker: [contracts, cost]
        self.fills, self.settlements, self.deposits, self.withdrawals = [], [], [], []
        self.paths, self.fail, self.keys = [], (), []

    def _value(self, t, q):
        return q * self.px[t] if q > 0 else -q * (1 - self.px[t])

    def get_balance(self):
        if "balance" in self.fail:
            raise RuntimeError("HTTP 503")
        return {"balance_dollars": str(self.cash), "portfolio_value":
                round(100 * sum(self._value(t, q) for t, (q, _c) in self.positions.items()))}

    def get_positions(self, **kw):
        ev = {}
        for t, (_q, c) in self.positions.items():
            e = ev.setdefault(pf.event_from_ticker(t), {"event_ticker": pf.event_from_ticker(t),
                                                        "event_exposure_dollars": 0.0})
            e["event_exposure_dollars"] += c
        return {"event_positions": list(ev.values()), "market_positions": [
            {"ticker": t, "position": q, "market_exposure_dollars": c}
            for t, (q, c) in self.positions.items()]}

    def get_portfolio_settlements(self, **kw):
        return {"settlements": self.settlements}

    def get_markets(self, tickers="", **kw):
        return {"markets": [{"ticker": t, "event_ticker": pf.event_from_ticker(t),
                             "last_price_dollars": self.px[t], "yes_bid_dollars": self.px[t] - 0.01,
                             "yes_ask_dollars": self.px[t] + 0.01, "exchange_index": 0}
                            for t in tickers.split(",") if t in self.px]}

    def get(self, path, params=None):
        self.paths.append(path)
        if path in self.fail:
            raise RuntimeError("HTTP 503")
        return {"/api_keys": {"api_keys": [{"api_key_id": k} for k in self.keys]},
                "/portfolio/fills": {"fills": self.fills},
                "/portfolio/deposits": {"deposits": self.deposits},
                "/portfolio/withdrawals": {"withdrawals": self.withdrawals},
                "/margin/balance": {}, "/margin/positions": {},
                "/portfolio/subaccounts/balances": {},
                "/portfolio/subaccounts/transfers": {}}[path]

    def buy(self, at, t, n, px):
        """The account buys n YES of t at px dollars."""
        self.fills.append({"ts": int(at.timestamp()), "created_time": _iso(at), "ticker": t,
                           "market_ticker": t, "trade_id": f"{t}{at}", "side": "yes",
                           "action": "buy", "book_side": "bid", "count_fp": str(n), "count": n,
                           "yes_price_dollars": str(px), "no_price_dollars": str(round(1 - px, 4)),
                           "fee_cost": "0"})
        q, c = self.positions.get(t, [0, 0.0])
        self.positions[t] = [q + n, c + n * px]
        self.cash = round(self.cash - n * px, 2)


def _move(dollars, at, status="applied"):
    return {"amount_cents": round(dollars * 100), "status": status, "type": "ach",
            "created_ts": int(at.timestamp()),
            "finalized_ts": int(at.timestamp()) if status == "applied" else None}


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="imm_bdig_")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.a_dir = os.path.join(self.root, "run-logs", "incentive-mm")
        self.b_dir = self.a_dir + "-b"
        self.data = os.path.join(self.root, "portfolio_daily")
        os.makedirs(self.a_dir)
        self.a = Account(1000.0, {"KXA-27-X": [100, 40.0]}, {"KXA-27-X": 0.5})
        self.a.deposits = [_move(900.0, D1 - timedelta(days=40))]
        self.b = Account(5000.0, {HAND: [-600, 549.0]}, {HAND: 0.1, BOT: 0.35})
        self.b.deposits = [_move(5500.0, D1 - timedelta(days=40))]
        self.letters = ("A", "B")
        self.a.keys, self.b.keys = ["aaaaaaaa-1", "a2a2a2a2-1"], ["bbbbbbbb-1"]
        reader = mock.Mock()
        reader.signed_client.side_effect = lambda: self.b
        self.reads_as = mock.Mock(return_value=reader)
        for p in (mock.patch.object(pf, "IMM_STATUS_DIR", self.a_dir),
                  mock.patch.object(pf, "DATA_DIR", self.data),
                  mock.patch.object(pf, "LOG_DIR", os.path.join(self.root, "log")),
                  mock.patch.object(pf, "HISTORY_CSV", os.path.join(self.data, "balance_history.csv")),
                  mock.patch.object(pf, "build_client", lambda: self.a),
                  mock.patch.object(two, "reads_as", self.reads_as),
                  mock.patch.object(two, "letters", lambda: self.letters),
                  mock.patch.object(pf, "log", lambda *a: None),
                  mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("IMM_REPORT_B", None)

    def state(self, own=None, fills=()):
        """B's bot has saved a state (and, maybe, fills: [(when, ticker)])."""
        os.makedirs(self.b_dir, exist_ok=True)
        with open(os.path.join(self.b_dir, "imm_state.json"), "w") as f:
            json.dump({"own_pos": own or {}}, f)
        with open(os.path.join(self.b_dir, "status_incentive_mm.json"), "w") as f:
            json.dump({"mode": "LIVE", "updated_at": "2027-01-02T11:59:30Z",
                       "markets_line": "38/38 mkts quoted (54 quotes), est $0.15/day"}, f)
        for at, t in fills:
            with open(os.path.join(self.b_dir, f"fills_{at.date()}.jsonl"), "a") as f:
                f.write(json.dumps({"ts": int(at.timestamp()), "ticker": t}) + "\n")

    def morning(self, now, keep=True):
        """(A's pf, B's, text, html) of one real morning run."""
        day = now.strftime("%Y-%m-%d")
        p = pf.build_portfolio(now, with_unpaid=False)
        os.makedirs(self.data, exist_ok=True)
        b = pf.account_b(now, day)
        if keep:
            with open(pf.snapshot_path(day), "w") as f:
                json.dump(p["snapshot"], f)
            if b and not b.get("error"):
                pf.save_b(b, day)
        _s, text, html = pf.build_email(p, [], chart_ok=False, imm_events=set(), acct_b=b)
        return p, b, text, html


class TestOneAccount(Base):
    """No state from B's bot, or IMM_REPORT_B=0: the email as it was."""

    def _run(self, argv, env=None):
        os.environ.update(env or {})
        out = io.StringIO()
        sent = []
        with mock.patch.object(pf, "IMM_SECTION_ENABLED", False), \
                mock.patch.object(pf, "estimate_unpaid_rewards", lambda c, n: None), \
                mock.patch.object(pf, "load_imm_dashboard", side_effect=OSError("none")), \
                mock.patch.object(pf, "render_chart", lambda *a: False), \
                mock.patch.object(pf, "rewards_paid", lambda: None), \
                mock.patch.object(pf, "next7_block", lambda p, d: None), \
                mock.patch.object(pf, "send_email", lambda *a: sent.append(a) or True), \
                mock.patch.object(pf.time, "sleep", lambda s: None), \
                contextlib.redirect_stdout(out):
            self.assertEqual(pf.main(argv), 0)
        for env_key in env or {}:
            os.environ.pop(env_key)
        return sent, out.getvalue()

    def test_off_or_never_run_is_the_same_email_and_reads_no_b(self):
        _, never = self._run(["--dry-run"])
        self.state()
        _, off = self._run(["--dry-run"], {"IMM_REPORT_B": "0"})
        self.assertEqual(never, off)
        self.assertNotIn("Account B", never)
        self.assertNotIn("Account A", never)
        self.assertIn("Account value $1,050.00", never)
        self.reads_as.assert_not_called()
        _, on = self._run(["--dry-run"])
        self.assertIn("Account B", on)
        # below B's block, A's part differs only by whose figures they are
        tail = on.split("Account A: value", 1)[1].replace("Account A: Total", "Total")
        self.assertEqual(tail, never.split("Account value", 1)[1])

    def test_a_real_run_keeps_both_and_a_trial_keeps_neither(self):
        self.state()
        self._run(["--dry-run"])
        self._run(["--test"])
        self.assertFalse(os.path.exists(self.data) and os.listdir(self.data))
        sent, _ = self._run([])
        self.assertEqual(len(sent), 1)
        today = pf.datetime.now(timezone.utc).astimezone(pf.ET).date()
        self.assertEqual(sorted(os.listdir(self.data)), sorted([
            "account_b_history.csv", f"account_b_snapshot_{today}.json",
            "balance_history.csv", f"pf_snapshot_{today}.json"]))
        with open(os.path.join(self.data, "balance_history.csv"), newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([(r["cash"], r["account_value"]) for r in rows], [("1000.0", "1050.0")])

    def test_a_b_that_cannot_be_kept_does_not_hold_the_email(self):
        self.state()
        with mock.patch.object(pf, "save_b", side_effect=OSError("disk full")):
            sent, _ = self._run([])
        self.assertEqual(len(sent), 1)

    def test_as_files_never_match_a_reader_of_bs(self):
        self.state()
        self.morning(D1)
        os.remove(pf.snapshot_path(DAY1))
        self.assertIsNone(pf.load_prior_snapshot(DAY2))
        self.assertEqual(pf.load_history(), [])


class TestFirstMorning(Base):
    def test_the_day_starts_tomorrow(self):
        self.state()
        _p, b, text, html = self.morning(D1)
        self.assertIsNone(b["day"])
        self.assertEqual(b["pos"], {"bot": [0, 0.0], "hand": [1, 540.0]})
        # value = cash 5,000 + 600 NO at 90c; profit = that less 5,500 deposited
        self.assertRegex(text, r"Account B +\$5,540\.00 +\$5,000\.00 +\$540\.00 +from tomorrow +\+40\.00")
        self.assertRegex(text, r"Both +\$6,590\.00 +\$6,000\.00 +\$590\.00 +from tomorrow +\+190\.00")
        self.assertIn("Account B, Hand positions: $540.00 in 1 market at last trade; "
                      "day from tomorrow", text)
        self.assertIn("Account B, Bot now: LIVE, last cycle 01/02 06:59 ET: 38/38 mkts quoted", text)
        self.assertIn("from tomorrow", html)
        self.assertLess(html.index("Account B"), html.index("Account A: value"))

    def test_a_snapshot_past_the_settlement_read_is_no_start(self):
        self.state()
        self.morning(D1)
        late = D1 + timedelta(hours=pf.LOOKBACK_H + 1)
        self.assertIsNotNone(pf.load_prior_b("2027-01-04", D2))
        self.assertIsNone(pf.load_prior_b("2027-01-09", late))


class TestTheDay(Base):
    def setUp(self):
        super().setUp()
        self.state()
        self.morning(D1)

    def test_the_bots_day_apart_from_the_hand_positions(self):
        """The bot buys 5 at 30c, last trade 35c: +$0.25; $2 of rewards; the hand
        position's price moves a cent its way: +$6."""
        at = D1 + timedelta(hours=3)
        self.b.buy(at, BOT, 5, 0.30)
        self.b.cash += 2.0
        self.b.px[HAND] = 0.09
        self.state({BOT: 5}, [(at, BOT)])
        _p, b, text, html = self.morning(D2)
        self.assertEqual({k: b["day"][k] for k in ("total", "bot", "rewards", "hand")},
                         {"total": 8.25, "bot": 2.25, "rewards": 2.0, "hand": 6.0})
        self.assertEqual(b["pos"], {"bot": [1, 1.75], "hand": [1, 546.0]})
        self.assertIn("Account B, IMM bot: $1.75 in 1 market at last trade; day +2.25 = "
                      "trading +0.25, reward credits +2.00", text)
        self.assertRegex(text, r"Both .* \+8\.25 +\+198\.25")
        self.assertIn("+2.25", html)
        with open(pf.b_history_path(), newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["date"] for r in rows], [DAY1, DAY2])
        self.assertEqual((rows[0]["day"], rows[1]["day"], rows[1]["day_bot"], rows[1]["day_hand"]),
                         ("", "8.25", "2.25", "6.0"))

    def test_a_market_settled_since_stays_the_bots(self):
        """Held yesterday, settled overnight: in neither the book nor today's fills."""
        at = D1 + timedelta(hours=3)
        self.b.buy(at, BOT, 5, 0.30)
        self.state({BOT: 5}, [(at, BOT)])
        self.morning(D2)
        os.remove(os.path.join(self.b_dir, f"fills_{at.date()}.jsonl"))
        self.b.fills = []
        del self.b.positions[BOT]
        self.b.cash += 5.0
        self.b.settlements = [{"ticker": BOT, "event_ticker": pf.event_from_ticker(BOT),
                               "settled_time": _iso(D2 + timedelta(hours=5)), "market_result": "yes",
                               "revenue": 500, "yes_count_fp": "5", "no_count_fp": "0",
                               "yes_total_cost_dollars": "1.5", "no_total_cost_dollars": "0",
                               "value": 100, "fee_cost": "0"}]
        self.state()
        _p, b, _t, _h = self.morning(D3)
        self.assertEqual((b["day"]["bot"], b["day"]["hand"]), (3.25, 0.0))    # $5.00 - 5 x 35c

    def test_a_market_both_hold_is_split_by_contracts(self):
        self.b.px[BOT] = 0.5
        self.b.positions[BOT] = [15, 6.0]
        p = pf.build_portfolio(D2, with_unpaid=False, client=self.b, load_prior=lambda d: None)
        self.assertEqual(pf.b_positions(p, {BOT: 5.0}), {"bot": [1, 2.5], "hand": [2, 545.0]})

    def test_an_unreadable_book_still_gives_the_day(self):
        self.b.px[HAND] = 0.09
        with open(os.path.join(self.b_dir, "imm_state.json"), "w") as f:
            f.write("{")
        _p, b, text, _h = self.morning(D2)
        self.assertEqual((b["day"]["total"], b["day"]["bot"], b["day"]["hand"]), (6.0, None, None))
        self.assertIn("not split today", text)


class TestTransfers(Base):
    """A transfer between the two accounts is no profit and no loss."""

    def setUp(self):
        super().setUp()
        self.state()
        self.morning(D1)
        self.at = D1 + timedelta(hours=4)

    def _profit(self, p, b):
        return pf.both_accounts(p, pf.day_split(p, set()), b)

    def test_a_to_b(self):
        self.a.cash -= 300.0
        self.a.withdrawals = [_move(300.0, self.at)]
        self.b.cash += 300.0
        self.b.deposits.append(_move(300.0, self.at))
        p, b, text, _h = self.morning(D2)
        both = self._profit(p, b)
        self.assertEqual((pf.day_split(p, set())["d_day"], b["day"]["total"], both["day"]), (0.0, 0.0, 0.0))
        self.assertEqual((both["value"], both["profit"]), (6590.0, 190.0))
        self.assertEqual(b["day"]["rewards"], 0.0)       # nor is it a reward
        self.assertRegex(text, r"Both .* \+0\.00 +\+190\.00")

    def test_on_its_way_then_arrived(self):
        """The cash leaves A at the request and the record reads pending until the
        bank has it: A's own day shows it gone, both together do not."""
        self.a.cash -= 300.0
        self.a.withdrawals = [_move(300.0, self.at, "pending")]
        p, b, text, _h = self.morning(D2)
        both = self._profit(p, b)
        self.assertEqual((pf.day_split(p, set())["d_day"], both["day"], both["profit"]),
                         (-300.0, 0.0, 190.0))
        self.assertEqual(both["value"], 6290.0)
        self.assertIn("withdrawn and still pending, in neither account's value: A $300.00", text)
        self.a.withdrawals = [_move(300.0, self.at)]
        self.b.cash += 300.0
        self.b.deposits.append(_move(300.0, D2 + timedelta(hours=2)))
        p, b, text, _h = self.morning(D3)
        both = self._profit(p, b)
        self.assertEqual((both["day"], both["profit"], both["value"]), (0.0, 190.0, 6590.0))
        self.assertNotIn("still pending", text)

    def test_unread_transfers_are_said(self):
        self.a.fail = ("/portfolio/withdrawals",)
        p, b, text, _h = self.morning(D2)
        self.assertIsNone(b["in_transit"])
        self.assertIsNone(self._profit(p, b)["profit"])
        self.assertIn("A's deposits and withdrawals did not load", text)

    def test_days_of_different_lengths_are_not_added(self):
        os.remove(pf.b_snapshot_path(DAY1))
        self.morning(D2)
        os.remove(pf.snapshot_path(DAY2))
        p, b, text, _h = self.morning(D3)
        self.assertIsNone(self._profit(p, b)["day"])
        self.assertIn(f"no day for both: account A's runs from {DAY1}, account B's from {DAY2}", text)


class TestBCannotBeRead(Base):
    def _check(self, why):
        p, b, text, html = self.morning(D1, keep=False)
        self.assertIn(why, b["error"])
        for page in (text, html):
            self.assertIn("Account B could not be read this morning", page)
            self.assertIn("account A alone", page)
            self.assertNotIn("from tomorrow", page)
        self.assertIn("Account A: value $1,050.00", text)
        self.assertNotRegex(text, r"(?m)^Both ")

    def test_kalshi_is_down(self):
        self.state()
        self.b.fail = ("balance",)
        self._check("503")

    def test_no_key(self):
        self.state()
        self.reads_as.side_effect = RuntimeError("instance b has no key of its own")
        self._check("no key of its own")

    def test_a_part_that_cannot_be_written(self):
        """Something in B's figures the email cannot print: A's email still goes."""
        self.state()
        with mock.patch.object(pf, "b_rows", side_effect=KeyError("value")):
            _p, _b, text, html = self.morning(D1)
        for page in (text, html):
            self.assertIn("Account B could not be read this morning (KeyError", page)
        self.assertIn("Account A: value $1,050.00", text)

    def test_bs_reads_are_bs_and_gets_only(self):
        self.state()
        self.morning(D1)
        self.reads_as.assert_called_with("b")
        self.assertIn("/portfolio/withdrawals", self.b.paths)
        self.assertFalse([n for n in dir(self.b) if re.search("post|delete|create|order", n)])


class TestWhoseMornings(TestOneAccount):
    """The accounts change places (MIRROR_RUNBOOK, Phase 3): the day never runs from the
    other account's morning, and nothing is written over it."""
    test_off_or_never_run_is_the_same_email_and_reads_no_b = None

    def run_day(self, now, argv=()):
        real = datetime

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now if tz else real.now()
        with mock.patch.object(pf, "datetime", Clock), \
                mock.patch.object(pf, "DAY_BY_BOT_PATH", os.path.join(self.root, "day_by_bot.json")):
            sent, _ = self._run(list(argv))
        return sent[0][0], sent[0][1]                       # subject, text

    def files(self):
        out = {}
        for n in sorted(x for x in os.listdir(self.data) if "switch" not in x):
            with open(os.path.join(self.data, n), encoding="utf-8") as f:
                out[n] = f.read()
        return out

    def swap(self):
        """The two key pairs change places: each slot reads the other account now."""
        self.a, self.b, self.letters = self.b, self.a, ("B", "A")

    def row(self, text, letter):
        return re.search(rf"(?m)^Account {letter} +(\S.*)$", text).group(1).split()

    def test_each_morning_names_its_account(self):
        self.state()
        self.run_day(D1)
        f = self.files()
        self.assertEqual(json.loads(f[f"pf_snapshot_{DAY1}.json"])["account"], ["a2a2a2a2", "aaaaaaaa"])
        self.assertEqual(json.loads(f[f"account_b_snapshot_{DAY1}.json"])["account"], ["bbbbbbbb"])

    def test_keys_swapped_but_not_the_files_says_so_and_writes_nothing(self):
        self.state()
        self.run_day(D1)
        was = self.files()
        self.swap()
        _subject, text = self.run_day(D2)
        self.assertEqual(self.files(), was)
        self.assertIn("run switch_accounts.py email --do", text)
        for letter in "AB":
            self.assertIn("tomorrow", " ".join(self.row(text, letter)))             # no day, never the gap

    def test_keys_and_files_swapped_is_an_ordinary_day_for_both(self):
        import switch_accounts as sw
        self.state()
        self.run_day(D1)
        self.swap()
        with mock.patch.object(two, "OLD_ACCOUNT_KEYS", ("aaaaaaaa", "a2a2a2a2")):
            self.assertEqual(sw.step_email(True, self.data, os.path.join(self.root, "cache"), "B", D1 + timedelta(hours=3),
                                           lambda _t: None), 0)
        self.a.px[HAND] = 0.09                                                       # the new account: +$6
        self.b.px["KXA-27-X"] = 0.6                                                  # the old one: +$10
        _subject, text = self.run_day(D2)
        self.assertNotIn("switch_accounts", text)
        self.assertEqual((self.row(text, "B")[3], self.row(text, "A")[3]), ("+6.00", "+10.00"))
        self.assertLess(text.index("Account B "), text.index("Account A "))          # the main one first
        f = self.files()
        self.assertEqual(json.loads(f[f"pf_snapshot_{DAY2}.json"])["account"], ["bbbbbbbb"])
        self.assertIn(DAY1, f["balance_history.csv"])

    def test_a_rotated_key_or_an_unread_list_is_no_reason_to_drop_a_day(self):
        self.state()
        self.run_day(D1)
        self.a.keys = ["cccccccc-1"]
        self.b.fail = ("/api_keys",)
        self.a.px["KXA-27-X"] = 0.6
        _subject, text = self.run_day(D2)
        self.assertEqual(self.row(text, "A")[3], "+10.00")
        self.assertNotIn("switch_accounts", text)

    def test_the_main_half_signs_as_the_main_bots_account(self):
        reader = mock.Mock()
        with mock.patch.object(two, "reads_as", return_value=reader) as r:
            self.assertIs(REAL_BUILD_CLIENT(), reader.signed_client.return_value)
        r.assert_called_once_with("a")


if __name__ == "__main__":
    unittest.main()
