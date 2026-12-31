"""polymarket_review: why the day went as it did, and what to do about it (Jack 2026-12-31)."""
import imm_test_sandbox  # never the live run-logs
imm_test_sandbox.install()
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import pm_dashboard as pd
import polymarket_board as pb
import polymarket_fair as pf
import polymarket_review as R
from test_pm_dashboard import DEM, MIDNIGHT, NOW, SKI, board, iso, put, sample

DAY = "2099-01-01"
START = pd.day_start(DAY)
MIA, MIA2 = "tc-temp-miahigh-2099-01-01-gte72lt74f", "tc-temp-miahigh-2099-01-01-gte70lt72f"
SHIP = "stsc-suez-2099-02-01-ge10"


def hour(h, **kinds):
    return {k.replace("_", " "): v for k, v in kinds.items()}


class Folder(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(pf.use_pairs, {}, {})
        self.run_, self.mail = os.path.join(self.root, "live"), os.path.join(self.root, "email")
        os.makedirs(self.mail)

    def pnl(self, day, t, markets, of=None):
        os.makedirs(self.run_, exist_ok=True)
        put(self.run_, f"pnl_{day}.jsonl", {"ts": iso(t), "day": of or day, "rewards": 0, "pnl": 0, "markets": markets})


class Walk(Folder):
    def test_the_day_starts_from_yesterdays_close_and_ends_in_tomorrows_file(self):
        self.pnl("2098-12-31", START - 300, {SKI: [9.0, 4.0]})
        self.pnl(DAY, START + 5, {SKI: [9.5, 5.0]}, of="2098-12-31")
        self.pnl(DAY, START + 300, {SKI: [0.25, 5.0]})
        self.pnl(DAY, START + 3 * 3600, {SKI: [1.0, 3.5], DEM: [0.5, 0.0]})
        self.pnl("2099-01-02", MIDNIGHT + 5, {SKI: [2.0, 3.0], DEM: [0.5, 0.0]}, of=DAY)
        self.pnl("2099-01-02", MIDNIGHT + 300, {SKI: [0.5, -90.0]})
        moves, hours = R.walk(self.run_, DAY, {})
        self.assertEqual(moves, {SKI: [(START + 3 * 3600, -1.5), (MIDNIGHT + 5, -0.5)]})
        ski = R.group(SKI)
        self.assertTrue(ski.startswith("Ski snowfall, "), ski)
        self.assertEqual({h: x for h, x in enumerate(hours) if x}, {0: {ski: 0.25}, 2: {ski: 0.75, R.group(DEM): 0.5}, 23: {ski: 1.0}})

    def test_a_day_without_an_earlier_file(self):
        self.pnl(DAY, START + 600, {SKI: [0.0, -2.0]})
        self.assertEqual(R.walk(self.run_, DAY, {})[0], {SKI: [(START + 600, -2.0)]})
        self.assertEqual(R.walk(self.run_, "2098-01-01", {})[0], {})


class Split(unittest.TestCase):
    def test_every_move_has_one_cause_and_they_add_up(self):
        fill, own = START - 3600.0, pf.weather(MIA)[1].timestamp()
        moves = [(fill - 300, -1.0), (fill + 200, -2.0), (fill + 2000, -4.0), (fill + 2200, 0.5), (own + 60, -8.0)]
        got = R.split(MIA, moves, [fill])
        self.assertEqual(got, {"held": -0.5, "fill": -6.0, "own day": -8.0})
        self.assertEqual(sum(got.values()), sum(v for _, v in moves))
        self.assertEqual(R.split(SKI, moves, [])["own day"], 0.0)         # only weather has a day of its own

    def test_the_cause_in_words(self):
        for parts, want in (({"fill": -5.0, "own day": 0.0, "held": -1.0}, "lost within half an hour of the fills"),
                            ({"fill": 1.0, "own day": -5.0, "held": 0.0}, "held through its own day, when it pays nothing"),
                            ({"fill": 0.0, "own day": 0.0, "held": -5.0}, "the price drifted while we held it"),
                            ({"fill": -2.5, "own day": 0.0, "held": -2.5}, "-$2.50 near the fills, -$2.50 while held")):
            self.assertEqual(R.cause(parts), want)


class Hours(unittest.TestCase):
    def test_a_slow_stretch_its_groups_and_the_known_reason(self):
        thursday = "2098-01-02"
        self.assertEqual(R.datetime.strptime(thursday, "%Y-%m-%d").weekday(), 3)
        hours = [hour(h, Ski=3.0, **({} if 3 <= h < 5 else {"Awards": 2.0}), **({"Ships": 1.0} if h >= 8 else {})) for h in range(24)]
        usual, slow = R.slow_hours(hours, thursday)
        self.assertEqual(usual, 6.0)
        self.assertEqual([(s["from_hour_et"], s["to_hour_et"], s["usd_an_hour"], s["usd_less_than_usual"], s["known_reason"]) for s in slow],
                         [(3, 5, 3.0, 6.0, "Kalshi's Thursday closure")])
        self.assertEqual(slow[0]["most_in"], {"Awards": 4.0})             # ships had not begun: no loss of theirs
        self.assertEqual(R.slow_hours(hours, "2098-01-03")[1][0]["known_reason"], "")

    def test_the_hours_still_to_come_are_not_slow(self):
        hours = [hour(h, Ski=3.0) for h in range(10)] + [{} for _ in range(14)]
        self.assertEqual(R.slow_hours(hours, DAY, 10), (3.0, []))
        self.assertEqual(R.slow_hours([{} for _ in range(24)], DAY), (0.0, []))


class Look(Folder):
    def facts(self, **kw):
        base = {"day": DAY, "now": NOW, "st": {"markets": [{"slug": SKI, "est_day": 8.0, "usd": 31.0}]}, "cats": {}, "names": {MIA: "Miami high: 72 to 73", MIA2: "Miami high: 70 to 71"},
                "pnl": {DAY: []}, "skipped": [], "fills": [], "every": [], "markets": {}}
        return {**base, **kw}

    def fill(self, slug, t, side="bid", qty=10.0):
        return {"t": t, "slug": slug, "side": side, "qty": qty, "px": 0.3, "fair": 0.3, "m5": -0.01, "m30": None, "now": -0.2, "edge": 0.0}

    def test_markets_of_one_event_are_one_bet(self):
        fills = [self.fill(MIA, START - 7200), self.fill(MIA, START + 60, qty=5.0), self.fill(MIA2, START + 60, "ask", 4.0), self.fill(MIA, MIDNIGHT + 60)]
        f = self.facts(every=fills, fills=fills[1:3], markets={MIA: {"rew": 0.5, "pnl": -20.0, "fills": 1}, MIA2: {"rew": 0.0, "pnl": -3.0, "fills": 1},
                                                              SKI: {"rew": 8.0, "pnl": 2.0, "fills": 0}, DEM: {"rew": 1.0, "pnl": 0.0, "fills": 0}})
        self.pnl(DAY, START + 9 * 3600, {MIA: [0.5, -20.0], MIA2: [0.0, -3.0], SKI: [8.0, 2.0]})
        k = R.look(self.run_, self.mail, f)
        lost, made = k["lost"], k["made"]
        self.assertEqual([(b["name"], b["pnl"], b["rewards_that_day"], b["losing_markets"], b["cause"]) for b in lost],
                         [("Miami high: 72 to 73, 70 to 71", -23.0, 0.5, 2, "held through its own day, when it pays nothing")])
        self.assertEqual([(m["held_at_midnight"], m["held_at_the_end"]) for m in lost[0]["markets"]], [(10.0, 15.0), (0.0, -4.0)])
        self.assertEqual([(x["side"], x["contracts"], x["usd_after_5_min"], x["usd_after_30_min"], x["usd_now"]) for x in lost[0]["fills"]],
                         [("bought", 5.0, -0.05, None, -1.0), ("sold", 4.0, -0.04, None, -0.8)])
        self.assertEqual([b["pnl"] for b in made], [2.0])
        self.assertEqual(k["row"]["split"], {"fill": 0.0, "own day": -23.0, "held": 2.0})
        said = R.told(k)
        self.assertIn("Miami high: 72 to 73, 70 to 71 (-$23.00, held through its own day, when it pays nothing)", said[0])
        self.assertIn("-$23.00 on daily weather's own day", said[1])
        self.assertIn("Selling it down before the day begins", R.advice(k)[0])
        self.assertEqual(sum("too big for its pay" in x for x in R.advice(k)), 0)       # the same loss, said once

    def test_a_loss_far_past_its_pay_and_a_kind_that_is_down(self):
        self.pnl(DAY, START + 9 * 3600, {DEM: [0.4, -26.0]})
        put(self.mail, R.KEPT, {"day": "2098-12-31", "split": {"held": -1.0}, "kinds": {R.pb.kind(DEM): {"rewards": 1.0, "trading": -1.0, "fills": 3}}})
        k = R.look(self.run_, self.mail, self.facts(markets={DEM: {"rew": 0.4, "pnl": -26.0, "fills": 1}}))
        big, down = R.advice(k)
        self.assertIn("lost $26.00 and pays $0.40 a day: too big for its pay", big)
        self.assertIn("is down since the start: $1.40 of rewards, -$27.00 of trading on 4 fills", down)

    def test_days_without_a_row_are_filled_in_once(self):
        run = sample(self.root)
        pnl, every = pd.read_pnl(run), pd.read_fills(run, {}, NOW)
        day = "2099-01-02"
        f = self.facts(day=day, pnl=pnl, every=every, markets=pd.window_markets(pnl, [day], every, MIDNIGHT, MIDNIGHT + 86400))
        k = R.look(run, self.mail, f)
        self.assertEqual([r["day"] for r in k["days"]], [DAY, day])
        self.assertEqual(round(sum(sum(r["split"].values()) for r in k["days"]), 2), -1.0)        # the bot's own total
        self.assertEqual(k["since"]["Ski snowfall"]["rewards"], 12.5)
        for _ in range(2):
            R.remember(self.mail, k, {"do": [{"id": "PM-0102-1"}]})
        self.assertEqual([r["day"] for r in pd.rows_of(os.path.join(self.mail, R.KEPT))], [DAY, day])
        self.assertEqual(len(list(pd.rows_of(os.path.join(self.mail, R.ASKED)))), 2)

    def test_what_is_not_quoted_and_why(self):
        run = sample(self.root)
        board(run)
        k = R.look(run, self.mail, self.facts(skipped=[{"slug": "skistc-vail-2099-01-31-90in", "est_day": 1.2, "why": "region:colorado"}]))
        self.assertEqual({g["kind"]: g["est"] for g in k["unquoted"]}, {"Company numbers": 4.0, "Ski snowfall": 1.2})
        said = [x for x in R.advice(k) if "not quoted" in x]
        self.assertIn("Ski snowfall: 1 markets not quoted would model at $1.20 a day with 50 a side. Most because: the region limit (colorado) is full.", said)
        with mock.patch.dict(pb.OUT, {"kpic": "company numbers: not approved"}):
            self.assertFalse(any("Company" in x for x in R.advice(k)))       # a standing decision

    def test_a_limit_is_averaged_over_the_days_rankings(self):
        os.makedirs(self.run_)
        row = lambda *s: {"skipped": [{"slug": x, "why": w, "est_day": e} for x, w, e in s]}       # noqa: E731
        put(self.run_, f"selection_{DAY}.jsonl", row(("a", "budget", 1.0), ("b", "budget", 3.0)), row(("a", "region:east", 2.0)))
        self.assertEqual(R.kept_out(self.run_, DAY), [{"limit": "budget", "markets": 1.0, "usd_a_day_modeled": 2.0},
                                                      {"limit": "region:east", "markets": 0.5, "usd_a_day_modeled": 1.0}])
        self.assertEqual(R.kept_out(self.run_, "2098-01-01"), [])


class Words(unittest.TestCase):
    def test_an_exact_amount_that_is_no_fact_is_marked(self):
        known = R.numbers({"a": [1.5, None, True, {"b": -26.504}], "c": "lost $1,234.50 of $7"})
        self.assertEqual(sorted(known), [1.5, 7.0, 26.504, 1234.5])
        self.assertEqual(R.marked("lost $26.50 and $1,234.50, about $27", known), "lost $26.50 and $1,234.50, about $27")
        self.assertIn("(Its own arithmetic, not the bot's figure: $9.99.)", R.marked("saves $9.99, or $9.99", known))

    def test_the_answer_is_read_out_of_the_reply(self):
        body = {"happened": ["one  line", "", "b", "c", "d", "e"], "do": [{"what": "x", "why": None}, {"why": "no what"}, "odd"]}
        got = R.answer("Here it is:\n```json\n" + json.dumps(body) + "\n```")
        self.assertEqual(got, {"happened": ["one line", "b", "c", "d"], "do": [{"what": "x", "why": "", "worth": "", "check": ""}]})
        for bad in ("", "no json", "[1]", '{"do": []}', '{"happened": '):
            self.assertRaises(ValueError, R.answer, bad)

    def test_the_lines_of_the_email(self):
        self.assertEqual(R.lines({"do": [{"id": "PM-0101-1", "what": "Do x.", "why": "Because.", "worth": "$2 a day.", "check": ""}]}),
                         ["PM-0101-1: Do x. Because. Worth: $2 a day."])
        self.assertEqual(R.lines({}), [])


class Ask(Folder):
    def setUp(self):
        super().setUp()
        self.f = {"day": DAY, "fills": [], "names": {}, "st": {}, "row": {}, "goal": {}, "days": []}
        self.k = {"day": DAY, "row": {"split": {"fill": 0.0, "held": 0.0, "own day": 0.0}, "kinds": {}}, "days": [], "since": {}, "lost": [{"name": "Vail", "pnl": -4.56, "cause": "x", "rewards_that_day": 0.0, "markets": [{"slug": SKI}], "fills": []}], "made": [], "usual": 0.0,
                  "slow": [], "hours": [], "moves": {SKI: [(START, -4.56)]}, "kept_out": [], "quoted": {}, "unquoted": [], "unquoted_events": []}
        self.reply = {"result": json.dumps({"happened": ["It rained."], "do": [{"what": "Quote less.", "why": "It lost $3.33."}, {"what": "Quote more.", "why": "It moved $4.56 at once."}]}), "total_cost_usd": 0.5}
        self.calls, self.code = [], 0
        for where, name, new in ((R.claude_login, "run", self.fake), (R, "shipped", lambda day: ["a change"])):
            p = mock.patch.object(where, name, new)
            p.start()
            self.addCleanup(p.stop)

    def fake(self, cmd, env, **kw):
        files = {}
        for name in os.listdir(kw["cwd"]):
            with open(os.path.join(kw["cwd"], name), encoding="utf-8") as f:
                files[name] = f.read()
        self.calls.append({"cmd": cmd, "env": env, "files": files, **kw})
        if isinstance(self.reply, Exception):
            raise self.reply
        return subprocess.CompletedProcess(cmd, self.code, json.dumps(self.reply) if isinstance(self.reply, dict) else self.reply, "broke"), ""

    def test_the_run_can_only_read_and_only_its_own_folder(self):
        with open(os.path.join(self.root, R.RULINGS), "w", encoding="utf-8") as f:
            f.write("no gas")
        put(self.mail, R.ASKED, {"day": "2098-12-01", "do": ["old"]}, {"day": "2098-12-30", "do": ["recent"]})
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_ENTRYPOINT": "x"}):
            wrote, why = R.ask(self.root, self.f, self.k)
        self.assertEqual((why, wrote["happened"], [d["id"] for d in wrote["do"]]), ("", ["It rained."], ["PM-0101-1", "PM-0101-2"]))
        self.assertIn("not the bot's figure: $3.33", wrote["do"][0]["why"])
        self.assertEqual(wrote["do"][1]["why"], "It moved $4.56 at once.")         # moves.json has it
        c, = self.calls
        self.assertEqual(c["cmd"][c["cmd"].index("--tools") + 1], "Read,Grep,Glob")
        for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence", "--max-budget-usd"):
            self.assertIn(flag, c["cmd"])
        self.assertFalse([n for n in c["env"] if n.startswith("ANTHROPIC") or n == "CLAUDE_CODE_ENTRYPOINT"])
        self.assertEqual(sorted(c["files"]), ["asked.json", "bot.md", "fills.json", "moves.json", "rulings.txt"])
        self.assertEqual((c["files"]["rulings.txt"], json.loads(c["files"]["asked.json"])), ("no gas", [{"day": "2098-12-30", "do": ["recent"]}]))
        self.assertTrue(c["input"].startswith(R.PROMPT))
        self.assertEqual(json.loads(c["input"][len(R.PROMPT):])["changes_shipped"], ["a change"])
        self.assertFalse(os.path.exists(c["cwd"]))
        self.assertLessEqual(c["timeout"], 600)                           # the task is stopped at 14 minutes

    def test_no_answer_is_said_and_never_raises(self):
        for reply, code, want in (({"result": "I could not"}, 0, "ValueError"), ({"is_error": True, "result": "limit reached"}, 0, "limit reached"),
                                  ({}, 1, "exit 1"), ("not json", 0, "JSONDecodeError"), (subprocess.TimeoutExpired("claude", 1), 0, "TimeoutExpired"),
                                  (FileNotFoundError("claude"), 0, "FileNotFoundError")):
            self.reply, self.code = reply, code
            wrote, why = R.ask(self.root, self.f, self.k)
            self.assertEqual(wrote, {})
            self.assertIn(want, why)
            self.assertFalse(os.path.exists(self.calls[-1]["cwd"]))

    def test_the_off_file(self):
        open(os.path.join(self.mail, R.OFF_FILE), "w").close()
        self.assertEqual(R.ask(self.root, self.f, self.k), ({}, "switched off (claude_off.txt)"))
        self.assertEqual(self.calls, [])

    def test_the_token_reaches_the_child_alone(self):
        path = os.path.join(self.root, "t.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("sk-ant-test-1\n")
        with mock.patch.object(R, "TOKEN_FILE", path):
            self.assertEqual(R.child_env()[R.claude_login.TOKEN_VAR], "sk-ant-test-1")
        with mock.patch.object(R, "TOKEN_FILE", path + "x"):
            self.assertNotIn(R.claude_login.TOKEN_VAR, R.child_env())


class Shipped(unittest.TestCase):
    def test_the_repos_log_or_nothing(self):
        with mock.patch.object(R.subprocess, "run") as run:
            run.return_value = mock.Mock(stdout="Thu 01-01 07:00 ET: a\nThu 01-01 08:00 ET: b\n")
            self.assertEqual(R.shipped(DAY), ["Thu 01-01 07:00 ET: a", "Thu 01-01 08:00 ET: b"])
            self.assertIn("--since=2098-12-29T00:00", run.call_args[0][0])
            run.side_effect = OSError("no git")
            self.assertEqual(R.shipped(DAY), [])


if __name__ == "__main__":
    unittest.main()
