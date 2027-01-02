"""imm_dashboard_script_check: the page's script, run in a real browser."""
import imm_test_sandbox  # never the live run-logs
imm_test_sandbox.install()
import os
import re
import shutil
import tempfile
import threading
import unittest

import imm_dashboard as D
import imm_dashboard_script_check as K
import imm_dashboard_serve as S

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = ('<html lang="en"{html}><head></head><body{body}><main id="app">'
        '<section id="drivers"{a}></section><section id="health"{b}></section></main></body></html>')


def page(html="", body="", a="", b=""):
    return PAGE.format(html=html, body=body, a=a, b=b)


class Marks(unittest.TestCase):
    def test_what_the_page_said_of_itself(self):
        m = K.read_marks(page(' data-ok="1"', ' class="phone"', ' class="fold"', ' class="fold wait"'))
        self.assertEqual(m, {"ok": True, "err": "", "phone": True, "sections": 2, "folded": 2, "waiting": 1})
        m = K.read_marks(page(' data-err="x is not defined"'))
        self.assertEqual((m["ok"], m["err"], m["phone"], m["folded"]), (False, "x is not defined", False, 0))
        self.assertEqual(K.read_marks("")["sections"], 0)

    def test_a_view_passes_only_when_it_drew_whole(self):
        ok = {"ok": True, "err": "", "phone": False, "sections": 12, "folded": 0, "waiting": 0}
        self.assertEqual(K.verdict("desktop", "light", ok), [])
        self.assertEqual(K.verdict("phone", "light", dict(ok, phone=True, folded=12)), [])
        for view, marks, word in (("desktop", dict(ok, err="boom"), "threw: boom"),
                                  ("desktop", dict(ok, ok=False), "did not run to the end"),
                                  ("desktop", dict(ok, sections=0), "no sections"),
                                  ("desktop", dict(ok, waiting=2), "2 section(s) still waiting"),
                                  ("desktop", dict(ok, phone=True, folded=12), "the desktop page folded"),
                                  ("phone", ok, "did not fold"),
                                  ("phone", dict(ok, phone=True, folded=11), "only 11 of 12")):
            self.assertTrue(any(word in b for b in K.verdict(view, "light", marks)), (view, marks, word))
        self.assertEqual(K.verdict("phone", "none", ok), [])          # the no-data page has nothing to fold

    def test_a_view_still_waiting_for_its_parts_gets_another_look(self):
        """Jack 2026-12-28: "Yes", to "make the page check wait out a busy box"."""
        slow = page(' data-ok="1"', "", ' class="wait"', "")
        fine = page(' data-ok="1"')
        seen = []

        def dump(doms):
            it = iter(doms)

            def go(exe, url, w, h, profile, budget_ms):
                seen.append((os.path.basename(profile), budget_ms))
                return next(it)
            return go

        marks, bad, n = K.check_view("exe", "u", "desktop", "light", 1400, 900, "root", dump=dump([slow, fine]))
        self.assertEqual((bad, n, marks["waiting"]), ([], 2, 0))
        self.assertEqual(seen, [("profile-light-desktop-1", K.BUDGET_MS), ("profile-light-desktop-2", 2 * K.BUDGET_MS)])
        del seen[:]
        marks, bad, n = K.check_view("exe", "u", "desktop", "light", 1400, 900, "root", dump=dump([slow] * 3))
        self.assertEqual((n, len(seen), K.TRIES), (3, 3, 3))                  # still waiting after every look: it fails
        self.assertTrue(any("still waiting" in b for b in bad), bad)
        # a script error, or a page that did not run to its end, fails on the first look
        for dom in (page(' data-ok="1" data-err="boom"', "", ' class="wait"', ""), page("", "", ' class="wait"', ""),
                    page(' data-err="boom"')):
            del seen[:]
            _m, bad, n = K.check_view("exe", "u", "desktop", "light", 1400, 900, "root", dump=dump([dom]))
            self.assertEqual((n, len(seen), bool(bad)), (1, 1, True))
        del seen[:]
        self.assertEqual(K.check_view("exe", "u", "desktop", "light", 1400, 900, "root", dump=dump([fine]))[1:], ([], 1))

    def test_the_cards_are_staged_from_copies_never_the_live_folder(self):
        import imm_dash_cards as C
        top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, top, True)
        live = os.path.join(top, "live", "incentive-mm", "dashboard")
        status, dash = os.path.join(top, "stage", "incentive-mm"), os.path.join(top, "stage", "incentive-mm", "dashboard")
        os.makedirs(os.path.join(live, "cache"))
        os.makedirs(os.path.join(top, "live", "risk"))
        os.makedirs(dash)
        K.seed_cards(os.path.join(live, "imm_dashboard.html"), status, dash)          # nothing to copy: no error
        self.assertEqual(os.listdir(dash), [])
        put = {os.path.join(live, "cache", C.CACHE_NAME): '{"paths": {"a": "b"}}',
               os.path.join(top, "live", "incentive-mm", C.CALIB_NAME): '{"recent": {}}',
               os.path.join(top, "live", "risk", "shadow_2026-12-27.jsonl"): "old\n",
               os.path.join(top, "live", "risk", "shadow_2026-12-28.jsonl"): "x" * (C.LIMITS_TAIL_BYTES + 10) + "\nlast\n"}
        for p, text in put.items():
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        K.seed_cards(os.path.join(live, "imm_dashboard.html"), status, dash)
        with open(os.path.join(dash, "cache", C.CACHE_NAME)) as f:
            self.assertEqual(f.read(), '{"paths": {"a": "b"}}')
        self.assertTrue(os.path.exists(os.path.join(status, C.CALIB_NAME)))
        risk = os.path.join(top, "stage", C.RISK_DIR)
        self.assertEqual(os.listdir(risk), ["shadow_2026-12-28.jsonl"])                # the newest log, its tail only
        with open(os.path.join(risk, "shadow_2026-12-28.jsonl"), "rb") as f:
            tail = f.read()
        self.assertEqual((len(tail), tail[-5:]), (C.LIMITS_TAIL_BYTES, b"last\n"))
        for p, text in put.items():                                                    # the live side as it was
            with open(p, encoding="utf-8", newline="") as f:
                self.assertEqual(f.read(), text)

    def test_no_browser_or_no_page_checks_nothing(self):
        said = []
        self.assertEqual(K.run(os.path.join(HERE, "no-such-page.html"), out=said.append), 2)
        self.assertTrue(said)


class TheTemplateSaysWhatTheCheckReads(unittest.TestCase):
    """The marks are the page's own: a template that drops them would pass nothing."""

    def test_the_marks_and_the_new_parts_are_in_the_template(self):
        with open(os.path.join(HERE, "imm_dashboard_template.html"), encoding="utf-8") as f:
            t = f.read()
        for word in ('r.dataset.err = ', 'document.documentElement.dataset.ok = "1"', 'id="livebar"', 'id="farm"',
                     'id="winSel"', "/imm_dashboard/live.json", "/imm_dashboard/open?s=", "const FOLD = ", "!l.off",
                     # 2026-12-28, "Build all": the scoreboard, the hour comparison, the strip's ET day, the floor's name
                     "function scoreCells()", "function sameHour()", "function stripPnl()", "function floorW(",
                     "function restartGaps()", 'id="lineupNote"', 'id="opens"', "unquoted_alert_90d", "x1_90d",
                     "r.x1_90d == null", "(90 days not read)",
                     # 2026-12-28, "1-5": the tables behind the scoreboard, launches on the 90-day bar, the strip's account
                     "function scoreMore()", "function drawScoreMore()", "function liveAcct(", "r.g_est_90d == null",
                     'id="sb_', "LIVE.acct", "const ACCT_LATE_S = 660;", "logged every 5 minutes",      # no 90-day figure: named at today's, never dropped
                     # 2026-12-28, "Yes" to four more: four weeks beside the last, inside a family, did each rule hold
                     "function drawFamSeries()", 'id="sb_ser"', "r.weeks_over", "fam.book_long", "Did each incident's rule hold?",
                     '$("sb_inc")', "Tap a family for what is inside it.",
                     # 2027-01-01, "the new one should show next to it": both nets in the headline, each named
                     'id="sumMid"', "at Kalshi\\'s last trade</div>", "at the mid-price</div>", '"</div>" + netMid + midWait + "</div>"',
                     # 2027-01-01: a period whose old files are still to read says so, in place of a blank
                     'id="sumMidWait"', "mid-price still loading, "):
            self.assertIn(word, t, word)
        self.assertNotIn('"Biggest move: "', t)          # information, not an alert (Jack 2026-12-28)
        self.assertEqual(t.count("$1-per-market"), 3)    # floorW's own text, and two static lines it renames (.floorw)
        self.assertEqual(t.count('<span class="floorw">$1-per-market-per-period floor</span>'), 2)
        self.assertNotIn("paste the statement", t)       # Jack: never ask for a statement paste
        # a section the page folds has a draw and a place in the list of what it reads, or needs nothing
        secs = re.findall(r'<section id="([a-z]+)">', t)
        draws = re.search(r"const DRAW = \{(.*?)\};", t, re.S).group(1)
        for s in secs:
            self.assertRegex(draws, r"\b" + s + r": render")


@unittest.skipUnless(K.browser(), "no Chrome or Edge on this box")
class InARealBrowser(unittest.TestCase):
    """The template with no data: every line of the script is parsed and its
    top level runs, at desktop and at phone width. (The page's data is the
    account's: the whole page on live data is `python
    imm_dashboard_script_check.py`, run before a template change lands.)"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        with open(os.path.join(self.d, "imm_dashboard.html"), "w", encoding="utf-8", newline="") as f:
            f.write(self.text())
        S._log_path = os.path.join(self.d, "serve.log")
        self.srv = S.make_server(self.d, 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.stop)

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        S._log_path = None

    def text(self):
        with open(os.path.join(HERE, "imm_dashboard_template.html"), encoding="utf-8") as f:
            return f.read()

    def dom(self, view, w, h):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/imm_dashboard_full.html"
        return K.dump_dom(K.browser(), url, w, h, os.path.join(self.d, "profile-" + view), budget_ms=4000)

    def test_the_script_parses_and_runs_at_both_widths(self):
        for view, w, h in K.VIEWS:
            dom = self.dom(view, w, h)
            marks = K.read_marks(dom)
            self.assertEqual(marks["err"], "", view)
            self.assertIn("No data embedded", dom, view)
            self.assertEqual(marks["sections"], 0, view)             # the no-data page replaces them


@unittest.skipUnless(K.browser(), "no Chrome or Edge on this box")
class ABrokenScriptIsCaught(InARealBrowser):
    def text(self):
        return super().text().replace('const MINUS = "', 'const MINUS = nowhere_defined + "', 1)

    def test_the_script_parses_and_runs_at_both_widths(self):
        marks = K.read_marks(self.dom("desktop", 1400, 900))
        self.assertIn("nowhere_defined", marks["err"])
        self.assertFalse(marks["ok"])


if __name__ == "__main__":
    unittest.main()
