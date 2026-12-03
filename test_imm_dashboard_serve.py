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
        page = self.srv.pages["/imm_dashboard.html"]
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


if __name__ == "__main__":
    unittest.main()
