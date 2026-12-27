"""imm_dashboard_serve: the tailnet door to the IMM dashboard page."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import gzip
import http.client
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


if __name__ == "__main__":
    unittest.main()
