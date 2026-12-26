"""payout_floor_watch: each check fires on its positive and stays quiet on today's
shapes; the state sends a finding once, re-sends after a failed send, and reports a
blind check once per streak. Temp files and fakes only: no network, no email."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import csv
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import yaml

import payout_floor_watch as pfw


def spec_doc(program_extra=None, schedule=True, extra_paths=None, path_desc=""):
    props = {k: {"type": "string", "description": f"the {k}"} for k in sorted(pfw.KNOWN_PROGRAM_FIELDS)}
    props.update(program_extra or {})
    schemas = {"IncentiveProgram": {"type": "object", "properties": props},
               "Market": {"type": "object", "properties": {"ticker": {"type": "string"}}}}
    if schedule:
        schemas["IncentiveSchedule"] = {"type": "object", "properties": {
            k: {"type": "string", "description": "Recurring incentives — what a market earns"}
            for k in sorted(pfw.KNOWN_SCHEDULE_FIELDS)}}
    paths = {p: {"get": {"summary": f"Get {p}", "description": path_desc or "lists them"}}
             for p in sorted(pfw.KNOWN_INCENTIVE_PATHS)}
    paths["/markets"] = {"get": {"summary": "Get Markets", "description": "a minimum reward of none"}}
    paths.update(extra_paths or {})
    return yaml.safe_dump({"openapi": "3.0.0", "paths": paths, "components": {"schemas": schemas}},
                          allow_unicode=True)


def rss(*items):
    body = "".join(f"<item><title><![CDATA[{t}]]></title><description><![CDATA[{d}]]></description>"
                   f"<guid>{g}</guid><pubDate>Wed, 09 Dec 2026 03:05:36 GMT</pubDate>"
                   f"<link>https://docs.kalshi.com/changelog#{g}</link></item>" for g, t, d in items)
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>c</title>{body}</channel></rss>'


SCHEDULES_ENTRY = ("nov19", "Incentive schedules",
                   "GET /incentive_schedules lists the recurring incentive schedules that have not ended.")
SETTLEMENT_ENTRY = ("dec03", "Exact payout and revenue in settlement history",
                    "GET /portfolio/settlements adds value_dollars and revenue_dollars.")
FLOOR_ENTRY = ("dec20", "Liquidity incentive payouts under $1.00",
               "Liquidity incentive rewards below $1.00 for a period are now paid; the minimum payout is $0.01.")

PROGRAM = {"discount_factor_bps": 5000, "end_date": "2026-12-13T05:00:00Z", "event_ticker": "KXEHSALES-27JAN12",
           "id": "fe15", "incentive_description": "new_event", "incentive_type": "liquidity", "market_id": "01a2",
           "market_ticker": "KXEHSALES-27JAN12-T3.40", "paid_out": False, "period_reward": 500000,
           "series_ticker": "KXEHSALES", "start_date": "2026-12-10T18:01:10Z", "target_size_fp": "1000.00"}


AMENDMENT = ("2026-12-15T21:04:11.000Z", "regulatory/notices/Liquidity Incentive Program Amendment 12-15-26.pdf")
START_NOTICE = ("2027-01-02T15:00:00.000Z", "regulatory/notices/Liquidity Incentive Program Effective Date 1-2-27.pdf")


def folder(*rows, token=""):
    body = "".join(f"<Contents><Key>{k}</Key><LastModified>{at}</LastModified></Contents>" for at, k in rows)
    more = f"<NextContinuationToken>{token}</NextContinuationToken>" if token else ""
    return ('<?xml version="1.0" encoding="UTF-8"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            f"<Name>kalshi-public-docs</Name>{more}{body}</ListBucketResult>")


class Credits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pfw-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "reward_credits.csv")

    def write(self, rows, head=("credit_date", "event_ticker", "amount", "kind")):
        with open(self.path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)

    def test_today_quiet(self):
        # every liquidity credit at or over $1.00; volume credits were never floored
        self.write([("2026-12-06", "KXZAIVSPEND-06DEC26", "6.74", "Liquidity"),
                    ("2026-12-05", "KXA-1", "1.00", "Liquidity"),
                    ("2026-09-16", "KXMLBSEASONGAMES-27", "0.3", "Volume")])
        got, info = pfw.check_credits(self.path)
        self.assertEqual(got, [])
        self.assertEqual(info, {"ledger_through": "2026-12-06", "liquidity_credits": 2, "under_floor": 0})

    def test_sub_dollar_liquidity_credit_confirms(self):
        self.write([("2026-12-21", "KXB-2", "0.42", "Liquidity"),
                    ("2026-12-20", "KXC-3", "0.07", "Liquidity"),
                    ("2026-12-19", "KXA-1", "3.10", "Liquidity")])
        got, info = pfw.check_credits(self.path)
        self.assertEqual(len(got), 1)
        f = got[0]
        self.assertEqual((f["check"], f["key"], f["level"]), ("credits", "credits:under-floor", "confirmed"))
        self.assertIn("2 liquidity credit(s) under $1.00", f["title"])
        self.assertIn("the first on 2026-12-20", f["title"])
        self.assertIn("smallest $0.07", f["detail"])
        self.assertEqual(info["under_floor"], 2)

    def test_changed_columns_raise(self):
        self.write([("2026-12-06", "X", "1.5")], head=("date", "event", "usd"))
        with self.assertRaises(ValueError):
            pfw.check_credits(self.path)


class Spec(unittest.TestCase):
    def test_today_quiet(self):
        # incl. an em dash (the 12/10 Latin-1 trap) and "minimum reward" OUTSIDE the incentive objects
        self.assertEqual(pfw.check_spec(spec_doc()), [])

    def test_new_minimum_field(self):
        got = pfw.check_spec(spec_doc({"min_payout": {"type": "integer",
                                                      "description": "Minimum payout per market in centi-cents"}}))
        keys = {f["key"] for f in got}
        self.assertIn("spec:field:IncentiveProgram.min_payout", keys)
        self.assertTrue(any(k.startswith("spec:wording:IncentiveProgram:") for k in keys))
        self.assertTrue(all(f["level"] == "signal" for f in got))

    def test_any_new_field_counts(self):
        got = pfw.check_spec(spec_doc({"reward_floor_cc": {"type": "integer"}}))
        self.assertIn("spec:field:IncentiveProgram.reward_floor_cc", {f["key"] for f in got})

    def test_new_path_and_path_wording(self):
        got = pfw.check_spec(spec_doc(extra_paths={"/portfolio/incentive_payouts": {"get": {"summary": "Payouts"}}}))
        self.assertEqual([f["key"] for f in got], ["spec:path:/portfolio/incentive_payouts"])
        got = pfw.check_spec(spec_doc(path_desc="Rewards below $1 are not paid"))
        self.assertTrue(got and all(f["key"].startswith("spec:wording:/") for f in got))

    def test_schema_gone(self):
        got = pfw.check_spec(spec_doc(schedule=False))
        self.assertEqual([f["key"] for f in got], ["spec:schema-gone:IncentiveSchedule"])

    def test_not_a_spec_raises(self):
        with self.assertRaises(ValueError):
            pfw.check_spec("<html>rate limited</html>")


class Changelog(unittest.TestCase):
    def test_today_quiet(self):
        self.assertEqual(pfw.check_changelog(rss(SCHEDULES_ENTRY, SETTLEMENT_ENTRY)), [])

    def test_floor_entry(self):
        got = pfw.check_changelog(rss(SCHEDULES_ENTRY, FLOOR_ENTRY, SETTLEMENT_ENTRY))
        self.assertEqual([f["key"] for f in got], ["changelog:dec20"])
        self.assertIn("Liquidity incentive payouts under $1.00", got[0]["title"])
        self.assertIn("docs.kalshi.com/changelog#dec20", got[0]["detail"])

    def test_empty_feed_raises(self):
        with self.assertRaises(ValueError):
            pfw.check_changelog(rss())


class Programs(unittest.TestCase):
    def test_today_quiet(self):
        self.assertEqual(pfw.check_programs([PROGRAM, dict(PROGRAM, max_reward_per_account=100)]), [])

    def test_new_key(self):
        got = pfw.check_programs([PROGRAM, dict(PROGRAM, min_payout=100)])
        self.assertEqual([f["key"] for f in got], ["programs:key:min_payout"])
        self.assertIn("reads like a payout minimum", got[0]["title"])
        self.assertIn("min_payout = 100", got[0]["detail"])

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            pfw.check_programs([])


class Notices(unittest.TestCase):
    """The filing starts the $0.01 minimum "upon exchange notice", on or after 12/31."""

    def test_the_amendment_itself_is_quiet(self):
        self.assertEqual(pfw.check_notices([AMENDMENT, ("2026-12-28T10:00:00.000Z", "regulatory/notices/Fee Schedule.pdf"),
                                            ("2026-12-28T10:00:00.000Z", "regulatory/notices/Slippage Rules.pdf")]), [])

    def test_a_later_liquidity_document_signals(self):
        got = pfw.check_notices([START_NOTICE, AMENDMENT])
        self.assertEqual([(f["check"], f["level"]) for f in got], [("notices", "signal")])
        self.assertIn("Effective Date 1-2-27.pdf", got[0]["title"])
        self.assertIn("regulatory/notices/Liquidity%20Incentive%20Program%20Effective", got[0]["detail"])
        self.assertEqual(len(pfw.check_notices([("2026-12-31T10:00:00.000Z", "regulatory/notices/LIP_notice.pdf")])), 1)
        # the same name posted again on another day is news again
        self.assertNotEqual(got[0]["key"], pfw.check_notices([("2027-01-09T00:00:00.000Z", START_NOTICE[1])])[0]["key"])

    def test_every_page_is_read(self):
        seen = []

        def fetch(url):
            seen.append(url)
            return folder(START_NOTICE) if "continuation-token=" in url else folder(AMENDMENT, token="a+/b=")
        self.assertEqual(pfw.read_notices(fetch), [AMENDMENT, START_NOTICE])
        self.assertEqual(seen, [pfw.NOTICES_URL, pfw.NOTICES_URL + "&continuation-token=a%2B%2Fb%3D"])

    def test_an_empty_folder_raises(self):
        with self.assertRaises(ValueError):
            pfw.check_notices(pfw.read_notices(lambda url: folder()))


class Reads(unittest.TestCase):
    def test_bare_text_yaml_is_utf8(self):
        r = mock.Mock(headers={"content-type": "text/yaml"}, content="a — b".encode("utf-8"),
                      text="a â\u0080\u0094 b")
        with mock.patch("requests.get", return_value=r):
            self.assertEqual(pfw.http_get("https://example.invalid/x"), "a — b")
        r.headers = {"content-type": "application/rss+xml; charset=utf-8"}
        with mock.patch("requests.get", return_value=r):
            self.assertEqual(pfw.http_get("https://example.invalid/x"), r.text)

    def test_one_failed_check_keeps_the_others(self):
        def fetch(url):
            if url == pfw.SPEC_URL:
                raise OSError("429")
            if url == pfw.NOTICES_URL:
                return folder(AMENDMENT)
            return rss(FLOOR_ENTRY)
        tmp = tempfile.mkdtemp(prefix="pfw-")
        self.addCleanup(shutil.rmtree, tmp, True)
        led = os.path.join(tmp, "reward_credits.csv")
        with open(led, "w", encoding="utf-8") as f:
            f.write("credit_date,event_ticker,amount,kind\n2026-12-06,KXA,2.0,Liquidity\n")
        findings, errors, info = pfw.run_checks(fetch=fetch, programs=lambda: [PROGRAM], ledger=led)
        self.assertEqual(set(errors), {"spec"})
        self.assertEqual([f["key"] for f in findings], ["changelog:dec20"])
        self.assertEqual(info["ledger_through"], "2026-12-06")


T0 = datetime(2026, 12, 11, 14, 20, tzinfo=timezone.utc)
SIG = pfw.finding("changelog", "changelog:dec20", "signal", "changelog: payouts under $1.00")
CONF = pfw.finding("credits", "credits:under-floor", "confirmed", "2 liquidity credit(s) under $1.00")


class Decide(unittest.TestCase):
    def test_watching_then_signal_then_confirmed(self):
        st, new, blind, status = pfw.decide({}, [], {}, {"ledger_through": "2026-12-06"}, T0)
        self.assertEqual((new, blind, status["status"], status["since"]), ([], [], "watching", None))
        self.assertFalse(status["ledger_stale"])
        st, new, blind, status = pfw.decide(st, [SIG], {}, {}, T0 + timedelta(days=1))
        self.assertEqual([f["key"] for f in new], ["changelog:dec20"])
        self.assertEqual((status["status"], status["since"]), ("signal", "2026-12-12T14:20:00Z"))
        st, new, blind, status = pfw.decide(st, [SIG], {}, {}, T0 + timedelta(days=2))
        self.assertEqual(new, [])                                   # once only
        st, new, blind, status = pfw.decide(st, [SIG, CONF], {}, {}, T0 + timedelta(days=3))
        self.assertEqual([f["key"] for f in new], ["credits:under-floor"])
        self.assertEqual((status["status"], status["since"]), ("confirmed", "2026-12-14T14:20:00Z"))
        self.assertFalse(status["ledger_stale"])        # 12/06 is 8.6 days before 12/14 14:20Z (limit 10)
        self.assertEqual(len(status["findings"]), 2)

    def test_signal_stays_when_the_feed_rolls_past_it(self):
        st, _, _, _ = pfw.decide({}, [SIG], {}, {}, T0)
        st, new, _, status = pfw.decide(st, [], {}, {}, T0 + timedelta(days=9))
        self.assertEqual((new, status["status"]), ([], "signal"))

    def test_blind_once_per_streak(self):
        st, sent = {}, []
        for d in range(5):
            st, _, blind, status = pfw.decide(st, [], {"spec": "OSError: 429"}, {}, T0 + timedelta(days=d))
            sent += blind
        self.assertEqual(sent, ["spec"])
        self.assertEqual(status["blind_checks"], ["spec"])
        st, _, blind, status = pfw.decide(st, [], {}, {}, T0 + timedelta(days=6))
        self.assertEqual((blind, status["blind_checks"]), ([], []))
        for d in range(7, 10):
            st, _, blind, _ = pfw.decide(st, [], {"spec": "OSError: 429"}, {}, T0 + timedelta(days=d))
            sent += blind
        self.assertEqual(sent, ["spec", "spec"])

    def test_unmark_resends(self):
        st, new, blind, _ = pfw.decide({}, [SIG], {}, {}, T0)
        pfw.unmark(st, new, blind)
        _, new2, _, status = pfw.decide(st, [SIG], {}, {}, T0 + timedelta(hours=24))
        self.assertEqual([f["key"] for f in new2], ["changelog:dec20"])
        self.assertEqual(status["status"], "signal")

    def test_ledger_stale(self):
        _, _, _, status = pfw.decide({}, [], {}, {"ledger_through": "2026-11-28"}, T0)
        self.assertTrue(status["ledger_stale"])
        _, _, _, status = pfw.decide({}, [], {}, {}, T0)
        self.assertIsNone(status["ledger_stale"])


class Render(unittest.TestCase):
    def test_subjects_ascii(self):
        st, new, blind, status = pfw.decide({}, [CONF, SIG], {}, {"ledger_through": "2026-12-21"}, T0)
        subject, text, html = pfw.render(new, blind, status, {})
        self.assertTrue(subject.startswith("Kalshi payout floor CHANGED"))
        subject.encode("ascii")
        text.encode("ascii")
        self.assertIn(pfw.PLAN, text)
        self.assertIn("python payout_floor.py set --at", text)
        self.assertNotIn("paste", text + html)
        self.assertIn("2 liquidity credit(s) under $1.00", html)
        _, new, _, status = pfw.decide({}, [SIG], {}, {}, T0)
        self.assertIn("1 new sign(s) of the $0.01 minimum (changelog)", pfw.render(new, [], status, {})[0])
        subject, _, _ = pfw.render([], ["spec"], status, {"spec": "OSError: 429"})
        self.assertEqual(subject, "Kalshi payout floor watch is blind: spec failed 3 runs running")


class Main(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pfw-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state, self.status = os.path.join(self.tmp, "w.json"), os.path.join(self.tmp, "s.json")
        for name, val in (("STATE_PATH", self.state), ("STATUS_PATH", self.status)):
            p = mock.patch.object(pfw, name, val)
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def read(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def run_main(self, findings, send_ok=True, argv=()):
        with mock.patch.object(pfw, "run_checks", return_value=(findings, {}, {"ledger_through": "2026-12-06"})), \
                mock.patch.object(pfw, "send", return_value=send_ok) as snd:
            self.assertEqual(pfw.main(list(argv)), 0)
        return snd

    def test_sends_once_and_writes_status(self):
        snd = self.run_main([SIG])
        self.assertEqual(snd.call_count, 1)
        self.assertEqual(self.read(self.status)["status"], "signal")
        self.assertEqual(self.run_main([SIG]).call_count, 0)

    def test_failed_send_retries_next_run(self):
        self.assertEqual(self.run_main([SIG], send_ok=False).call_count, 1)
        self.assertEqual(self.read(self.state)["findings"], {})
        self.assertEqual(self.read(self.status)["status"], "signal")
        self.assertEqual(self.run_main([SIG]).call_count, 1)

    def test_dry_writes_nothing(self):
        self.assertEqual(self.run_main([SIG], argv=["--dry"]).call_count, 0)
        self.assertFalse(os.path.exists(self.state) or os.path.exists(self.status))

    def test_retire(self):
        self.run_main([SIG])
        with mock.patch.object(pfw, "run_checks", side_effect=AssertionError("retire reads nothing")):
            self.assertEqual(pfw.main(["--retire"]), 0)
        st = self.read(self.status)
        self.assertEqual((st["status"], st["retired_from"]), ("retired", "signal"))
        with mock.patch.object(pfw, "run_checks", side_effect=AssertionError("a retired watch reads nothing")):
            self.assertEqual(pfw.main([]), 0)              # the daily run, if the task is still there
        self.assertEqual(self.read(self.status)["status"], "retired")

    def test_quiet_day(self):
        self.assertEqual(self.run_main([]).call_count, 0)
        self.assertEqual(self.read(self.status)["status"], "watching")


if __name__ == "__main__":
    unittest.main()
