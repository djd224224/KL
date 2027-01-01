"""Tests for send_imm_review.py's budget (THE BUDGET, 2026-12-07): every review email
fits under Gmail's clip, folds its parts in a fixed order, and loses no decision,
flag or waiting line -- each folded part rides along whole in the attached full
review. A synthetic review tree in a temp dir; nothing reads or writes the live
tree, and nothing sends mail."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs
imm_test_sandbox.install()  # before any KL import
import imm_review as rv  # noqa: E402
import imm_tox_ab_report  # noqa: E402
import send_imm_review as sr  # noqa: E402

DAY = date(2026, 11, 24)
PREV = date(2026, 11, 23)
SECTIONS = ["Decisions for you", "What happened", "Bugs and system health", "Missed markets", "Farming ideas",
            "Did past changes work?", "The moat", "How the review gets better", "Data and logging",
            "Mystery section", "Still waiting on you"]
WAITING_LINE = "- R-261123-01 The repo sync is still stuck (1d; text do R-261123-01)"


def _prose(tag: str, kb: float, char: str = "") -> str:
    """A section body of about kb KB: '<tag> opens here.' then paragraphs."""
    para = (f"The {tag} line says what moved{char} and by how much, with $12 and KXTEST-26DEC07 in it. ") * 6
    out = [f"{tag} opens here. " + para]
    while len("\n\n".join(out)) < kb * 1024:
        out.append(para)
    return "\n\n".join(out)


def _evidence() -> dict:
    fams = [{"family": f"Fam {i}", "day": {"net": i}, "d7": {"net": 7 * i}, "d30": {"net": 30 * i}} for i in range(10)]
    reads = [{"keys": [f"k{i}"], "subjects": [f"imm: change number {i}"], "split": "2026-11-17", "scope": "family X",
              "call": "worse" if i < 2 else "better", "before": {"net": 10}, "after": {"net": 5 if i < 2 else 15},
              "delta": {"net": -5 if i < 2 else 5, "rew": 0, "pnl": 0}} for i in range(10)]
    return {
        "day": DAY.isoformat(),
        "scorecard": {"day_totals": {"net": 40, "rew": 55, "pnl": -15, "fills": 3, "cts": 120},
                      "7d": {"mean": 30, "rew_mean": 40, "pnl_mean": -10},
                      "30d": {"mean": 25, "rew_mean": 30, "pnl_mean": -5, "n": 30, "worst": -90, "max_dd": -150,
                              "green": 20, "tax": 0.3}},
        "flags": {"flags": [{"fingerprint": "incident:switch-flipped", "title": "A switch file flipped OFF and back ON",
                             "severity": "P1", "kind": "incident"},
                            {"fingerprint": "ops:uncommitted-live-code", "title": "Uncommitted code the box runs",
                             "severity": "P2", "kind": "ops"}]},
        "books": {"strategies": [{"label": "Nights pilot", "status": "live", "since_from": "2026-11-01",
                                  "day": {"markets": 3, "net": 5, "rew": 6, "pnl": -1}, "d7": {"net": 20},
                                  "since": {"net": 50}}],
                  "families": fams,
                  "time_of_day": {"blocks": [{"block": "00-07", "rew": 5, "trading": -1, "net": 4, "size": 2.0},
                                             {"block": "07-24", "rew": 50, "trading": -14, "net": 36}],
                                  "carry": 0, "unplaced": 0, "have_hours": True},
                  "tie": {"ok": True, "net": 40, "day_net": 40}},
        "moat": {"edge": [{"family": f"Fam {i}", "verdict": "eroding", "lead": 0.7, "recent": {"rew_per_1k": 1.0},
                           "base": {"rew_per_1k": 1.4}} for i in range(4)]},
        "coverage": {"cycles": 100, "dark_minutes": 0},
        "system": {"log": {"by_severity": {}, "new": []}, "tasks": {"failing": []}},
        "data": {"alerts": []},
        "registry": {"n_readouts": 10, "n_merged": 0, "readouts": reads},
        "northstar": {"plan": {"workstreams": []}},
    }


def _findings() -> dict:
    dec = [{"fingerprint": f"loss:decision-{i}", "kind": "loss", "severity": "P1", "title": f"Decision {i}",
            "decision_needed": True,
            "email": {"headline": f"Decision number {i} needs you", "why": "Why it matters. " * 6,
                      "fix": "What the fix does. " * 5, "value": "~$10/day (modelled)"}} for i in range(3)]
    rest = [{"fingerprint": f"bug:finding-{i}", "kind": "bug", "severity": "P2",
             "title": f"Finding {i}: a long technical title " + "x" * 60, "summary": "It breaks. " * 4}
            for i in range(20)]
    comp = [{"fingerprint": "review:make-it-better", "title": "Make the review better", "needs_jack": True,
             "email": {"headline": "A review build for your yes", "why": "Because. " * 20,
                       "fix": "The change. " * 20, "value": "saves an hour a week"}}]
    ideas = [{"fingerprint": "idea:pilot-one", "title": "Pilot one",
              "email": {"headline": "A pilot worth a week", "why": "The tape says so. " * 20,
                        "fix": "Quote it at night. " * 15, "value": "~$5/day (modelled)"}}]
    ns = [{"fingerprint": "northstar:step-one", "title": "Step one", "workstream": "W1",
           "email": {"headline": "The day's step toward the north star", "why": "The gap. " * 20,
                     "fix": "Do this. " * 20, "value": "moves the milestone"}}]
    return {"verdict": "A test day; three things need you.", "findings": dec + rest, "compound": comp,
            "ideas": ideas, "northstar": ns}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        self.review = os.path.join(self.status, "daily_review")
        os.makedirs(self.review)
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root)
        # an earlier day's decision, still proposed: the waiting line R-261123-01
        self._day(PREV, {"verdict": "v", "findings": [{
            "fingerprint": "ops:sync-stuck", "kind": "ops", "severity": "P2", "title": "The repo sync is stuck",
            "decision_needed": True, "email": {"headline": "The repo sync is still stuck"}}]}, "# Verdict\n", {})

    def tearDown(self):
        rv.configure()
        shutil.rmtree(self.root, ignore_errors=True)

    def _day(self, day, findings, review_md, ev):
        d = os.path.join(self.review, day.isoformat())
        os.makedirs(d, exist_ok=True)
        for name, body in (("findings.json", json.dumps(findings)), ("review.md", review_md),
                           ("evidence.json", json.dumps(ev))):
            with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
                fh.write(body)
        rv.ledger_ingest(day)
        return d

    def _review(self, kb=12.0, waiting=True, char="", ns=True):
        md = ["# Verdict", "", "The opening paragraph of the review.", ""]
        if ns:
            md += ["## The north star", "", _prose("North star", 3), ""]
        for h in SECTIONS:
            if h == "Still waiting on you":
                if waiting:
                    md += [f"## {h}", "", WAITING_LINE, ""]
            elif h == "Decisions for you":
                md += [f"## {h}", "", "1. Decision number 0 [[fp:loss:decision-0]]: " + _prose("Decisions", kb / 2), ""]
            else:
                md += [f"## {h}", "", _prose(h, kb * (1.5 if h == "Mystery section" else 1), char), ""]
        return self._day(DAY, _findings(), "\n".join(md), _evidence())

    def _ids(self):
        with open(os.path.join(self.review, DAY.isoformat(), "ids.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def assertNothingLost(self, page):
        ids = self._ids()
        for i in range(3):                                  # every decision card and its text to approve
            self.assertIn(f"Decision number {i} needs you", page)
            self.assertIn(f"do {ids['loss-decision-' + str(i)]}</b>", page)
        for rid in (ids["review-make-it-better"], ids["idea-pilot-one"], ids["northstar-step-one"]):
            self.assertIn(f"do {rid}</b>", page)            # ...and every other ask
        self.assertIn("A switch file flipped OFF and back ON", page)    # every flag
        self.assertIn("Uncommitted code the box runs", page)
        self.assertIn("Waiting on you <span", page)                     # the list, an earlier day's ask in it
        self.assertIn("The repo sync is still stuck", page)
        self.assertIn("do R-261123-01</b>", page)

    def test_a_page_past_the_budget_folds_to_fit_and_loses_nothing(self):
        self._review()
        subject, page, text, attach = sr.build(DAY)
        full = attach[1][1]
        self.assertGreater(sr.page_bytes(full), sr.EMAIL_BUDGET)          # it needed the budget
        self.assertLessEqual(sr.page_bytes(page), sr.EMAIL_BUDGET)
        self.assertNothingLost(page)
        self.assertIn("Shortened to stay under Gmail", page)
        self.assertIn("Everything is in the attached full review.", page)
        self.assertEqual([n for n, _c in attach], ["IMM-evidence-2026-11-24.html", "IMM-review-full-2026-11-24.html"])
        self.assertTrue(full.startswith("<!DOCTYPE html>") and '<meta charset="utf-8">' in full)
        self.assertIn("The moat opens here.", page)                       # a folded section's first sentence...
        self.assertEqual(page.count("The The moat line says"), 0)          # ...not its body
        self.assertGreater(full.count("The The moat line says"), 10)       # the attachment holds all of it
        self.assertFalse(sr.BUILT["over"])
        with open(os.path.join(self.review, DAY.isoformat(), "email.html"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), page)                              # email.html is what was sent

    def test_the_folds_go_in_order_and_never_take_the_protected_parts(self):
        self._review()
        ctx = sr.load_ctx(DAY)
        for r in ctx["rows"][5:9]:
            r["status"] = "shipped"                         # rows the found-today fold may take
        page, full = sr.fit_page(ctx, "", budget=1)        # no page fits: every fold runs
        self.assertEqual(list(ctx["fold_labels"]), ["books", "health", "found", "edge", "changes", "sections",
                                                    "compound", "ideas", "northstar", "decisions"])
        self.assertEqual(ctx["fold_sections"],
                         ["The moat", "Data and logging", "How the review gets better", "Did past changes work?",
                          "Farming ideas", "Missed markets", "Bugs and system health", "Mystery section",
                          "What happened", "Decisions for you"])
        self.assertNotIn("Still waiting on you", ctx["fold_sections"])
        self.assertTrue(ctx["over_budget"])
        self.assertIn("Still past the email", page)
        self.assertNothingLost(page)
        self.assertIn("4 finding", ctx["fold_labels"]["found"])
        self.assertIn("6 of the 7-day change readouts", ctx["fold_labels"]["changes"])   # 8 shown -> the 2 worse
        self.assertIn("and 8 more: the attached full review", page)
        greens = [t for t, c in sr.health_checks(ctx["ev"]) if c == "green"]
        self.assertGreaterEqual(len(greens), 2)
        self.assertIn(f"{len(greens)} more OK", page)                       # one chip for the green checks...
        self.assertNotIn(greens[0], page)
        self.assertIn("1 incident(s) flagged", page)                       # ...the red one still its own

    def test_the_ladder_stops_as_soon_as_the_page_fits(self):
        self._review()
        ctx = sr.load_ctx(DAY)
        full = sr.render_html(ctx)
        page, full2 = sr.fit_page(ctx, "", budget=sr.page_bytes(full) - 1)
        self.assertEqual(full2, full)
        self.assertEqual(list(ctx["fold_labels"]), ["books"])               # one fold was enough
        self.assertFalse(ctx["over_budget"])
        self.assertIn("Everything else, by family", full)
        self.assertNotIn("Everything else, by family", page)

    def test_a_page_under_the_budget_is_untouched(self):
        self._review(kb=1)
        subject, page, text, attach = sr.build(DAY)
        self.assertLessEqual(sr.page_bytes(page), sr.EMAIL_BUDGET)
        self.assertNotIn("Shortened to stay", page)
        self.assertEqual([n for n, _c in attach], ["IMM-evidence-2026-11-24.html"])
        self.assertEqual(page, sr.render_html(sr.load_ctx(DAY)))
        self.assertNothingLost(page)

    def test_the_day_at_the_middle_of_the_book_under_the_headline(self):
        # Jack 2027-01-01: "Do 2"; a day the dashboard has no middle for reads as before
        self._review(kb=1)
        ctx = sr.load_ctx(DAY)
        for page in (sr.render_html(ctx), sr.render_text(ctx)):
            self.assertNotIn("middle of the book", page)
        ctx["ev"]["scorecard"]["mid_gap"] = 75.0
        self.assertIn("At the middle of the book instead of the last trade: trading +$60, net +$115.",
                      sr.render_text(ctx))
        line = sr.render_html(ctx).split("At the middle of the book instead of the last trade: ")[1].split("</div>")[0]
        self.assertIn("+$60</span> &middot; net ", line)
        self.assertIn("+$115</span>", line)

    def test_the_budget_counts_bytes_not_characters(self):
        self._review(kb=3, char="→")                   # an arrow: 1 character, 3 bytes
        ctx = sr.load_ctx(DAY)
        full = sr.render_html(ctx)
        self.assertGreater(sr.page_bytes(full), len(full))
        page, _f = sr.fit_page(ctx, "", budget=len(full))    # fits in characters, not in bytes
        self.assertTrue(ctx.get("fold_labels"))
        self.assertLessEqual(sr.page_bytes(page), len(full))

    def test_the_waiting_block_stays_when_the_review_wrote_no_waiting_section(self):
        # the layout before the list (IMM_REVIEW_WAITLIST=0)
        self._review(waiting=False)
        with mock.patch.object(sr, "WAITLIST", False):
            ctx = sr.load_ctx(DAY)
        self.assertIsNone(ctx["waitlist"])
        self.assertEqual([w["id"] for w in ctx["waiting"]], ["R-261123-01"])
        page, _f = sr.fit_page(ctx, "", budget=1)
        self.assertNotIn("Waiting on you <span", page)
        self.assertIn("| 3 need your OK | ", sr.subject_for(ctx))
        self.assertIn("Still waiting on you", page)
        self.assertIn("The repo sync is still stuck", page)
        self.assertIn("text do R-261123-01", page)

    def test_the_list_holds_every_ask_and_the_subject_counts_the_same(self):
        self._review()
        subject, page, text, _a = sr.build(DAY)
        ctx = sr.load_ctx(DAY)
        ids = self._ids()
        asks = {f"do {ids[k]}" for k in ("loss-decision-0", "loss-decision-1", "loss-decision-2",
                                         "review-make-it-better", "idea-pilot-one", "northstar-step-one")}
        self.assertEqual({r["how"] for r in ctx["waitlist"]}, asks | {"do R-261123-01"})
        self.assertIn("| 7 waiting on you, 6 new", subject)
        self.assertIn("WAITING ON YOU (7)", text)
        self.assertLess(page.index("Waiting on you <span"), page.index("Flagged by rule"))   # at the top
        self.assertIn("Today&#x27;s decisions", page)
        self.assertNotIn("Earlier ", page)                              # no second list lower down
        # a section the review still writes under the old name says what it is
        self.assertNotIn("Still waiting on you", page)
        self.assertIn("Notes on what is waiting", page)

    def test_the_fallback_page_has_the_list_too(self):
        d = self._review()
        os.remove(os.path.join(d, "review.md"))
        subject, page, text, _a = sr.build(DAY)
        self.assertIn("analysis did not run | 7 waiting on you, 6 new", subject)
        self.assertIn("do R-261123-01</b>", page)
        self.assertIn("WAITING ON YOU (7)", text)

    def test_a_list_that_fails_brings_the_old_lines_back(self):
        self._review(waiting=False)
        out = io.StringIO()
        with mock.patch.object(sr, "wait_rows", side_effect=KeyError("x")), redirect_stdout(out):
            subject, page, _t, _a = sr.build(DAY)
        self.assertIn("waiting list failed, the old lines stand in: KeyError", out.getvalue())
        self.assertIn("Still waiting on you", page)
        self.assertIn("text do R-261123-01", page)
        self.assertIn("| 3 need your OK | ", subject)

    def test_the_fallback_page_folds_the_evidence_pack_from_the_end(self):
        d = self._review()
        pack = ["# IMM evidence pack", ""] + [f"## {i}. Section {i}\n\n" + _prose(f"Evidence {i}", 6) + "\n"
                                               for i in range(20)]
        with open(os.path.join(d, "evidence.md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(pack))
        subject, page, text, attach = sr.build(DAY, fallback=True, reason="claude exit 1")
        self.assertLessEqual(sr.page_bytes(page), sr.EMAIL_BUDGET)
        self.assertIn("The analysis did not run", page)
        self.assertIn("0. Section 0", page)                 # the pack's head stays...
        self.assertNotIn("19. Section 19</div>", page)      # ...its tail folds to the attachment
        self.assertIn("the attached evidence pack", page)
        self.assertIn("A switch file flipped OFF and back ON", page)
        self.assertIn("evidence pack", sr.BUILT["folded"][0])                # the pack folds first: it is attached
        self.assertIn("IMM-evidence-2026-11-24.html", [n for n, _c in attach])

    def test_the_send_log_says_what_folded(self):
        self._review()
        out = io.StringIO()
        with mock.patch.object(sr, "send") as snd, redirect_stdout(out):
            self.assertEqual(sr.main(["--day", DAY.isoformat(), "--dry"]), 0)
        snd.assert_not_called()
        log = out.getvalue()
        self.assertIn("budget: ", log)
        self.assertIn("folded: the strategy card", log)
        self.assertNotIn("warning:", log)
        self.assertIn("IMM-review-full-2026-11-24.html", log)

    def test_a_teaser_is_the_first_line_of_prose(self):
        self.assertEqual(sr._teaser("| a | b |\n|---|---|\n| 1 | 2 |\n\n- First point. Second point."),
                         "First point.")
        self.assertEqual(sr._teaser("### Heading\n\n---\n\nPlain words here! More."), "Plain words here!")
        self.assertEqual(sr._teaser(""), "")


class Next7Tests(unittest.TestCase):
    """The next 7 days in the review (Jack 2026-12-28, "Build all"): the evidence's section 1d
    as it is, one row a day once folded, on the page, the fallback and the text part."""
    ROW = {"group": "Rain", "events": 1, "markets": 2, "worth": 300.0, "risk": 200.0, "top": "Rain in Austin?"}
    N7 = {"from": "2026-11-25", "to": "2026-12-01", "programs": {"error": "x"}, "dates": [
              {"day": "2026-11-26", "kind": "recheck", "id": "R-1", "what": "Look again"}],
          "settle": {"to": "2026-12-01", "markets": 2, "worth": 300.0, "risk": 200.0,
                     "late": {"markets": 0, "worth": 0.0}, "unread": {"markets": 0, "worth": 0.0},
                     "days": [{"day": "2026-11-26", "markets": 2, "events": 1, "worth": 300.0, "risk": 200.0,
                               "rows": [ROW]}]}}

    def test_the_block_whole_folded_failed_and_absent(self):
        ctx = {"ev": {"next7": self.N7}}
        page = sr.render_next7(ctx)
        self.assertIn("$200 at risk on 2 markets that settle by Tue 12/1, of $300 they are worth now.", page)
        self.assertIn("Rain: Rain in Austin?</td>", page)
        self.assertIn("Re-check: Look again (R-1)", page)
        self.assertTrue(sr._fold_next7(ctx))
        self.assertFalse(sr._fold_next7(ctx))                  # once
        brief = sr.render_next7(ctx)
        self.assertIn("mostly Rain: Rain in Austin?", brief)
        self.assertNotIn("Rain: Rain in Austin?</td>", brief)
        self.assertIn("Re-check: Look again (R-1)", brief)      # dates never fold
        self.assertIn("    $200 of $300  Rain: Rain in Austin?", "\n".join(sr.next7_text(ctx)))
        for n7, words in (({"error": "boom"}, "Not built (boom)."), (None, "")):
            ctx = {"ev": {"next7": n7}}
            self.assertFalse(sr._fold_next7(ctx))
            self.assertIn(words, sr.render_next7(ctx))
            self.assertIn(words, "\n".join(sr.next7_text(ctx)))
        self.assertEqual((sr.render_next7({"ev": {}}), sr.next7_text({"ev": {}})), ("", []))

    def test_both_pages_and_both_fold_orders_have_it(self):
        b = BudgetTests()
        b.setUp()
        self.addCleanup(b.tearDown)
        b._review(kb=1.0)
        ctx = sr.load_ctx(DAY)
        ctx["ev"]["next7"] = self.N7
        for why in ("", "the review run failed"):
            page, full = sr.fit_page(dict(ctx), why)
            self.assertIn("The next 7 days", page)
            self.assertIn("Rain: Rain in Austin?</td>", full)
        self.assertIn("THE NEXT 7 DAYS", sr.render_text(ctx))


class PaidTests(unittest.TestCase):
    """Rewards paid against modelled in the review (Jack 2026-12-28, "Build all"): the
    evidence's calibration as it is, on the page, the fallback and the text part."""
    RECENT = {"from": "2026-11-19", "to": "2026-11-25", "days": 7, "paid": 210.0, "est": 200.0, "ratio": 1.05,
              "series": {"KXA": {"paid": 210.0, "est": 180.0}},
              "by_day": {f"2026-11-{d}": {"paid": 30.0, "est": 200.0 / 7} for d in range(19, 26)}}
    HEAD = "Kalshi paid $210 for the program periods that ended Wed 11/18 to Tue 11/24; the model had $200"

    @staticmethod
    def ctx(cal):
        return {"day": DAY, "ev": {"scorecard": {"calibration": cal}}}

    def test_the_block_whole_folded_unread_absent_and_off(self):
        ctx = self.ctx({"recent": self.RECENT})
        page = sr.render_paid(ctx)
        self.assertIn(self.HEAD, page)
        self.assertIn("Tue 11/24</td>", page)
        self.assertIn(self.HEAD, "\n".join(sr.paid_text(ctx)))
        self.assertTrue(sr._fold_paid(ctx))
        self.assertFalse(sr._fold_paid(ctx))                   # once
        self.assertIn(self.HEAD, sr.render_paid(ctx))           # the totals stay
        self.assertNotIn("Tue 11/24</td>", sr.render_paid(ctx))
        bare = self.ctx({"ledger_through": "2026-11-25"})       # a calibration without the block
        self.assertFalse(sr._fold_paid(bare))
        self.assertIn("Not read: no paid-against-modelled figures", sr.render_paid(bare))
        for c in (self.ctx(None), {"day": DAY, "ev": {}}):
            self.assertEqual((sr.render_paid(c), sr.paid_text(c), sr._fold_paid(c)), ("", [], False))
        with mock.patch.object(sr, "PAID", False):              # IMM_REVIEW_PAID=0
            ctx = self.ctx({"recent": self.RECENT})
            self.assertEqual((sr.render_paid(ctx), sr.paid_text(ctx), sr._fold_paid(ctx)), ("", [], False))

    def test_every_page_has_it_with_or_without_the_days_numbers(self):
        b = BudgetTests()
        b.setUp()
        self.addCleanup(b.tearDown)
        b._review(kb=1.0)
        ctx = sr.load_ctx(DAY)
        ctx["ev"].setdefault("scorecard", {})["calibration"] = {"recent": self.RECENT}
        for totals in (True, False):
            if not totals:
                ctx["ev"]["scorecard"].pop("day_totals", None)
            for why in ("", "the review run failed"):
                page, full = sr.fit_page(dict(ctx), why)
                self.assertEqual((page.count(self.HEAD), full.count(self.HEAD)), (1, 1))
        self.assertIn("REWARDS PAID AGAINST MODELLED", sr.render_text(ctx))


class WaitingListTests(unittest.TestCase):
    """The list's rows, order and words (Jack 2026-12-28: "Sort by deadline, then dollars, and
    match the subject count"), on ledgers built here."""

    @staticmethod
    def item(title, usd=0.0, sev="P2", first="2026-11-20", status="proposed", **kw):
        return dict({"title": title, "status": status, "severity": sev, "first_seen": first,
                     "impact": {"usd_day": usd, "basis": "modelled"}}, **kw)

    def rows(self, ledger, rows=(), findings=None, ev=None):
        return sr.wait_rows(DAY, ledger, list(rows), findings or {}, ev or {})

    def heads(self, *a, **k):
        return [r["headline"] for r in self.rows(*a, **k)]

    def test_deadline_then_dollars_then_severity_then_age(self):
        led = {"R-1": self.item("old small", 5, first="2026-11-01"), "R-2": self.item("big", 50),
               "R-3": self.item("a leak", -80), "R-4": self.item("no dollars, P1", sev="P1"),
               "R-5": self.item("no dollars, newer", first="2026-11-22"), "R-6": self.item("no dollars, older"),
               "R-7": self.item("due later", decide_by="2026-12-20"),
               "R-8": self.item("due first", 1, decide_by="2026-11-26", decide_why="the test ends"),
               "R-9": self.item("due first, bigger", 9, decide_by="2026-11-26")}
        self.assertEqual(self.heads(led), ["due first, bigger", "due first", "due later", "a leak", "big", "old small",
                                           "no dollars, P1", "no dollars, older", "no dollars, newer"])

    def test_only_what_still_needs_an_answer(self):
        led = {f"R-{s}": self.item(s, status=s) for s in ("proposed", "approved", "rejected", "shipped", "verified",
                                                          "open", "deferred")}
        led["R-later"] = self.item("raised after this day", first="2026-11-25")
        self.assertEqual(self.heads(led), ["proposed"])
        # today's own card: until it is answered. A fix that shipped before and came back still asks
        row = {"id": "R-1", "decision": True, "headline": "Today's card", "value": "", "usd": 0, "sev": "P2"}
        for status, ship, want in (("proposed", None, 1), ("deferred", None, 1), ("approved", None, 0),
                                   ("closed", None, 0), ("shipped", "2026-11-25T14:00:00Z", 0),
                                   ("shipped", "2026-11-22T14:00:00Z", 1), ("shipped", None, 0)):
            it = self.item("t", status=status, ship={"at": ship})
            self.assertEqual(len(self.rows({"R-1": it}, [row])), want, (status, ship))
        self.assertEqual(self.rows({"R-1": self.item("t", status="open")}, [dict(row, decision=False)]), [])

    def test_a_finding_ingest_did_not_file_is_still_a_row(self):
        row = {"id": None, "decision": True, "headline": "No id", "value": "", "usd": 3.0, "sev": "P1"}
        r, = self.rows({}, [row, dict(row, decision=False)])
        self.assertEqual((r["headline"], r["how"], r["new"]), ("No id", "not in the ledger yet: ask for it by name", True))

    def test_cheap_series_and_todos_are_rows(self):
        ev = {"cheap": {"new": [{"series": "KXNEW", "title": "New one", "usd_day": 3.0, "first_seen": "2026-11-24",
                                 "program_end": "2026-11-27T05:00:00Z"}],
                        "waiting": [{"series": "KXOLD", "usd_day": 1.5, "first_seen": "2026-11-20",
                                     "program_end": "2026-11-01"}], "n_waiting": 4}}
        fj = {"waiting": [{"todo": "Sign the login back in", "how": "run it", "decide_by": "2026-11-25",
                           "why": "the token dies"}]}
        wl = self.rows({}, findings=fj, ev=ev)
        self.assertEqual([(r["headline"], r["by"]) for r in wl], [
            ("Sign the login back in", "2026-11-25"), ("Cheap-side books: New one", "2026-11-27"),
            ("Cheap-side books: KXOLD", None), ("3 more cheap-side series", None)])
        self.assertEqual(wl[1]["how"], "approve KXNEW for the cheap-side books")
        self.assertEqual(sr.wait_counts(wl), (6, 1, 2))                 # the "3 more" count as three
        t = "\n".join(sr.waitlist_text({"day": DAY, "waitlist": wl}))
        self.assertIn("WAITING ON YOU (6)", t)
        self.assertIn("- today, Wed 11/25 (the token dies): Sign the login back in", t)
        self.assertIn("- by Fri 11/27 (its program ends): Cheap-side books: New one", t)
        self.assertIn('   "approve KXOLD for the cheap-side books"; $1.50/day (modelled); 4 days', t)

    def test_the_words_of_a_deadline(self):
        def due(by):
            return sr._wait_parts({"day": DAY}, {"by": by, "since": "2026-11-23", "new": False})
        self.assertEqual(due("2026-11-24"), ("was due Tue 11/24", sr.RED, "1 day"))
        self.assertEqual(due("2026-11-25"), ("today, Wed 11/25", sr.RED, "1 day"))      # the morning it is read
        self.assertEqual(due("2026-11-28"), ("by Sat 11/28", sr.AMBER, "1 day"))
        self.assertEqual(due("2026-11-29"), ("by Sun 11/29", sr.INK, "1 day"))
        self.assertEqual(due(None), ("", sr.INK, "1 day"))
        self.assertEqual(sr._wait_parts({"day": DAY}, {"by": None, "since": None, "new": True})[2], "new")

    def test_an_empty_list_says_so(self):
        ctx = {"day": DAY, "waitlist": [], "ev": {}, "decisions": []}
        self.assertIn("Nothing is waiting on you.", sr.render_waitlist(ctx))
        self.assertIn("| nothing waiting on you", sr.subject_for(ctx))
        self.assertEqual(sr.render_waitlist({"day": DAY}), "")          # off: no block at all
        self.assertEqual(sr.waitlist_text({"day": DAY}), [])

    def test_the_subject_names_a_new_or_dated_row_only(self):
        ctx = {"day": DAY, "ev": {}, "decisions": [], "waitlist": self.rows({"R-1": self.item("Old one", 90)})}
        self.assertTrue(sr.subject_for(ctx).endswith("| 1 waiting on you"))
        ctx["waitlist"] = self.rows({"R-1": self.item("Old one", 90), "R-2": self.item("New one", first="2026-11-24")})
        self.assertTrue(sr.subject_for(ctx).endswith("| 2 waiting on you, 1 new | New one"))

    def test_text_is_escaped(self):
        h = sr.render_waitlist({"day": DAY, "waitlist": self.rows({"R-1": self.item("a <b> & c", decide_by="2026-11-30",
                                                                                   decide_why="<x>")})})
        self.assertIn("a &lt;b&gt; &amp; c", h)
        self.assertIn("(&lt;x&gt;)", h)


class NorthstarPoolLineTests(unittest.TestCase):
    """The north-star card says our share of Kalshi's reward pool every day (evidence 0b,
    R-261206-16; Jack 2026-12-07: "Measure our share of Kalshi's reward pool every day"). Made-up
    numbers: the repo is public."""
    PS = {"days": 28, "credits_through": "2026-12-05", "credits_age_days": 1,
          "now": {"from": "2026-11-08", "to": "2026-12-05", "pool_usd": 1000.0, "credited_usd": 25.0,
                  "share": 0.025},
          "prior": {"from": "2026-10-11", "to": "2026-11-07", "pool_usd": 800.0, "credited_usd": 16.0,
                    "share": 0.02}}

    def test_the_line_says_both_windows_measured(self):
        line = sr._ns_pool_line(self.PS)
        self.assertEqual(line, "Our share of Kalshi's reward pool [M]: 2.50% over the 4 weeks to 2026-12-05 "
                               "(pool $1,000/day, our credits $25/day); 2.00% the 4 weeks before.")

    def test_old_credits_say_so_and_a_failed_read_is_a_line(self):
        ps = dict(self.PS, credits_age_days=6, prior={})
        line = sr._ns_pool_line(ps)
        self.assertNotIn("the 4 weeks before", line)
        self.assertIn("the credits on file end 2026-12-05, 6 days back.", line)
        # Jack 2026-12-18: "dont bring up rewards statement paste and repo visibility anymore"
        self.assertNotIn("paste", line)
        self.assertEqual(sr._ns_pool_line({"error": "reward_credits.csv holds no credit"}),
                         "Our share of Kalshi's reward pool: not read (reward_credits.csv holds no credit).")
        self.assertEqual(sr._ns_pool_line(None), "")
        self.assertIn("no share", sr._ns_pool_line(dict(self.PS, now={"share": None})))

    def test_the_card_and_the_text_carry_it(self):
        ctx = {"ev": {"northstar": {"pool": self.PS}}}
        self.assertIn("2.50% over the 4 weeks to 2026-12-05", sr.render_northstar(ctx, fallback=True))
        self.assertTrue(any("2.50% over the 4 weeks" in ln for ln in sr.northstar_text(ctx, fallback=True)))
        ctx = {"ev": {"northstar": {"window_days": 28}}}    # IMM_REVIEW_POOL_SHARE=0: no line at all
        page = sr.render_northstar(ctx, fallback=True)
        self.assertIn("The north star", page)
        self.assertNotIn("reward pool", page)


class UnofferedPassesTests(unittest.TestCase):
    """The farming-ideas block names every block that cleared the scan's bar and that the
    review did not offer (Jack 2026-12-21: "Why no new cheap books or night pilot suggestions")."""

    @staticmethod
    def ctx(passes, ideas=()):
        return {"ev": {"ideas": {"series_scored": 3, "blocks_tested": 9, "ideas": passes, "vetoed": []}},
                "findings": {"ideas": list(ideas)}, "ideas": []}

    @staticmethod
    def p(series, net, left=6, **kw):
        return dict({"series": series, "block": "00-07", "net": net, "windows_left": left,
                     "net_total": net * left, "stopped": None}, **kw)

    def test_each_pass_no_idea_names_is_listed_biggest_first(self):
        ps = [self.p("KXAAA", 2.0), self.p("KXBBB", 8.52), self.p("KXAAAB", 1.0, stopped={"by": "x"})]
        line = sr.unoffered_passes(self.ctx(ps, [{"title": "Quote KXAAA 00-07 ET"}]))
        self.assertTrue(line.startswith("Cleared the bar, not offered above (2;"), line)
        self.assertIn("KXBBB 00-07 ET +$8.52 a window x 6; KXAAAB 00-07 ET +$1.00 a window x 6 (has a stop).", line)
        self.assertNotIn("KXAAA 00-07", line)            # offered; KXAAAB is its own series
        self.assertIn("KXBBB 00-07 ET", sr.render_ideas(self.ctx(ps)))

    def test_nothing_to_say(self):
        self.assertEqual(sr.unoffered_passes({}), "")
        self.assertEqual(sr.unoffered_passes(self.ctx([])), "")
        self.assertEqual(sr.unoffered_passes(self.ctx([self.p("KXAAA", 2.0)], [{"ask": "KXAAA at night?"}])), "")
        self.assertEqual(sr.unoffered_passes({"ev": {"ideas": {"error": "x"}}}), "")

    def test_a_long_list_is_cut_and_says_so(self):
        line = sr.unoffered_passes(self.ctx([self.p(f"KXS{i:02d}X", 1.0 + i) for i in range(20)]))
        self.assertIn("not offered above (20;", line)
        self.assertIn("; and 5 more.", line)


class LossesBlockTests(unittest.TestCase):
    """The email's Losses investigated block (Jack 2026-12-29: "each large loss or consistent
    pattern of losses should be picked up and investigated on daily review email, with a proposed
    suggestion if needed"): every loss flag with what the review found and suggests, and NOT
    INVESTIGATED in red where it filed nothing. Made-up names and numbers."""

    PAT = "Loss pattern: KXWALK (Fam) loss cases in 3 markets on 3 of the last 7 days, -$147.00 to date"
    ONE = "Loss case: KXLONE-E1-T1 (Fam) the day's fills are marked -$50.00 to date"

    def ctx(self, rows=()):
        flags = [{"fingerprint": "loss-pattern:kxwalk", "title": self.PAT, "severity": "P2", "kind": "loss"},
                 {"fingerprint": "loss:kxlone-e1-t1:2026-11-24", "title": self.ONE, "severity": "P2",
                  "kind": "loss"},
                 {"fingerprint": "incident:switch-flipped", "title": "A switch file flipped OFF and back ON",
                  "severity": "P1", "kind": "incident"}]
        return {"ev": {"flags": {"flags": flags}}, "rows": list(rows)}

    def test_each_loss_shows_what_happened_and_the_suggestion(self):
        found = {"fp": rv._slug("loss-pattern:kxwalk"), "id": "R-261124-03",
                 "why": "Our bid followed a book that tiny bids stepped up 0.1c at a time, then a block was sold "
                        "to it.", "fix": "Hold a bid near its own usual level.", "value": "~$20/day (modelled)"}
        with mock.patch.object(rv, "ledger_state", return_value={}):
            c = self.ctx([found])
            h = sr.render_losses(c)
            for words in ("Losses investigated", self.PAT.replace("$", "$"), "R-261124-03", "What happened:",
                          "stepped up 0.1c at a time", "Suggestion:", "Hold a bid near its own usual level.",
                          "(~$20/day (modelled))", self.ONE.replace("'", "&#x27;"), "NOT INVESTIGATED by the review",
                          "1 of 2 not investigated today"):
                self.assertIn(words, h)
            self.assertNotIn("switch file flipped", h)             # not a loss: the flags block's
            t = "\n".join(sr.loss_text(c))
            self.assertIn("LOSSES INVESTIGATED (2)", t)
            self.assertIn("  What happened: Our bid followed a book", t)
            self.assertIn("  Suggestion: Hold a bid near its own usual level. (~$20/day (modelled))", t)
            self.assertIn(f"- [P2] {self.ONE} (NOT INVESTIGATED by the review)", t)
            # the flags block leaves them to this one, and still counts them in the subject
            f = sr.render_flags(c)
            self.assertIn("switch file flipped", f)
            self.assertNotIn("KXWALK", f)
            self.assertNotIn("KXLONE", "\n".join(sr.flag_text(c)))
            self.assertEqual(sr._missed_flags(c), " | 2 flags not raised")
            # a finding with no fix says so; an open ledger item not re-raised is amber, not a miss
            c2 = self.ctx([{**found, "fix": "", "value": ""}])
            self.assertIn("no change proposed", sr.render_losses(c2))
        held = {"R-261120-01": {"fingerprint": "loss:kxlone-e1-t1:2026-11-24", "status": "proposed"}}
        with mock.patch.object(rv, "ledger_state", return_value=held):
            h = sr.render_losses(self.ctx([found]))
            self.assertIn("R-261120-01 open, not re-raised today", h)
            self.assertNotIn("not investigated today", h)

    def test_the_fallback_the_switch_and_nothing_to_show(self):
        with mock.patch.object(rv, "ledger_state", return_value={}):
            c = self.ctx()
            h = sr.render_losses(c, fallback=True)
            self.assertIn("the analysis did not run", h)
            self.assertNotIn("NOT INVESTIGATED", h)
            self.assertIn("(the analysis did not run)", "\n".join(sr.loss_text(c, fallback=True)))
            with mock.patch.object(sr, "LOSSES_ON", False):          # back in the flags block as plain lines
                self.assertEqual(sr.render_losses(c), "")
                self.assertEqual(sr.loss_text(c), [])
                self.assertIn("KXWALK", sr.render_flags(c))
            none = {"ev": {"flags": {"flags": []}}, "rows": []}
            self.assertEqual(sr.render_losses(none), "")
            self.assertEqual(sr.loss_text(none), [])


class RunningTestsBlockTests(unittest.TestCase):
    """The email's Running tests block (Jack 2026-12-14: "suggestions on improving the existing
    test? it should"): every test with the review's call, NO CALL in red where there is none,
    then the new test offered or why none."""

    def ctx(self, findings):
        tests = [{"key": "ca-trial", "label": "Foot traffic trial", "status": "live",
                  "until": rv._ts_of("2027-01-01T05:00:00Z"), "since_from": "2026-12-10",
                  "since": {"net": 143.1, "rew": 143.2, "pnl": -0.1, "days": 4}, "per_day_7": 35.77,
                  "per_day_before": None},
                 {"key": "nights", "label": "Nights pilot", "status": "live", "until": None,
                  "since_from": "2026-11-27", "since": {"net": 331.46, "rew": 471.12, "pnl": -139.66, "days": 17},
                  "per_day_7": 6.73, "per_day_before": 28.44}]
        return {"ev": {"tests": {"tests": tests}}, "findings": findings,
                "ideas": [{"fp": "ft-next-door", "id": "R-261215-04"}]}

    def test_calls_missing_calls_and_the_next_test(self):
        c = self.ctx({"tests": [{"key": "ca-trial", "call": "keep", "why": "pays; programs relist weekly",
                                 "suggestion": "watch the crowding at 2c"}],
                      "tests_next": {"idea": "ft-next-door"}})
        h = sr.render_tests(c)
        self.assertIn("Running tests", h)
        self.assertIn("Foot traffic trial", h)
        self.assertIn("ends Dec 31 ET (01-01 05:00Z)", h)
        self.assertIn("+$143 over 4 days since 12-10", h)
        self.assertIn("<b>KEEP:</b>", h)
        self.assertIn("NO CALL by the review", h)                   # the nights pilot has none
        self.assertIn("last 7 days +$7/day against +$28/day before", h)
        self.assertIn("New test offered today: idea <b>R-261215-04</b>", h)
        t = "\n".join(sr.tests_text(c))
        self.assertIn("RUNNING TESTS (2)", t)
        self.assertIn("   NO CALL by the review", t)
        self.assertIn("New test offered today: idea R-261215-04", t)
        h = sr.render_tests(self.ctx({"tests_next": {"why_none": "nothing cleared the bar"}}))
        self.assertIn("No new test today: nothing cleared the bar", h)
        h = sr.render_tests(self.ctx({}))
        self.assertIn("The review offered no new test and did not say why.", h)
        self.assertEqual(sr.render_tests({"ev": {}, "findings": {}}), "")
        self.assertEqual(sr.tests_text({"ev": {}, "findings": {}}), [])

    def test_a_live_ab_shows_its_own_record(self):
        """An A/B row (imm_tox_ab_report.review_rows) carries its score as its record. The two the
        portfolio digest scores point there (Jack 2026-12-28: "cut repeats"); their call stays."""
        rec, there = "day 1 of 28; 1 treated / 1 control units", "results: the 7:05 portfolio digest, Live A/B tests"

        def shown(key):
            c = self.ctx({"tests": [{"key": key, "call": "keep", "why": "too early to read"}]})
            c["ev"]["tests"]["tests"].append(
                {"key": key, "label": "Some A/B", "kind": "ab", "status": "RUNNING",
                 "until": rv._ts_of("2027-01-13T00:00:00Z"), "since_from": "2026-12-16",
                 "since": {"net": -1.0, "rew": -0.2, "pnl": None, "days": 1}, "per_day_7": None,
                 "per_day_before": None, "record": rec})
            for words in (sr.render_tests(c), "\n".join(sr.tests_text(c))):
                self.assertNotIn("over 1 days since 12-16", words)
                self.assertIn("too early to read", words)
                yield rec in words, there in words
        self.assertEqual(sorted(sr.DIGEST_TESTS), sorted(imm_tox_ab_report.KEY.values()))
        self.assertEqual(list(shown("other-ab")), [(True, False)] * 2)
        for key in sr.DIGEST_TESTS:
            self.assertEqual(list(shown(key)), [(False, True)] * 2)
            with mock.patch.object(sr, "ONCE", False):          # IMM_REVIEW_ONCE=0
                self.assertEqual(list(shown(key)), [(True, False)] * 2)


class OnceTests(unittest.TestCase):
    """The review says each thing once and names its profit (Jack 2026-12-28, "Build all": "cut
    repeats and label profit")."""
    BODY = """Two need you.

1. **Stop the thing (R-261224-01)**
   - **What is wrong:** it breaks.

   | a | b |
   |---|---|
   | 1 | 2 |

   - **The fix:** patch it. Text "do R-261224-01" to approve.

2. **Move the other R-261224-02.** Lead words.
   More of it.

3. **A fourth R-261224-09**
   Its reason.

A closing sentence."""
    MD = """# Verdict

The opening paragraph.

## Decisions for you

1. **Decision zero [[fp:loss:decision-0]]**
   - **What is wrong:** the zero reason.
   - **The fix:** the zero fix.

2. **Decision one [[fp:loss:decision-1]]**
   Only the one evidence.

## What happened

The day went by.

## The moat

It holds.
"""

    def setUp(self):
        self.b = BudgetTests()
        self.b.setUp()
        self.addCleanup(self.b.tearDown)

    def day(self, md=MD):
        self.b._day(DAY, _findings(), md, _evidence())
        return sr.load_ctx(DAY)

    def test_an_item_goes_to_its_card_and_the_rest_stays(self):
        cards = [{"id": "R-261224-01"}, {"id": "R-261224-02"}, {"id": ""}]
        took, left = sr.split_decisions(self.BODY, cards)
        self.assertEqual(took, {
            "R-261224-01": "- **What is wrong:** it breaks.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
                           "- **The fix:** patch it.",
            "R-261224-02": "Lead words.\n\nMore of it."})
        self.assertEqual(left, "Two need you.\n\n3. **A fourth R-261224-09**\n   Its reason.\n\nA closing sentence.")
        self.assertEqual(sr.split_decisions(self.BODY, []), ({}, self.BODY))        # no card: nothing moves
        self.assertEqual(sr.split_decisions("Nothing today.", cards), ({}, "Nothing today."))

    def test_each_thing_prints_once_on_the_page_and_in_the_text(self):
        ctx = self.day()
        page, text = sr.render_html(ctx), sr.render_text(ctx)
        for words in ("A test day; three things need you.", "The opening paragraph.", "the zero reason.",
                      "the zero fix.", "Only the one evidence.", "The day went by."):
            self.assertEqual((page.count(words), text.count(words)), (1, 1), words)
        for gone in ("Decisions in detail", "details below", "# Verdict"):
            self.assertNotIn(gone, page + text)
        self.assertLess(page.index("What happened"), page.index("The opening paragraph."))
        self.assertLess(page.index("the zero reason."), page.index("What happened"))       # in its card
        # the short why and fix stand in only for what the reasoning does not say
        self.assertEqual([sr.card_parts(ctx, r)[::2] == (r["why"], r["fix"]) for r in ctx["decisions"]],
                         [False, True, True])
        self.assertEqual(sr.card_parts(ctx, ctx["decisions"][0])[::2], ("", ""))
        self.b.assertNothingLost(page)

    def test_the_reasoning_folds_last_to_the_short_why_and_fix(self):
        ctx = self.day()
        page, full = sr.fit_page(ctx, "", budget=1)
        self.assertEqual(list(ctx["fold_labels"])[-1], "decisions")
        self.assertFalse(sr._fold_decisions(ctx))                                     # once
        self.assertNotIn("the zero reason.", page)
        self.assertEqual(page.count("the reasoning: the attached full review"), 2)      # the third had none
        self.assertIn("What the fix does.", page)
        self.assertIn("the zero reason.", full)
        self.assertIn("the zero reason.", sr.render_text(ctx))                         # the text part never folds
        self.b.assertNothingLost(page)

    def test_an_item_with_no_card_and_an_opening_with_no_home_still_show(self):
        ctx = self.day(self.MD.replace("## What happened", "## Something else").replace(
            "## Something else", "3. **A fourth one**\n   Its reason.\n\n## Something else"))
        page, text = sr.render_html(ctx), sr.render_text(ctx)
        self.assertEqual(ctx["opening_in"], "")
        for words in ("Its reason.", "The opening paragraph."):
            self.assertEqual((page.count(words), text.count(words)), (1, 1), words)
        self.assertIn("Decisions in detail", page)
        self.assertLess(page.index("The opening paragraph."), page.index("Waiting on you <span"))

    def test_off_or_failed_is_the_old_page(self):
        with mock.patch.object(sr, "ONCE", False):                                     # IMM_REVIEW_ONCE=0
            ctx = self.day()
            old, text = sr.render_html(ctx), sr.render_text(ctx)
        for words in ("Decisions in detail", "details below", "the zero reason.", "What the fix does."):
            self.assertIn(words, old)
        self.assertEqual(old.count("A test day; three things need you."), 2)            # the hidden line too
        self.assertLess(old.index("The opening paragraph."), old.index("Waiting on you <span"))
        self.assertIn("# Verdict", text)
        out = io.StringIO()
        with mock.patch.object(sr, "once_layout", side_effect=KeyError("x")), redirect_stdout(out):
            ctx = self.day()
        self.assertIn("the once-only layout failed, the old one stands in: KeyError", out.getvalue())
        self.assertEqual(sr.render_html(ctx), old)

    def test_the_profit_line_says_whose_and_when(self):
        def line(**firm):
            ns = {"firm": dict({"profit": 1234.0}, **firm)}
            return sr.render_northstar({"ev": {"northstar": ns}}, fallback=True)
        self.assertIn("Account profit to date +$1,234 (at 7am Tue 11/24, the portfolio digest&#x27;s Total profit)",
                      line(as_of="2026-11-24"))
        self.assertIn("Account profit to date +$1,234 (the portfolio digest&#x27;s Total profit)", line())
        with mock.patch.object(sr, "ONCE", False):
            self.assertIn("Profit to date +$1,234", line(as_of="2026-11-24"))
            self.assertNotIn("Total profit", line(as_of="2026-11-24"))


if __name__ == "__main__":
    unittest.main()
