"""THE DASHBOARD'S ACCOUNT B SECTION (Jack 2027-01-01: "Build both": "Two-account
reporting"). One compact section in account A's page, from B's own files and three
GETs with B's key; no B, or IMM_REPORT_B=0, is the page as it was, byte for byte; and
nothing that goes wrong with B costs A's page. No network, no live folder."""
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()  # before any KL import
import imm_dashboard as dash
import imm_dashboard_light as light
import imm_two_accounts as two

NOW = datetime(2027, 1, 2, 17, 0, tzinfo=timezone.utc).timestamp()      # noon ET
ROLL = datetime(2027, 1, 2, 11, 0, tzinfo=timezone.utc).timestamp()     # 5am CT
CAPS = ("caps over both accounts: instance a holds 412 market(s), published 9s ago; since the "
        "last line it cut the room of 3 market(s) and 1 event(s), and 0 group side(s) are at "
        "their cap only with both")


class Client:
    def __init__(self, fail=None, wait=None):
        self.fail, self.wait, self.calls = fail, wait, []

    def get(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        if self.wait is not None:
            self.wait.wait(5)
        if self.fail:
            raise RuntimeError(self.fail)
        if path == "/portfolio/balance":
            return {"balance_dollars": "152714.57", "portfolio_value": 341393}
        if path == "/portfolio/positions":
            return {"market_positions": [{"ticker": "KXHAND-27-X", "position_fp": "-600.00"},
                                         {"ticker": "KXBOT-27-Y", "position_fp": "5.00"},
                                         {"ticker": "KXFLAT-27-Z", "position_fp": "0.00"}]}
        if path == "/portfolio/orders":
            if not params.get("cursor"):
                return {"orders": [{"book_side": "bid", "yes_price_dollars": "0.30",
                                    "remaining_count_fp": "5.00", "client_order_id": "imm-1-2"}],
                        "cursor": "p2"}
            return {"orders": [{"book_side": "ask", "yes_price_dollars": "0.90",
                                "remaining_count_fp": "10.00", "client_order_id": "x"}]}
        raise AssertionError(path)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="imm_bdash_")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.a = os.path.join(self.root, "incentive-mm")
        self.b = self.a + "-b"
        cache = os.path.join(self.a, "dashboard", "cache")
        os.makedirs(cache)
        self.client = Client()
        reader = mock.Mock()
        reader.signed_client.side_effect = lambda: self.client
        self.reads_as = mock.Mock(return_value=reader)
        self.log = []
        for p in (mock.patch.object(dash, "STATUS_DIR", self.a),
                  mock.patch.object(dash, "DASH_DIR", os.path.dirname(cache)),
                  mock.patch.object(dash, "CACHE_DIR", cache),
                  mock.patch.object(dash, "B_WAIT_SECS", 0.2),
                  mock.patch.object(dash, "log", lambda m, *a, **k: self.log.append(str(m))),
                  mock.patch.object(two, "reads_as", self.reads_as), mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("IMM_REPORT_B", None)

    def put(self, name, text):
        os.makedirs(self.b, exist_ok=True)
        with open(os.path.join(self.b, name), "w", encoding="utf-8") as f:
            f.write(text)

    def bot(self, updated="2027-01-02T16:59:40Z", **over):
        self.put("imm_state.json", json.dumps({"own_pos": {"KXBOT-27-Y": 5.0}}))
        self.put("status_incentive_mm.json", json.dumps(dict({
            "mode": "LIVE", "updated_at": updated, "markets_line": "38/38 mkts quoted (54 quotes)",
            "pnl_today": -1.25, "realized_today": 0.5, "unrealized_mtm": -1.75,
            "reward_est_today": 0.12, "halted_until": 0.0}, **over)))

    def section(self, api=True):
        """acct_b of one build, as build() and _build() make it."""
        b = dash.Builder(NOW, api=api, api_force=False)
        b.b_dir = dash.b_dir()
        b.b_read = b._start_b_read()
        return b._account_b()


class TestThePage(Base):
    MODEL = {"generated": NOW, "markets": {}, "timing": {}, "x": "</script>"}

    def _before(self):
        """render() as it was: the template without the mark, and the data."""
        with open(dash.TEMPLATE_PATH, encoding="utf-8") as f:
            tpl = f.read()
        self.assertEqual(tpl.count(dash.B_MARK), 1)
        blob = json.dumps(self.MODEL, separators=(",", ":")).replace("</", "<\\/")
        return tpl.replace(dash.B_MARK, "").replace("/*__IMM_DATA__*/null", blob)

    def _model(self):
        """What a whole build adds to the page's data, with everything else stubbed."""
        b = dash.Builder(NOW, api=True, api_force=False)
        with mock.patch.object(b, "_start_account_read", lambda: None), \
                mock.patch.object(b, "_build", lambda: b.b_dir):
            return b.build(), b

    def test_no_b_is_the_page_as_it_was(self):
        self.assertEqual(self._model()[0], None)
        self.assertEqual(dash.render(self.MODEL), self._before())
        self.bot()
        with mock.patch.dict(os.environ, {"IMM_REPORT_B": "0"}):
            d, b = self._model()
        self.assertEqual((d, b.b_read, b.timing), (None, None, {}))
        self.reads_as.assert_not_called()
        self.assertEqual(self._model()[0], self.b)
        self.reads_as.assert_called_once_with("b")

    def test_b_adds_one_section_and_its_data(self):
        self.bot()
        page = dash.render(dict(self.MODEL, acct_b=self.section()))
        self.assertEqual(page.count('id="acctB"'), 1)
        health = page.index('<section id="health">')
        self.assertLess(health, page.index('id="acctB"'))
        self.assertLess(page.index('id="acctB"'), page.index("</section>", health))
        self.assertLess(len(page) - len(self._before()), 5000)
        # the light copy, from the page itself: section and data on its first screen
        model, shell = light.open_page(page)
        self.assertEqual(model["acct_b"]["kalshi"]["cash"], 152714.57)
        self.assertIn('id="acctB"', shell.head + shell.after)

    def test_words_from_a_file_cannot_break_the_page(self):
        self.bot(markets_line="<b>&</b><script>")
        html = dash.account_b_html(self.section())
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_a_section_that_cannot_be_drawn_says_so(self):
        page = dash.render(dict(self.MODEL, acct_b={"kalshi": {"cash": 1}}))
        self.assertIn("this section could not be drawn", page)
        self.assertIn("/section", page)


class TestTheFigures(Base):
    def test_the_account_and_the_bots_part(self):
        self.bot()
        s = self.section()
        self.assertEqual(s["kalshi"]["orders"], [2, 15.0, 2.5, 10.0, 1])     # 5 x 30c + 10 x 10c
        self.assertEqual((len(s["kalshi"]["held"]), s["kalshi"]["bot_held"]), (2, 1))
        html = re.sub(r"<[^>]+>", "|", dash.account_b_html(s))
        for words in ("running", "LIVE, last cycle Jan 02 11:59 ET", "$156,128", "$152,715",
                      "open positions $3,413.93", "1 the bot&#x27;s, 1 by hand",
                      "$2.50, 15 contracts, largest 10; 1 not the bot&#x27;s", "-$1.25",
                      "realized +$0.50; open positions -$1.75", "$0.12", "38/38 mkts quoted"):
            self.assertIn(words, html)
        self.assertEqual([c[0] for c in self.client.calls],
                         ["/portfolio/balance", "/portfolio/positions", "/portfolio/orders", "/portfolio/orders"])

    def test_fills_since_the_bots_day_began_each_once(self):
        self.bot()
        rows = [(ROLL - 5, "old"), (ROLL + 5, "f1"), (ROLL + 5, "f1"), (NOW - 60, "f2")]
        self.put("fills_2027-01-02.jsonl", "".join(
            json.dumps({"ts": t, "fill_id": i, "count": 5.0}) + "\n" for t, i in rows) + '{"ts": 17')
        self.assertEqual(self.section()["bot"]["fills"], [2, 10.0])

    def test_running_halted_and_not_running(self):
        self.bot()
        self.assertEqual(self.section()["bot"]["state"], "running")
        self.put("HALT", "")
        self.assertEqual(self.section()["bot"]["state"], "halted")
        self.bot(updated="2027-01-02T16:40:00Z")
        self.assertEqual(self.section()["bot"]["state"], "not running")

    def test_yesterdays_figures_are_not_todays(self):
        self.bot(updated="2027-01-02T09:00:00Z")          # before the 5am CT roll
        b = self.section()["bot"]
        self.assertEqual((b["pnl"], b["rew"]), (None, None))
        self.assertIn("n/a", dash.account_b_html(self.section()))

    def test_the_newest_caps_line(self):
        self.bot()
        self.assertIsNone(self.section()["caps"])
        self.put("incentive-mm-2027-01-02.log",
                 "2027-01-02 16:00:00Z [IMM-B] caps over both accounts: old\n"
                 f"2027-01-02 16:50:00Z [IMM-B] {CAPS}\n2027-01-02 16:59:40Z [IMM-B] cycle\n")
        s = self.section()
        self.assertEqual(s["caps"], f"2027-01-02 16:50:00Z {CAPS}")
        self.assertIn("instance a holds 412", dash.account_b_html(s))


class TestBNeverCostsAsPage(Base):
    def test_a_failed_read_says_so_and_keeps_the_bots_files(self):
        self.bot()
        self.client = Client(fail="HTTP 503")
        s = self.section()
        self.assertIsNone(s["kalshi"])
        html = dash.account_b_html(s)
        self.assertIn("account not read", html)
        self.assertIn("503", html)
        self.assertIn("running", html)

    def test_no_key_of_its_own(self):
        self.bot()
        self.reads_as.side_effect = RuntimeError("instance b has no key")
        self.assertIn("instance b has no key", dash.account_b_html(self.section()))

    def test_a_slow_read_is_not_waited_for(self):
        self.bot()
        go = threading.Event()
        self.addCleanup(go.set)
        self.client = Client(wait=go)
        t0 = time.time()
        s = self.section()
        self.assertLess(time.time() - t0, 2.0)
        self.assertIn("still reading", s["err"])

    def test_the_last_read_is_served_between_reads(self):
        self.bot()
        self.section()
        n = len(self.client.calls)
        s = self.section()
        self.assertEqual(len(self.client.calls), n)
        self.assertEqual((s["kalshi"]["cash"], s["err"]), (152714.57, None))

    def test_a_no_api_build_reads_no_account(self):
        self.bot()
        s = self.section(api=False)
        self.reads_as.assert_not_called()
        self.assertEqual((s["kalshi"], s["err"]), (None, "a --no-api build"))

    def test_an_unreadable_folder_is_no_b(self):
        with mock.patch.object(two, "accounts", side_effect=OSError("gone")):
            self.assertIsNone(dash.b_dir())
        self.assertTrue(any("left off the page" in m for m in self.log))


if __name__ == "__main__":
    unittest.main()
