"""imm_dashboard_serve: the tailnet door to the IMM dashboard page."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import gzip
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

import imm_dashboard_serve as S


def write_atomic(path, data: bytes):
    """What imm_dashboard.py does: tmp, then os.replace onto the page."""
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)


class SharedOpen(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "imm_dashboard.html")
        write_atomic(self.p, b"old" * 1000)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_read_releases_the_file_for_the_writer(self):
        self.assertEqual(S.read_shared(self.p), b"old" * 1000)
        write_atomic(self.p, b"new build")              # must not raise: nothing held
        self.assertEqual(S.read_shared(self.p), b"new build")

    @unittest.skipUnless(os.name == "nt", "Windows sharing rule")
    def test_plain_open_blocks_the_swap(self):
        """Why the read must be short (and why imm_dashboard.py retries its
        swap): any open reader makes the dashboard's os.replace fail."""
        with open(self.p, "rb"):
            with self.assertRaises(PermissionError):
                write_atomic(self.p, b"new build")

    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            S.read_shared(os.path.join(self.d, "nope.html"))


class Server(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "imm_dashboard.html")
        self.page = b"<!doctype html><title>IMM</title>" + b"x" * 200_000
        write_atomic(self.p, self.page)
        with open(os.path.join(self.d, "cash_samples.jsonl"), "w") as f:
            f.write('{"cash": 1}\n')
        S._log_path = os.path.join(self.d, "serve.log")
        self.srv = S.make_server(self.d, 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        S._log_path = None
        shutil.rmtree(self.d, ignore_errors=True)

    def get(self, path, headers=None, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r, body

    def test_root_redirects_to_the_page(self):
        r, _ = self.get("/")
        self.assertEqual(r.status, 302)
        self.assertEqual(r.getheader("Location"), "/imm_dashboard.html")

    def test_page_is_gzipped_and_revalidates(self):
        r, body = self.get("/imm_dashboard.html", {"Accept-Encoding": "gzip, br"})
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Encoding"), "gzip")
        self.assertEqual(r.getheader("Cache-Control"), "no-cache")
        self.assertEqual(gzip.decompress(body), self.page)
        etag = r.getheader("ETag")
        r2, body2 = self.get("/imm_dashboard.html", {"Accept-Encoding": "gzip", "If-None-Match": etag})
        self.assertEqual((r2.status, body2), (304, b""))

    def test_new_build_is_served_with_a_new_etag(self):
        r, _ = self.get("/imm_dashboard.html", {"Accept-Encoding": "gzip"})
        etag = r.getheader("ETag")
        time.sleep(0.05)
        write_atomic(self.p, b"<p>next build</p>")
        r2, body2 = self.get("/imm_dashboard.html", {"Accept-Encoding": "gzip", "If-None-Match": etag})
        self.assertEqual(r2.status, 200)
        self.assertNotEqual(r2.getheader("ETag"), etag)
        self.assertEqual(gzip.decompress(body2), b"<p>next build</p>")

    def test_plain_client_gets_plain_bytes(self):
        r, body = self.get("/imm_dashboard.html")
        self.assertEqual(r.status, 200)
        self.assertIsNone(r.getheader("Content-Encoding"))
        self.assertEqual(body, self.page)

    def test_head_has_no_body(self):
        r, body = self.get("/imm_dashboard.html", {"Accept-Encoding": "gzip"}, method="HEAD")
        self.assertEqual((r.status, body), (200, b""))

    def test_only_the_page_is_served(self):
        for path in ("/cash_samples.jsonl", "/serve.log", "/../imm_dashboard.html", "/imm_dashboard.html.tmp",
                     "/IMM_DASHBOARD.HTML", "/cache/event_titles.json"):
            r, body = self.get(path)
            self.assertEqual(r.status, 404, path)
            self.assertNotIn(b"cash", body)

    def test_query_and_fragment_are_ignored(self):
        r, _ = self.get("/imm_dashboard.html?x=1", {"Accept-Encoding": "gzip"})
        self.assertEqual(r.status, 200)

    def test_missing_page_is_503(self):
        os.remove(self.p)
        r, _ = self.get("/imm_dashboard.html")
        self.assertEqual(r.status, 503)

    def test_warm_thread_caches_a_new_build_before_any_request(self):
        S.start_warm(self.srv.pages, every=0.05)
        page = self.srv.pages["/imm_dashboard.html"].full
        deadline = time.time() + 5
        while page.gz is None and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(gzip.decompress(page.gz), self.page)
        time.sleep(0.05)
        write_atomic(self.p, b"<p>warmed build</p>")
        deadline = time.time() + 5
        while gzip.decompress(page.gz) != b"<p>warmed build</p>" and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(gzip.decompress(page.gz), b"<p>warmed build</p>")

    def test_tailnet_viewer_is_logged(self):
        self.get("/imm_dashboard.html", {"Accept-Encoding": "gzip", "Tailscale-User-Login": "viewer@example.com"})
        with open(S._log_path, encoding="utf-8") as f:
            self.assertIn("200 GET /imm_dashboard.html viewer@example.com", f.read())


class Light(Server):
    """The light copy at the plain address. The tests above run here too: with
    no light copy written, everything stays as it was."""
    BUILD = "1798328756"

    def light(self, bid=BUILD, page=b"<p>light</p>"):
        folder = os.path.join(self.d, "light", bid)
        os.makedirs(folder)
        for name, data in (("index.html.gz", page), ("mk.json.gz", b'{"w":{}}')):
            with open(os.path.join(folder, name), "wb") as f:
                f.write(gzip.compress(data))
        return folder

    def test_the_plain_address_is_the_newest_light_copy(self):
        self.light("1798328000", b"<p>older</p>")
        self.light()
        r, body = self.get("/imm_dashboard.html", {"Accept-Encoding": "gzip"})
        self.assertEqual((r.status, gzip.decompress(body)), (200, b"<p>light</p>"))
        self.assertEqual(r.getheader("Cache-Control"), "no-cache")
        same = {"If-None-Match": r.getheader("ETag")}
        self.assertEqual(self.get("/imm_dashboard.html", same)[0].status, 304)
        self.light("1798329999", b"<p>newer</p>")
        r2, body2 = self.get("/imm_dashboard.html", same)
        self.assertEqual((r2.status, body2), (200, b"<p>newer</p>"))

    def test_the_full_page_keeps_an_address(self):
        self.light()
        r, body = self.get("/imm_dashboard_full.html")
        self.assertEqual((r.status, body), (200, self.page))

    def test_a_light_copy_left_behind_gives_way_to_the_full_page(self):
        folder = self.light()
        old = os.stat(self.p).st_mtime - S.light.MAX_LAG_SECS - 5
        os.utime(os.path.join(folder, "index.html.gz"), (old, old))
        self.assertEqual(self.get("/imm_dashboard.html")[1], self.page)

    def test_the_off_file(self):
        self.light()
        self.assertEqual(self.get("/imm_dashboard.html")[1], b"<p>light</p>")
        with open(os.path.join(self.d, S.light.OFF_FILE), "w"):
            pass
        self.assertEqual(self.get("/imm_dashboard.html")[1], self.page)

    def test_a_part(self):
        self.light()
        path = f"/imm_dashboard/{self.BUILD}/mk.json"
        r, body = self.get(path, {"Accept-Encoding": "gzip"})
        self.assertEqual((r.status, r.getheader("Content-Encoding"), gzip.decompress(body)), (200, "gzip", b'{"w":{}}'))
        self.assertIn("application/json", r.getheader("Content-Type"))
        self.assertIn("private", r.getheader("Cache-Control"))
        self.assertEqual(self.get(path)[1], b'{"w":{}}')

    def test_the_pages_program(self):
        self.light()
        with open(os.path.join(self.d, "light", "app-0123456789ab.js.gz"), "wb") as f:
            f.write(gzip.compress(b"start();"))
        path = "/imm_dashboard/app-0123456789ab.js"
        r, body = self.get(path, {"Accept-Encoding": "gzip"})
        self.assertEqual((r.status, gzip.decompress(body)), (200, b"start();"))
        self.assertIn("text/javascript", r.getheader("Content-Type"))
        self.assertEqual(r.getheader("Cache-Control"), "private, max-age=31536000, immutable")
        self.assertEqual(self.get("/imm_dashboard.html")[1], b"<p>light</p>")        # the program is no build
        for bad in ("/imm_dashboard/app-0123456789ac.js", "/imm_dashboard/app-0123456789ab.js.gz", "/imm_dashboard/app-..js"):
            self.assertEqual(self.get(bad)[0].status, 404, bad)

    def test_how_long_it_took_is_one_line_in_the_log(self):
        r, body = self.get("/imm_dashboard/seen?build=1798328756&got=900&first=1500&all=0&left=2&note=hi&fail=x%0Ay&off=-1",
                           {"Tailscale-User-Login": "viewer@example.com"})
        self.assertEqual((r.status, body), (204, b""))
        with open(S._log_path, encoding="utf-8") as f:
            line = f.read().splitlines()[-1]
        self.assertTrue(line.endswith("seen viewer@example.com build=1798328756 got=900 first=1500 all=0 left=2"), line)
        # since 2026-12-28: when the first screen and its alerts were right, and whether the page was folded
        self.get("/imm_dashboard/seen?build=1&got=2&first=3&fam=4&ready=5&all=6&now=7&fail=0&off=0&left=0&fold=1&kbps=9")
        with open(S._log_path, encoding="utf-8") as f:
            line = f.read().splitlines()[-1]
        self.assertTrue(line.endswith("build=1 got=2 first=3 fam=4 ready=5 all=6 now=7 fail=0 off=0 left=0 fold=1"), line)

    def test_nothing_else_in_the_folder(self):
        self.light()
        b = self.BUILD
        for path in (f"/imm_dashboard/{b}/cold.json", "/imm_dashboard/1798000000/mk.json",
                     f"/imm_dashboard/{b}/index.html.gz", f"/imm_dashboard/{b}/mk.json.gz",
                     f"/imm_dashboard/{b}/../mk.json", f"/imm_dashboard/{b}/..%2fmk.json",
                     f"/imm_dashboard/{b}.tmp/mk.json", f"/light/{b}/mk.json", "/imm_dashboard/", "/light/"):
            self.assertEqual(self.get(path)[0].status, 404, path)


class MakeLight(unittest.TestCase):
    """The server hands each new full page to imm_dashboard_light, once."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "imm_dashboard.html")
        write_atomic(self.p, b"one")
        self.m = S.Maker(self.d, self.p)
        self.logged = []
        patch = mock.patch.object(S, "log", self.logged.append)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.d, True)

    def ran(self, rc=0, out="light copy 1: done"):
        return mock.patch.object(S.subprocess, "run", return_value=mock.Mock(returncode=rc, stdout=out))

    def test_once_a_page(self):
        with self.ran() as run:
            self.m.run()
            self.m.run()
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args[0][0][1:], [os.path.join(S.HERE, "imm_dashboard_light.py"), self.p])
            now = os.stat(self.p).st_mtime + 600
            os.utime(self.p, (now, now))
            self.m.run()
            self.assertEqual(run.call_count, 2)
        self.assertEqual(self.logged, ["light copy 1: done"] * 2)

    def test_a_failure_is_logged_and_waits_for_the_next_page(self):
        with self.ran(1, "Traceback: boom") as run:
            self.m.run()
            self.m.run()
            self.assertEqual(run.call_count, 1)
        self.assertIn("boom", self.logged[0])

    def test_not_when_off_or_already_written(self):
        off = os.path.join(self.d, S.light.OFF_FILE)
        write_atomic(off, b"")
        with self.ran() as run:
            self.m.run()
            os.remove(off)
            folder = os.path.join(self.d, "light", "1798328756")
            os.makedirs(folder)
            write_atomic(os.path.join(folder, "index.html.gz"), b"x")
            self.m.run()
            self.assertEqual(run.call_count, 0)

    def test_for_real(self):
        import imm_dashboard
        page = imm_dashboard.render({"generated": 1798328756.2, "markets": {}, "events": {}, "days": {}})
        write_atomic(self.p, page.encode("utf-8"))
        self.m.run()
        self.assertIn("light copy 1798328756", self.logged[-1])
        self.assertEqual(S.light.current(self.d, self.p), "1798328756")


class LiveStrip(unittest.TestCase):
    """Jack 2026-12-28: "Do all" -- between two builds the page asks for the
    newest build's id (a page that is not on it reloads itself) and the bot's
    own latest cycle. No Kalshi read; only the strip's fields leave the box."""
    BUILD = "1798328756"
    STATUS = {"mode": "LIVE", "updated_at": "2026-12-28T15:00:30Z", "pnl_today": -70.11, "halted_until": 0.0,
              "errors_today": 2, "low_risk": {"on": False}, "reward_paid_lifetime": 1.0, "inventory_contracts": 9,
              "markets_line": "2079/2287 mkts quoted (3385 quotes), est $1,336.49/day"}

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.status = os.path.join(self.root, "incentive-mm")            # the bot's folder: the one above the dashboard's
        self.d = os.path.join(self.status, "dashboard")
        os.makedirs(self.d)
        self.page = os.path.join(self.d, "imm_dashboard.html")
        write_atomic(self.page, b"<p>full</p>")
        S._log_path = os.path.join(self.d, "serve.log")
        self.srv = S.make_server(self.d, 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.stop)

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        S._log_path = None
        shutil.rmtree(self.root, ignore_errors=True)

    def get(self, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r, body

    def write_status(self, text=None):
        with open(os.path.join(self.status, S.STATUS_FILE), "w", encoding="utf-8") as f:
            f.write(json.dumps(self.STATUS) if text is None else text)

    def light(self):
        folder = os.path.join(self.d, "light", self.BUILD)
        os.makedirs(folder)
        with open(os.path.join(folder, "index.html.gz"), "wb") as f:
            f.write(gzip.compress(b"<p>light</p>"))

    def log_lines(self):
        if not os.path.exists(S._log_path):
            return []
        with open(S._log_path, encoding="utf-8") as f:
            return f.read().splitlines()

    def test_the_build_to_be_on_and_the_bots_latest_cycle(self):
        self.write_status()
        self.light()
        r, body = self.get(S.LIVE, {"Tailscale-User-Login": "viewer@example.com"})
        got = json.loads(body)
        self.assertEqual((r.status, r.getheader("Cache-Control")), (200, "no-store"))
        self.assertEqual({k: v for k, v in got.items() if k != "now"},
                         {"build": self.BUILD, "at": 1798470030, "mode": "LIVE", "quoted": 2079, "of": 2287, "est": 1336.49,
                          "pnl": -70.11, "halted": 0.0, "errors": 2, "low_risk": False, "halt_file": False})
        self.assertFalse([ln for ln in self.log_lines() if "live.json" in ln])     # once a minute a page: no log line each

    def test_a_halt_file_low_risk_mode_and_a_line_it_cannot_read(self):
        self.STATUS = dict(self.STATUS, low_risk={"on": True}, halted_until=1798480000.0, markets_line="starting",
                           pnl_today="n/a", errors_today=None)
        self.write_status()
        open(os.path.join(self.status, "HALT"), "w").close()
        got = S.live_state(self.d, self.page, now=5.4)
        self.assertEqual(got, {"now": 5, "build": "", "at": 1798470030, "mode": "LIVE", "quoted": None, "of": None, "est": None,
                               "pnl": None, "halted": 1798480000.0, "errors": None, "low_risk": True, "halt_file": True})

    def test_the_account_is_the_risk_daemons_newest_reading(self):
        """Jack 2026-12-28: "1-5", to "the strip has no account figure between builds"."""
        self.write_status()
        now = 1798470060.0
        self.assertNotIn("acct", S.live_state(self.d, self.page, now=now))           # no risk daemon log: the strip as before
        risk = os.path.join(self.root, "risk")
        os.makedirs(risk)
        line = {"t": now - 20, "limits": {
            "1_account_drop": {"value": 40.5, "state": "ok", "account_usd": 1000.0, "cash_usd": 100.0, "positions_usd": 900.0,
                               "roll": "2026-12-28"},
            "2_resting_ratio": {"warn": 28.0, "trip": 34.0, "value": 11.5, "resting_usd": 11500.0, "account_usd": 1000.0,
                                "state": "ok"}}}
        with open(os.path.join(risk, "shadow_2026-12-28.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
        got = S.live_state(self.d, self.page, now=now)
        self.assertEqual(got["acct"], {"at": round(now - 20), "usd": 1000.0, "chg": -40.5, "x": 11.5, "warn": 28.0})
        self.assertEqual(got["pnl"], -70.11)                                         # the rest of the strip is untouched
        self.assertNotIn("acct", S.live_state(self.d, self.page, now=now + 3600))    # a daemon that stopped: no stale figure
        with mock.patch.object(S.imm_dash_cards, "limits_card", side_effect=OSError("locked")):
            self.assertNotIn("acct", S.live_state(self.d, self.page, now=now))       # never a failed strip
        del line["limits"]["1_account_drop"]
        with open(os.path.join(risk, "shadow_2026-12-28.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
        self.assertNotIn("acct", S.live_state(self.d, self.page, now=now))

    def test_no_status_file_or_half_of_one_still_names_the_build(self):
        self.light()
        self.assertEqual(S.live_state(self.d, self.page, now=7), {"now": 7, "build": self.BUILD})
        for text in ("[1, 2", "[1, 2]", ""):
            self.write_status(text)
            self.assertEqual(S.live_state(self.d, self.page, now=7), {"now": 7, "build": self.BUILD}, text)

    def test_one_read_of_the_status_file_answers_for_a_few_seconds(self):
        live = S.Live(self.d, self.page)
        with mock.patch.object(S, "live_state", return_value={"n": 1}) as read:
            self.assertEqual((live.get(), live.get(), live.get()), (b'{"n":1}',) * 3)
            self.assertEqual(read.call_count, 1)
            live.at -= S.LIVE_TTL + 1
            live.get()
            self.assertEqual(read.call_count, 2)

    def test_a_section_opened_is_one_line_in_the_log(self):
        who = {"Tailscale-User-Login": "viewer@example.com"}
        self.assertEqual(self.get("/imm_dashboard/open?s=health", who)[0].status, 204)
        self.assertTrue(self.log_lines()[-1].endswith("open viewer@example.com health"))
        n = len(self.log_lines())
        for bad in ("s=health&x=1", "s=Health", "s=a", "", "s=" + "a" * 13, "s=he%0Alth", "t=health"):
            r, body = self.get("/imm_dashboard/open?" + bad, who)
            self.assertEqual((r.status, body), (204, b""), bad)
        self.assertEqual(len(self.log_lines()), n)       # nothing but a section's name is ever written


class Polymarket(unittest.TestCase):
    """Jack 2026-12-29: "Build an IMM dashboard for Polymarket ... have it on Tailscale too"."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.d = os.path.join(self.root, "kalshi")
        self.pm = os.path.join(self.root, "fair-test")
        for d in (self.d, os.path.join(self.pm, "dashboard"), os.path.join(self.pm, "live")):
            os.makedirs(d)
        write_atomic(os.path.join(self.d, "imm_dashboard.html"), b"<p>kalshi</p>")
        self.page = os.path.join(self.pm, "dashboard", "pm_dashboard.html")
        with open(os.path.join(self.pm, "live", "status.json"), "w") as f:
            json.dump({"mode": "live", "last_pass": 1000.0, "day_pnl": -1.5, "account": {"balance": 9876.5}}, f)
        S._log_path = os.path.join(self.d, "serve.log")
        self.srv = S.make_server(self.d, 0, pm_page=self.page)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.stop)

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        S._log_path = None
        shutil.rmtree(self.root, ignore_errors=True)

    get = LiveStrip.get

    def test_its_page_has_an_address_and_the_kalshi_page_keeps_its_own(self):
        self.assertEqual(self.get(S.PM_ROUTE)[0].status, 503)         # not built yet
        write_atomic(self.page, b"<p>polymarket</p>")
        self.assertEqual(self.get(S.PM_ROUTE)[1], b"<p>polymarket</p>")
        self.assertEqual(self.get(S.DEFAULT)[1], b"<p>kalshi</p>")

    def test_its_strip(self):
        r, body = self.get(S.PM_LIVE)
        got = json.loads(body)
        self.assertEqual((r.status, got["mode"], got["at"], got["pnl"], got["built"]), (200, "live", 1000.0, -1.5, None))
        self.assertNotIn(b"9876", body)

    def test_a_fault_in_it_is_its_own(self):
        import pm_dashboard
        with mock.patch.object(pm_dashboard, "live_strip", side_effect=KeyError("x")):
            r, body = self.get(S.PM_LIVE)
        self.assertEqual((r.status, body), (200, b"{}"))
        self.assertEqual(json.loads(self.get(S.LIVE)[1])["build"], "")

    def test_nothing_else_of_its_folder(self):
        for path in ("/status.json", "/live/status.json", "/pm_dashboard/status.json", "/pm_dashboard/../live/status.json", "/test.json"):
            self.assertEqual(self.get(path)[0].status, 404, path)


if __name__ == "__main__":
    unittest.main()
