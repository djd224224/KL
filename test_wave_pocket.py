"""wave_pocket tab names, and wave_pocket_publish's outcome (Jack 2026-12-26:
"Yes", to "Should I make the same fix in the Wave Pocket's publish script?"),
and the build (Jack 2026-12-26: "Yes", to "Should I fix the build? It would take
the layout from any wave dashboard that's running, and trim the data until it
fits the limit."). No network, no Claude run."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import ast
import base64
import contextlib
import gzip
import io
import json
import os
import random
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_pocket_publish
import wave_pocket as wp
import wave_pocket_publish as pub

NOW = datetime(2026, 11, 11, 17, 30, tzinfo=timezone.utc)          # 12:30 PM ET 11/11
DASHES = [("w2028", 8773, "2028 election wave", None), ("pol1106", 8771, "Political wave 11/06", None),
          ("e1104", 8774, "11/04 election wave", None),
          ("w1109-control", 8777, "w1109-control", "2026-11-09T14:08:09Z"),
          ("w1111-elec2028", 8778, "w1111-elec2028", "2026-11-11T12:13:09Z"),
          ("w1111-w28", 8779, "w1111-w28", "2026-11-11T13:31:38Z"),
          ("w1111-pol", 8780, "w1111-pol", "2026-11-11T13:31:39Z"),
          ("w1111-statenom", 8781, "w1111-statenom", "2026-11-11T16:08:15Z")]


class TabNames(unittest.TestCase):
    def test_todays_two_waves_lead_and_say_so(self):
        """Jack 2026-11-11: "Name them clearly in wave pocket. I can't tell which are the 2
        waves from today" """
        got = wp.name_dashboards(DASHES, NOW)
        self.assertEqual([t for _i, _p, t, _a in got], [
            "Today #1 · 2028 primaries",
            "Today #2 · Senate/Gov nominees + state races",
            "11/09 · 2030 Senate & House control",
            "Relight group · old 2028 House races",
            "Relight group · 11/06 politics",
            "Since 11/06 · every 2028 market",
            "Since 11/06 · politics",
            "Since 11/06 · 11/04 wave + other listed"])
        about = {i: a for i, _p, _t, a in got}
        self.assertTrue(about["w1111-statenom"].endswith("(w1111-statenom, :8781)"))
        self.assertIn("INCLUDES today's 2028 primaries", about["w2028"])
        # the next day the same waves carry their date, not "Today"
        nxt = wp.name_dashboards(DASHES, datetime(2026, 11, 12, 17, 0, tzinfo=timezone.utc))
        self.assertEqual(nxt[0][2], "11/11 · Senate/Gov nominees + state races")   # newest first
        self.assertEqual(nxt[1][2], "11/11 · 2028 primaries")

    def test_an_unnamed_new_wave(self):
        got = wp.name_dashboards(DASHES + [("w1111-foo", 8782, "Foo things", "2026-11-11T17:00:00Z")], NOW)
        self.assertEqual(got[2][2], "Today #3 · Foo things")
        self.assertEqual(got[2][3], "(w1111-foo, :8782)")


def dashboard_page():
    """The page the dashboards serve, out of imm_pvd_watch.py's source (importing it loads the bot)."""
    with open(os.path.join(wp.HERE, "imm_pvd_watch.py"), encoding="utf-8") as f:
        return next(n.value.value for n in ast.parse(f.read()).body
                    if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "PAGE")


STANDARD = dashboard_page()
CRYPTO = STANDARD.replace("Post-vote dead books", "Crypto after economic events").replace("Dead books vs live books", "By coin")


def data(n_rows, n_pos, n_series, seed):
    """A dashboard's /data, its numbers random so that gzip cannot make it small."""
    r = random.Random(seed)
    rows = [{"t": f"KX{r.getrandbits(60):X}", "est": round(r.random() * 9, 4), "trade": round(r.random() * 9 - 5, 4),
             "pos": 0} for _ in range(n_rows)]
    for x in r.sample(rows, n_pos):       # the positions are the smallest markets
        x.update(pos=r.randint(1, 99), est=0.0, trade=0.0)
    return {"err": "", "next": 5, "data": {
        "now": "2026-12-26T11:53:00+00:00", "totals": {"net": 1.5, "listed": n_rows}, "rows": rows,
        "series": [[i, round(r.random() * 1e4, 2)] for i in range(n_series)],
        "fill_series": {"t0": 0, "step": 300.0, "bid": [1.0] * n_series, "ask": [2.0] * n_series}}}


def unpack(e):
    return json.loads(gzip.decompress(base64.b64decode(e["z"])))["data"]


class Build(unittest.TestCase):
    def run_wp(self, served, fn, cap=wp.CAP):
        """fn(folder) with these ports answering, {port: (page, /data)}; the rest refuse."""
        def fetch(url, timeout=20):
            port, path = url.split(":")[2].split("/", 1)
            if int(port) not in served:
                raise ConnectionRefusedError(port)
            page, j = served[int(port)]
            return json.dumps(j).encode() if path == "data" else page.encode("utf-8")
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(wp, "OUT", os.path.join(d, "wave_pocket.json")), \
                mock.patch.object(wp, "REG", os.path.join(d, "waves.json")), \
                mock.patch.object(wp, "CAP", cap), mock.patch.object(wp, "fetch", fetch):
            with open(wp.REG, "w", encoding="utf-8") as f:
                json.dump({"waves": {f"w{p}": {"port": p, "added": "2026-12-01T00:00:00Z"} for p in range(8778, 8784)}}, f)
            return fn(d)

    def test_it_trims_until_it_fits(self):
        # five dashboards' long charts alone take 25 rounds: 12 were not enough on 12/26
        served = {p: (STANDARD, data(900 if p < 8780 else 60, 40, 2000, p)) for p in range(8778, 8783)}

        def go(d):
            _out, n = wp.build()
            with open(wp.OUT, encoding="utf-8") as f:
                return n, f.read()
        n, txt = self.run_wp(served, go, cap=40_000)
        self.assertEqual(n, len(txt))
        self.assertLessEqual(n, 40_000)
        cut = 0
        for e in json.loads(txt)["dashes"]:
            if e["port"] not in served:
                self.assertFalse(e["ok"])
                continue
            was, d = served[e["port"]][1]["data"], unpack(e)
            self.assertEqual(e["totals"], was["totals"])
            held = lambda rows: {r["t"] for r in rows if r["pos"]}
            self.assertEqual(held(d["rows"]), held(was["rows"]))       # every position kept
            self.assertEqual((sum(d["fill_series"]["bid"]), sum(d["fill_series"]["ask"])), (2000.0, 4000.0))
            self.assertIn(wp.CHARTS_NOTE, e["note"])
            if len(d["rows"]) < len(was["rows"]):
                cut += 1
                self.assertIn(f"the {len(d['rows']):,} biggest of {len(was['rows']):,}; every market with a position", e["note"])
            else:
                self.assertNotIn("Markets table", e["note"])
        self.assertGreater(cut, 0)

    def test_a_build_under_the_limit_is_left_alone(self):
        out, _n = self.run_wp({8778: (STANDARD, data(300, 5, 500, 1))}, lambda d: wp.build())
        e = next(e for e in out["dashes"] if e["port"] == 8778)
        d = unpack(e)
        self.assertEqual((len(d["rows"]), len(d["series"])), (300, 500))
        self.assertEqual(e["note"], "(w8778, :8778)")

    def test_positions_alone_over_the_limit_fail_out_loud(self):
        def go(d):
            with self.assertRaisesRegex(SystemExit, "nothing left to trim"):
                wp.build()
            return os.path.exists(wp.OUT)
        self.assertFalse(self.run_wp({8778: (STANDARD, data(400, 400, 100, 1))}, go, cap=5_000))

    def page(self, served):
        def go(d):
            wp.build()
            out = os.path.join(d, "page.html")
            wp.page(out)
            with open(out, encoding="utf-8") as f:
                return f.read()
        return self.run_wp(served, go)

    def test_the_layout_comes_from_any_running_dashboard(self):
        j = data(5, 1, 10, 1)
        got = self.page({8782: (STANDARD, j)})       # :8774, the only one it used to ask, is off
        self.assertIn('<h1 id="title">Wave Pocket</h1>', got)
        self.assertIn("Dead books vs live books", got)
        self.assertNotIn("fetch('/data'", got)
        self.assertIn('id="wp-seed">{"v":1,', got)
        # the crypto events page's own headings only when nothing else runs
        self.assertIn("Dead books vs live books", self.page({8778: (CRYPTO, j), 8779: (STANDARD, j)}))
        self.assertIn("Dead books vs live books", self.page({8778: (STANDARD, j), 8779: (CRYPTO, j)}))
        got = self.page({8783: (CRYPTO, j)})
        self.assertIn("By coin", got)
        self.assertIn('<h1 id="title">Wave Pocket</h1>', got)
        with self.assertRaisesRegex(SystemExit, "no wave dashboard is answering"):
            self.page({})


class PublishOutcome(unittest.TestCase):
    def run_main(self, text, err, reply, url=pub.URL, rc=0):
        """main()'s exit code and its log line, for a run whose one publish came back with text."""
        evs = [{"type": "assistant", "message": {"content": [
                   {"type": "tool_use", "id": "a", "name": "Artifact", "input": {"action": "publish", "url": url}}]}},
               {"type": "user", "message": {"content": [
                   {"type": "tool_result", "tool_use_id": "a", "is_error": err, "content": text}]}},
               {"type": "result", "result": reply, "total_cost_usd": 0.188}]
        done = subprocess.CompletedProcess([], rc, "\n".join(json.dumps(e) for e in evs) if text else "", "")
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(pub, "LOG_FILE", os.path.join(d, "p.log")), mock.patch.object(pub, "OUT_DIR", d), \
                mock.patch.object(pub, "TOKEN_FILE", os.path.join(d, "none.txt")), \
                mock.patch.object(pub, "build", return_value="wave pocket built"), \
                mock.patch.object(pub.subprocess, "run", return_value=done) as run:
            code = pub.main([])
            cmd = run.call_args[0][0]
            self.assertEqual(cmd[cmd.index("--output-format") + 1:][:2], ["stream-json", "--verbose"])
            with open(pub.LOG_FILE, encoding="utf-8") as f:
                return code, f.read()

    def test_a_refused_publish_is_a_failure(self):
        for reply in ("UNCHANGED", "PUBLISHED"):
            code, line = self.run_main("Publish refused: nothing was merged or published", True, reply)
            self.assertEqual(code, 1)
            self.assertIn("FAILED: wave pocket built -> REFUSED: Publish refused: nothing was merged", line)

    def test_an_accepted_publish_of_this_page(self):
        code, line = self.run_main(f"Published C:/d/wave_pocket_page.html at {pub.URL} (Version 9)", None, "?")
        self.assertEqual(code, 0)
        self.assertIn(" ok: wave pocket built -> PUBLISHED version 9 (", line)
        # the IMM Pocket's page is not this page
        self.assertNotEqual(pub.URL, imm_pocket_publish.URL)
        code, line = self.run_main(f"Published C:/d/x.html at {imm_pocket_publish.URL} (Version 9)", None, "PUBLISHED")
        self.assertEqual(code, 1)
        self.assertIn("FAILED", line)

    def test_a_run_that_printed_nothing(self):
        code, line = self.run_main("", None, "", rc=1)
        self.assertEqual(code, 1)
        self.assertIn("(no reply) exit 1: non-JSON output", line)


if __name__ == "__main__":
    unittest.main()
