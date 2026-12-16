"""nbm_text: THE BLEND FROM NOAA (2026-12-16), the National Blend's extended
station text read straight from NOAA's archive."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import nbm_text as n

UTC = timezone.utc

# NOAA's own text (blend_nbetx.t07z / blend_nbxtx.t07z of 2026-12-16, the first
# station of each, rows cut for length): the format the parser must read
REAL_NBE = (
    " 086092  NBM  NBE GUIDANCE    12/16/2026  0700 UTC\n"
    "        THU 17| FRI 18| SAT 19| SUN 20| MON 21| TUE 22| WED 23| THU CLIMO \n"
    " UTC    00  12| 00  12| 00  12| 00  12| 00  12| 00  12| 00  12| 00       \n"
    " FHR    17  29| 41  53| 65  77| 89 101|113 125|137 149|161 173|185       \n"
    " TXN    70  66| 74  66| 73  62| 68  55| 70  62| 74  68| 78  72| 82  59 75\n"
    " TMP    68  71| 72  69| 71  64| 63  58| 67  66| 71  72| 75  75| 78\n"
    " P12     2   9| 74  39| 39  37| 21   1|  1   3| 14  25| 39  35| 35 -99-99\n"
    " Q12     0   0| 59  24|  4   0|  4   0|  0   0|  3   7| 15  13|  7\n"
    " Q24         0|     83|      4|      4|      0|     10|     28|     65\n"
    " T12     1   4| 19   6|  4   7|  2   2|  1   2|  3   8| 15  15| 16\n"
    " PSN     0   0|  0   0|  0   0|  0   0|  0   0|  0   0|  0   0|  0\n"
    " S12     0   0|  0   0|  0 -99|  0   0|  0   0|  0   0|  0   0|  0\n"
    " S24         0|      0|      0|      0|      0|      0|      0|   \n"
    "                                                                          \n")
REAL_NBX = (
    " 086092  NBM  NBX GUIDANCE    12/16/2026  0700 UTC\n"
    " THU 24 |FRI 25 |SAT 26 |SUN 27                                           \n"
    " UTC 12 |00  12 |00  12 |00                                               \n"
    " FHR 197|209 221|233 245|257                                              \n"
    " TXN  74| 82  64| 71  57| 67\n"
    " P12  33| 56  47| 39  20| 15\n"
    " Q24  19|     48|     17|   \n"
    " PSN   0|  0   0|  0   0|  0\n"
    "                                                                          \n")


def block(sid, kind, cyc, fhrs, rows, version="V4.2 "):
    """A station's block as NOAA writes it: each column right-aligned under
    its FHR; `rows` {label: [value or None]}."""
    def line(label, vals):
        return f" {label:<5}" + "".join("    " if v is None else f"{v:>4}" for v in vals)
    out = [f" {sid}    NBM {version}{kind.upper()} GUIDANCE   {cyc:%m/%d/%Y}  {cyc:%H}00 UTC",
           line("UTC", [(cyc + timedelta(hours=h)).hour for h in fhrs]),
           line("FHR", fhrs)]
    out += [line(k, v) for k, v in rows.items()]
    return "\n".join(out) + "\n" + " " * 74 + "\n"


def bulletin(kind, cyc, stations, lead=""):
    """A whole bulletin: a page mark, then each station's block. Each station
    is (sid, p12 base); NBE columns FHR 11..131, NBX 143..251."""
    fhrs = list(range(11, 132, 12)) if kind == "nbe" else list(range(143, 252, 12))
    body = "".join(block(sid, kind, cyc, fhrs, {
        "P12": [base + i for i in range(len(fhrs))],
        "PSN": [0] * len(fhrs), "S12": [-99] + [0] * (len(fhrs) - 1)})
        for sid, base in stations)
    return ("1\n" + lead + body).encode("ascii")


class FakeHTTP:
    """NOAA's archive: HEAD, a whole GET and a Range GET of the files."""

    class Resp:
        def __init__(self, status, content=b"", headers=None):
            self.status_code, self.content, self.headers = status, content, headers or {}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def iter_content(self, size):
            for i in range(0, len(self.content), size):
                yield self.content[i:i + size]

    def __init__(self):
        self.files = {}
        self.calls = []
        self.lock = threading.Lock()
        self.fail = False

    def put(self, cyc, kind, data):
        self.files[n.url_for(cyc, kind)] = data

    def head(self, url, headers=None, timeout=None):
        with self.lock:
            self.calls.append(("HEAD", url))
        if url not in self.files:
            return self.Resp(404)
        return self.Resp(200, headers={"Content-Length": str(len(self.files[url]))})

    def get(self, url, headers=None, timeout=None, stream=False):
        rng = (headers or {}).get("Range")
        with self.lock:
            self.calls.append(("RANGE" if rng else "GET", url))
        if self.fail:
            raise ConnectionError("S3 down")
        data = self.files.get(url)
        if data is None:
            return self.Resp(404)
        if rng:
            a, b = (int(x) for x in rng.split("=")[1].split("-"))
            if a >= len(data):
                return self.Resp(416)
            return self.Resp(206, data[a:b + 1])
        return self.Resp(200, data)

    def count(self, kind_):
        return sum(1 for k, _u in self.calls if k == kind_)


class TestParse(unittest.TestCase):
    def test_noaas_own_nbe_block(self):
        sid, kind, rt, rows = n.parse_block(REAL_NBE)
        self.assertEqual((sid, kind, rt), ("086092", "nbe", datetime(2026, 12, 16, 7, tzinfo=UTC)))
        self.assertEqual([r["ftime"][:13] for r in rows][:3],
                         ["2026-12-17 00", "2026-12-17 12", "2026-12-18 00"])
        self.assertEqual(len(rows), 15)                      # FHR 17 .. 185
        first, last = rows[0], rows[-1]
        self.assertEqual((first["runtime"], first["runtime_utc"], first["ftime_utc"]),
                         ("2026-12-16 07:00", "2026-12-16T07:00:00.000", "2026-12-17T00:00:00.000"))
        self.assertEqual((first["p12"], first["txn"], first["q12"], first["t12"]), (2, 70, 0, 1))
        # a 24-hour row: blank under the 00Z columns, its value under the 12Z
        self.assertEqual((first["q24"], rows[1]["q24"], rows[3]["q24"]), (None, 0, 83))
        # the CLIMO columns (P12 -99-99, TXN 59 75) have no FHR: not read
        self.assertEqual((last["ftime"], last["p12"], last["txn"]), ("2026-12-24 00:00", 35, 82))
        self.assertIsNone(last["s24"])
        # S12's -99 (missing) stays raw, as in the IEM's rows
        self.assertEqual(rows[5]["s12"], -99)
        self.assertEqual((first["model"], first["station"]), ("NBE", "086092"))

    def test_noaas_own_nbx_block(self):
        sid, kind, rt, rows = n.parse_block(REAL_NBX)
        self.assertEqual((sid, kind), ("086092", "nbx"))
        self.assertEqual([(r["ftime"], r["p12"]) for r in rows][:3],
                         [("2026-12-24 12:00", 33), ("2026-12-25 00:00", 56),
                          ("2026-12-25 12:00", 47)])
        self.assertEqual((rows[0]["q24"], rows[1]["q24"], rows[2]["q24"]), (19, None, 48))
        self.assertEqual(rows[-1]["ftime"], "2026-12-27 00:00")

    def test_headers_with_and_without_a_version_and_bad_text(self):
        cyc = datetime(2026, 12, 15, 18, tzinfo=UTC)
        for v in ("V4.2 ", ""):
            sid, kind, rt, rows = n.parse_block(block("KSEA", "nbe", cyc, [12, 24], {"P12": [5, 6]},
                                                      version=v))
            self.assertEqual((sid, kind, rt, [r["p12"] for r in rows]), ("KSEA", "nbe", cyc, [5, 6]))
        self.assertEqual(n.parse_block("not a bulletin"), (None, None, None, []))
        self.assertEqual(n.parse_block(""), (None, None, None, []))

    def test_an_all_blank_column_is_dropped(self):
        """The 13Z NBX carries columns past day 11 with no 12-hour values; a
        column with nothing at all in it is no row."""
        cyc = datetime(2026, 12, 15, 13, tzinfo=UTC)
        txt = block("KSEA", "nbx", cyc, [251, 263, 275], {"P12": [40, None, None],
                                                         "Q24": [10, 20, None]})
        rows = n.parse_block(txt)[3]
        self.assertEqual([(r["ftime"], r["p12"], r["q24"]) for r in rows],
                         [("2026-12-26 00:00", 40, 10), ("2026-12-26 12:00", None, 20)])

    def test_bad_knobs_are_the_defaults(self):
        self.assertEqual(n._env_hours("1,7,13,19"), (1, 7, 13, 19))
        self.assertEqual(n._env_hours("19, 7"), (7, 19))
        for bad in ("", "x", "1,25", ","):
            self.assertEqual(n._env_hours(bad), (1, 7, 13, 19))
        with mock.patch.dict("os.environ", {"IMM_NBM_TEXT_MAX_BPS": "fast"}):
            self.assertEqual(n._env_float("IMM_NBM_TEXT_MAX_BPS", 2e6), 2e6)

    def test_update_cycles(self):
        now = datetime(2026, 12, 16, 14, 20, tzinfo=UTC)
        self.assertEqual([c.hour for c in n.update_cycles(now, 24)], [13, 7, 1, 19])
        self.assertEqual(n.update_cycles(now, 24)[0], datetime(2026, 12, 16, 13, tzinfo=UTC))


class TestStationRows(unittest.TestCase):
    C1 = datetime(2026, 12, 15, 13, tzinfo=UTC)
    C2 = datetime(2026, 12, 16, 13, tzinfo=UTC)       # the same hour a day on
    C3 = datetime(2026, 12, 16, 19, tzinfo=UTC)
    STATIONS = [("KAAA", 10), ("KSEA", 20), ("KPBI", 30), ("KBOS", 40)]

    def setUp(self):
        n.reset()
        self.http = FakeHTTP()
        for p in (mock.patch.object(n, "MAX_BPS", 0), mock.patch.object(n, "ENABLE", True)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(n.reset)

    def put(self, cyc, stations=None, nbx_stations=None, lead=""):
        self.http.put(cyc, "nbe", bulletin("nbe", cyc, stations or self.STATIONS, lead))
        self.http.put(cyc, "nbx", bulletin("nbx", cyc, nbx_stations or stations or self.STATIONS,
                                           lead))

    def test_whole_read_first_then_by_range_and_the_rows(self):
        self.put(self.C1)
        self.put(self.C2)
        cyc, got, how = n.station_rows(["KSEA", "KDJT"], cycle=self.C1, http=self.http)
        self.assertEqual(cyc, self.C1)
        self.assertIn("whole file", how)
        self.assertEqual(self.http.count("GET"), 2)       # one whole file per bulletin
        # NBM_IDS: Kalshi's KDJT is KPBI in the bulletins
        self.assertEqual(sorted(got), ["KDJT", "KSEA"])
        rows = got["KSEA"]
        self.assertEqual(len(rows), 11 + 10)                # NBE + NBX, by ftime
        self.assertEqual([r["ftime"] for r in rows], sorted(r["ftime"] for r in rows))
        self.assertEqual((rows[0]["p12"], rows[0]["s12"], rows[11]["p12"]), (20, -99, 20))
        self.assertEqual(rows[0]["ftime"], "2026-12-16 00:00")
        self.assertEqual(got["KDJT"][0]["p12"], 30)
        # the same hour a day on, the same layout: by range, no whole file
        cyc, got, how = n.station_rows(["KSEA", "KBOS"], cycle=self.C2, http=self.http)
        self.assertEqual((how, self.http.count("GET")), ("NBE by range; NBX by range", 2))
        self.assertEqual((got["KSEA"][0]["runtime"], got["KBOS"][0]["p12"]),
                         ("2026-12-16 13:00", 40))
        # asked again: the cycle's blocks are kept, nothing read
        before = len(self.http.calls)
        self.assertEqual(n.station_rows(["KSEA"], cycle=self.C2, http=self.http)[2], "cached")
        self.assertEqual(len(self.http.calls), before + 0)

    def test_a_moved_block_is_found_in_the_window_and_another_hour_reads_whole(self):
        self.put(self.C1)
        n.station_rows(["KSEA"], cycle=self.C1, http=self.http)
        # a day on, 300 bytes ahead of each block: not at its offset, in its window
        self.put(self.C2, lead=" " * 74 + "\n" + " " * 225 + "\n")
        cyc, got, how = n.station_rows(["KSEA"], cycle=self.C2, http=self.http)
        self.assertEqual((how, self.http.count("GET")), ("NBE by window; NBX by window", 2))
        self.assertEqual(got["KSEA"][0]["runtime"], "2026-12-16 13:00")
        # another cycle hour has its own layout (and size): its first read is
        # the whole file
        self.put(self.C3, lead=" " * 500 + "\n")
        cyc, got, how = n.station_rows(["KSEA"], cycle=self.C3, http=self.http)
        self.assertIn("whole file", how)
        self.assertEqual(self.http.count("GET"), 4)

    def test_a_station_not_in_the_bulletin_is_left_out_without_a_reread(self):
        self.put(self.C1)
        self.put(self.C2)
        n.station_rows(["KSEA"], cycle=self.C1, http=self.http)
        gets = self.http.count("GET")
        cyc, got, how = n.station_rows(["KSEA", "KZZZ"], cycle=self.C2, http=self.http)
        self.assertEqual((sorted(got), self.http.count("GET")), (["KSEA"], gets))
        # with no NBE block, the NBX alone is no run
        n.reset()
        self.put(self.C1, stations=[("KAAA", 1)], nbx_stations=[("KAAA", 1), ("KSEA", 2)])
        self.assertEqual(sorted(n.station_rows(["KAAA", "KSEA"], cycle=self.C1,
                                               http=self.http)[1]), ["KAAA"])

    def test_a_block_failing_its_checks_is_not_taken(self):
        """A layout from a file of the same size but another cycle: the block
        at the offset names another cycle, so the range read is refused and
        the window and whole-file reads find the right one."""
        self.put(self.C1)
        n.station_rows(["KSEA"], cycle=self.C1, http=self.http)
        # the 13Z of the day after with the blocks swapped (same size, same offsets)
        swapped = [("KSEA", 20), ("KAAA", 10), ("KPBI", 30), ("KBOS", 40)]
        self.put(self.C2, stations=swapped)
        cyc, got, how = n.station_rows(["KSEA"], cycle=self.C2, http=self.http)
        self.assertEqual(got["KSEA"][0]["p12"], 20)
        self.assertEqual(got["KSEA"][0]["station"], "KSEA")
        self.assertNotIn("by range", how)

    def test_the_newest_posted_update_cycle_and_none(self):
        now = datetime(2026, 12, 16, 14, 20, tzinfo=UTC)
        # 13Z not posted yet (HEAD 404): the 07Z
        c07 = datetime(2026, 12, 16, 7, tzinfo=UTC)
        self.put(c07)
        cyc, got, how = n.station_rows(["KSEA"], now, http=self.http)
        self.assertEqual(cyc, c07)
        # the NBE posted, its NBX not: the cycle is not taken
        n.reset()
        self.http.put(self.C2, "nbe", bulletin("nbe", self.C2, self.STATIONS))
        self.assertEqual(n.station_rows(["KSEA"], now, http=self.http)[0], c07)
        # found once, shared CYCLE_TTL_SECS: no HEAD again inside it
        heads = self.http.count("HEAD")
        n.station_rows(["KSEA"], now, http=self.http)
        self.assertEqual(self.http.count("HEAD"), heads)
        # nothing posted in the lookback
        n.reset()
        self.http.files.clear()
        cyc, got, why = n.station_rows(["KSEA"], now, http=self.http)
        self.assertEqual((cyc, got), (None, {}))
        self.assertIn("no update cycle posted", why)
        # an asked cycle not posted
        cyc, got, why = n.station_rows(["KSEA"], cycle=self.C1, http=self.http)
        self.assertEqual((cyc, got), (None, {}))
        self.assertIn("not posted", why)

    def test_a_failed_read_raises_and_forgets_the_cycles_size(self):
        self.put(self.C1)
        self.http.fail = True
        with self.assertRaises(ConnectionError):
            n.station_rows(["KSEA"], cycle=self.C1, http=self.http)
        self.assertNotIn(self.C1.isoformat(), n._state["sizes"])
        self.http.fail = False
        self.assertIn("KSEA", n.station_rows(["KSEA"], cycle=self.C1, http=self.http)[1])

    def test_no_real_read_under_the_test_sandbox(self):
        """A test that forgets its own `http` (or a writer's NOAA hook) never
        reaches NOAA: the writers fall back to their (stubbed) IEM reads."""
        self.assertTrue(n._sandboxed())
        with self.assertRaises(RuntimeError) as cm:
            n.station_rows(["KSEA"], cycle=self.C1)
        self.assertIn("test sandbox", str(cm.exception))

    def test_off_switch(self):
        self.put(self.C1)
        with mock.patch.object(n, "ENABLE", False):
            self.assertEqual(n.station_rows(["KSEA"], cycle=self.C1, http=self.http),
                             (None, {}, "IMM_NBM_TEXT=0"))
        self.assertEqual(self.http.calls, [])


if __name__ == "__main__":
    unittest.main()
