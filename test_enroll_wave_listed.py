"""The new-series pass enrolls a Kalshi Elections series even when a wave list
admitted its markets first (2026-11-11, w1111-statenom: KXSENATENOM, KXGOVNOM and
7 state-race series were listed by the 24/7 wave check before the family watch
saw them, so `_allowed` skipped them and 231 listed long shots sat behind the
bot's entry screen). No network, and every file the pass writes goes to a temp
dir: STATUS_DIR and the import-time file paths are pointed there first."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm
imm_test_sandbox.install(imm)
import imm_earnings_overrides as ieo

FAR = datetime.now(timezone.utc) + timedelta(days=30)
PAST = datetime.now(timezone.utc) - timedelta(hours=1)


class WaveListedElectionsEnroll(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="enroll-wave-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for obj, name, val in (
                (imm, "STATUS_DIR", self.tmp),
                (imm, "EXTRA_ALLOW_FILE", os.path.join(self.tmp, "extra_allow_series.json")),
                (imm, "FINECON_EXTRA_FILE", os.path.join(self.tmp, "finecon_extra_series.json")),
                (imm, "ALLOWLIST_ONLY", True),
                (imm, "PVD_ENABLE", True)):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        if hasattr(ieo, "EXTRA_ALLOW_FILE"):
            p = mock.patch.object(ieo, "EXTRA_ALLOW_FILE", os.path.join(self.tmp, "extra_allow_series.json"))
            p.start()
            self.addCleanup(p.stop)
        # nothing below may touch the live run-logs
        self.assertTrue(imm.election_extra_path().startswith(self.tmp))
        saved = set(imm.ELECTION_EXTRA_SERIES)
        self.addCleanup(lambda: (imm.ELECTION_EXTRA_SERIES.clear(), imm.ELECTION_EXTRA_SERIES.update(saved),
                                 imm._election_extra_state.update(mtime=0.0)))
        imm._election_extra_state["mtime"] = 0.0
        self.listed = {
            "KXSTATERACEZZ-28XX-ABC": {"stop": FAR},          # Elections, list only
            "KXLISTEDPOLZZ-28-ABC": {"stop": FAR},            # Politics, list only
            "KXSERBIAELECTIONCALL-26NOV01-26OCT15": {"stop": FAR},   # an Elections carve-out
            "KXGONESTATEZZ-28XX-ABC": {"stop": PAST},         # its list stop has passed
        }
        p = mock.patch.dict(imm.PVD_MARKETS, self.listed)
        p.start()
        self.addCleanup(p.stop)
        # the info-risk gate's own reads (every programmed series' terms, when
        # due) are tested on their own below; the other tests count the enroller's
        self.gate_sweep = mock.patch.object(ieo.imm_info_risk, "run_sweep",
                                            lambda *a, **k: ({}, [], []))
        self.gate_sweep.start()
        self.addCleanup(self.gate_sweep.stop)
        # the gate's memory: every test starts with none, and what the bot
        # module held before is put back after
        gate = (dict(imm.INFO_RISK_HELD), set(imm.INFO_RISK_KEEP), imm._info_risk_state["mtimes"],
                imm._info_risk_state.get("unarmed"))

        def restore():
            imm.INFO_RISK_HELD.clear()
            imm.INFO_RISK_HELD.update(gate[0])
            imm.INFO_RISK_KEEP.clear()
            imm.INFO_RISK_KEEP.update(gate[1])
            imm._info_risk_state["mtimes"] = gate[2]
            imm._info_risk_state["unarmed"] = gate[3]
        self.addCleanup(restore)
        imm.INFO_RISK_HELD.clear()
        imm.INFO_RISK_KEEP.clear()
        imm._info_risk_state["mtimes"] = (None, None)

    def client(self, reads):
        cats = {"KXSTATERACEZZ": "Elections", "KXLISTEDPOLZZ": "Politics",
                "KXSERBIAELECTIONCALL": "Elections", "KXFOOELECTIONZZ": "Elections",
                "KXGONESTATEZZ": "Elections"}
        tickers = list(self.listed) + ["KXFOOELECTIONZZ-26DEC06-A"]

        class _Client:
            def get(self, path, params=None):
                if path == "/incentive_programs":
                    return {"incentive_programs": [{"market_ticker": t} for t in tickers]}
                if path.startswith("/series/"):
                    reads.append(path[8:])
                    return {"series": {"category": cats.get(path[8:], "")}}
                raise AssertionError(path)
        return _Client()

    def test_the_list_only_test(self):
        self.assertTrue(ieo.allowed_by_wave_list_only("KXSTATERACEZZ-28XX-ABC"))
        self.assertTrue(imm.PVD_ENABLE)                               # switched back
        self.assertFalse(ieo.allowed_by_wave_list_only("KXGONESTATEZZ-28XX-ABC"))   # stop passed
        self.assertFalse(ieo.allowed_by_wave_list_only("KXUNLISTEDZZ-28-A"))       # not listed
        # listed AND a family member: covered by the family, not the list alone
        with mock.patch.dict(imm.PVD_MARKETS, {"KXDENVERMAYOR-27-ABC": {"stop": FAR}}):
            self.assertTrue(imm.IncentiveMarketMaker._allowed("KXDENVERMAYOR-27-ABC"))
            self.assertFalse(ieo.allowed_by_wave_list_only("KXDENVERMAYOR-27-ABC"))

    def test_a_listed_elections_series_joins_the_family(self):
        reads = []
        with mock.patch.object(ieo, "log", lambda *a, **k: None):
            enrolled, review = ieo.enroll_new_series(self.client(reads), dry=False)
        got = {s: why for s, why, _x in enrolled}
        self.assertEqual(got.get("KXSTATERACEZZ"), ieo.ELECTION_LISTED_ENROLL_WHY)
        self.assertEqual(got.get("KXFOOELECTIONZZ"), ieo.ELECTION_ENROLL_WHY)   # the old path, unchanged
        self.assertEqual(got.get("KXGONESTATEZZ"), ieo.ELECTION_ENROLL_WHY)     # off the list: the old path
        self.assertNotIn("KXLISTEDPOLZZ", got)                  # another category: left as it was
        self.assertNotIn("KXSERBIAELECTIONCALL", got)           # carve-outs never join
        rev = {s for s, _w, _x in review}
        self.assertNotIn("KXLISTEDPOLZZ", rev)                  # ...and no review row for it
        self.assertNotIn("KXSTATERACEZZ", rev)
        self.assertNotIn("KXSERBIAELECTIONCALL", reads)         # excluded before any read
        with open(imm.election_extra_path(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["series"],
                             ["KXFOOELECTIONZZ", "KXGONESTATEZZ", "KXSTATERACEZZ"])
        self.assertFalse(os.path.exists(imm.EXTRA_ALLOW_FILE))
        # the bot reads it as a member; the next run neither re-reads nor re-enrolls it
        imm.load_election_extra_series()
        self.assertTrue(imm.election_series("KXSTATERACEZZ"))
        self.assertFalse(ieo.allowed_by_wave_list_only("KXSTATERACEZZ-28XX-ABC"))
        reads2 = []
        with mock.patch.object(ieo, "log", lambda *a, **k: None):
            enrolled2, _ = ieo.enroll_new_series(self.client(reads2), dry=False)
        self.assertEqual(enrolled2, [])
        self.assertEqual(reads2, ["KXLISTEDPOLZZ"])             # the one list-only series left

    def test_endorsements_are_never_enrolled(self):
        # Jack 2026-11-26: "endorsements ... should not quote as part of
        # politics": by name (skipped before any read) or by Kalshi title
        cats = {"KXZZCOLLINSPICK": ("Elections", "Will Trump endorse Mike Collins?"),
                "KXZZPOLPICK": ("Politics", "Who will Obama endorse before the midterms?"),
                "KXFOOELECTIONZZ": ("Elections", "Who will win the Foo election?")}
        tickers = ["KXZZENDORSEMACRON-27APR18-A", "KXZZCOLLINSPICK-26-YES",
                   "KXZZPOLPICK-26-A", "KXFOOELECTIONZZ-26DEC06-A"]
        reads = []

        class _Client:
            def get(self, path, params=None):
                if path == "/incentive_programs":
                    return {"incentive_programs": [{"market_ticker": t} for t in tickers]}
                if path.startswith("/series/"):
                    reads.append(path[8:])
                    c, ttl = cats.get(path[8:], ("", ""))
                    return {"series": {"category": c, "title": ttl}}
                raise AssertionError(path)
        self.assertEqual(ieo.classify_series("KXZZENDORSEMACRON", tickers[0])[0], "skip")
        logs = []
        with mock.patch.dict(imm.PVD_MARKETS, {}, clear=True), \
                mock.patch.object(ieo, "log", lambda m, *a, **k: logs.append(m)):
            enrolled, review = ieo.enroll_new_series(_Client(), dry=False)
        got = {s for s, _w, _x in enrolled}
        self.assertEqual(got, {"KXFOOELECTIONZZ"})               # an ordinary election still joins
        rev = {s for s, _w, _x in review}
        for s in ("KXZZENDORSEMACRON", "KXZZCOLLINSPICK", "KXZZPOLPICK"):
            self.assertNotIn(s, rev)
        self.assertNotIn("KXZZENDORSEMACRON", reads)             # by name: no read at all
        with open(imm.election_extra_path(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["series"], ["KXFOOELECTIONZZ"])
        self.assertTrue(any("KXZZCOLLINSPICK" in m and "endorsement" in m for m in logs))

    def test_a_family_file_that_will_not_write_stops_only_its_own_joins(self):
        # 2026-12-05 ("Make the 6:45 enroller survive one failed step"): a family
        # file cut short by a hand edit read as empty and was written over with
        # this run's few series (election_extra_series.json held 413), and the
        # first join to raise ended the pass with the families after it unwritten
        broken = '{"series": ["KXKEEPME", "KXKEEPME2"'
        with open(imm.election_extra_path(), "w", encoding="utf-8") as f:
            f.write(broken)
        tickers = ["KXFOOELECTIONZZ-26DEC06-A", "KXZZENROLLME-26DEC06-A"]

        class _Client:
            def get(self, path, params=None):
                if path == "/incentive_programs":
                    return {"incentive_programs": [{"market_ticker": t} for t in tickers]}
                if path.startswith("/series/"):
                    return {"series": {"category": "Elections" if "ELECTION" in path else ""}}
                raise AssertionError(path)
        real = ieo.classify_series
        logs, failed = [], []
        with mock.patch.dict(imm.PVD_MARKETS, {}, clear=True), \
                mock.patch.object(ieo, "classify_series",
                                  lambda s, t: (("enroll", "a test family") if s == "KXZZENROLLME"
                                                else real(s, t))), \
                mock.patch.object(ieo, "log", lambda m, *a, **k: logs.append(m)):
            enrolled, review = ieo.enroll_new_series(_Client(), dry=False, join_failed=failed)
        self.assertEqual([s for s, _w, _x in enrolled], ["KXZZENROLLME"])
        with open(imm.election_extra_path(), encoding="utf-8") as f:
            self.assertEqual(f.read(), broken)                      # left as it was
        with open(imm.EXTRA_ALLOW_FILE, encoding="utf-8") as f:     # the join after it wrote
            self.assertEqual(json.load(f)["series"], ["KXZZENROLLME"])
        self.assertEqual([(s, why, fam) for s, why, _x, fam, _e in failed],
                         [("KXFOOELECTIONZZ", ieo.ELECTION_ENROLL_WHY, "election")])
        self.assertTrue(failed[0][4].startswith("JSONDecodeError"), failed)
        self.assertTrue(any(m.startswith("! ENROLL FAILED KXFOOELECTIONZZ") for m in logs), logs)
        self.assertFalse(any(m.startswith("election-enrolled") for m in logs), logs)
        self.assertTrue(any(m.startswith("enrolled 1 new series") for m in logs), logs)
        self.assertNotIn("KXFOOELECTIONZZ", {s for s, _w, _x in review})

    def test_dry_run_writes_nothing(self):
        with mock.patch.object(ieo, "log", lambda *a, **k: None):
            enrolled, _ = ieo.enroll_new_series(self.client([]), dry=True)
        self.assertIn("KXSTATERACEZZ", {s for s, _w, _x in enrolled})
        self.assertFalse(os.path.exists(imm.election_extra_path()))

    def _gate_client(self):
        """A Kalshi stub with two programmed series: KXZZRUNZZ (one person
        decides it, "run for") and KXFOOELECTIONZZ (an election, a vote)."""
        terms = {"KXZZRUNZZ": ("Will X run for Senate?", "If X announces a run for Senate "
                               "before Jan 1, 2028, the market resolves to Yes."),
                 "KXFOOELECTIONZZ": ("Who will win the Foo election?", "If Foo wins the Foo "
                                     "election on Dec 6, 2026, the market resolves to Yes.")}
        tickers = {"KXZZRUNZZ": "KXZZRUNZZ-28-X", "KXFOOELECTIONZZ": "KXFOOELECTIONZZ-26DEC06-A"}

        class _Client:
            def get(self, path, params=None):
                if path == "/incentive_programs":
                    return {"incentive_programs": [{"market_ticker": t} for t in tickers.values()]}
                if path.startswith("/series/"):
                    return {"series": {"ticker": path[8:], "category": "Elections",
                                       "title": terms[path[8:]][0]}}
                if path == "/markets":
                    s = params["series_ticker"]
                    return {"markets": [{"ticker": tickers[s], "title": terms[s][0],
                                         "rules_primary": terms[s][1], "yes_sub_title": "",
                                         "strike_type": "binary", "custom_strike": {},
                                         "early_close_condition": ""}]}
                if path == "/events":
                    return {"events": []}
                raise AssertionError(path)
        return _Client()

    def test_the_info_risk_gate_holds_before_enrolling(self):
        # THE INFO-RISK GATE (Jack 2026-12-03, "Build P1 and P3"): the enroller
        # reads every programmed series' terms first. One person decides
        # KXZZRUNZZ, when he chooses ("run for"): no family file takes it and no
        # review row asks for it (it waits on Jack's Monday list); a dry run
        # holds it without writing the verdicts. An election (a vote) joins.
        self.gate_sweep.stop()                  # the real sweep: this test is the gate's
        _Client = self._gate_client
        # armed, as on the box: Jack's keep file is there, keeping none of
        # these (with no keep file nothing is held: the test below)
        with open(os.path.join(self.tmp, imm.INFO_RISK_KEEP_FILE), "w", encoding="utf-8") as f:
            json.dump({"series": {}}, f)
        vpath = os.path.join(self.tmp, "info_risk_verdicts.json")
        logs = []
        with mock.patch.dict(imm.PVD_MARKETS, {}, clear=True), \
                mock.patch.object(ieo, "log", lambda m, *a, **k: logs.append(m)):
            enrolled, _ = ieo.enroll_new_series(_Client(), dry=True)
            self.assertFalse(os.path.exists(vpath))                # dry: nothing written
            self.assertEqual({s for s, _w, _x in enrolled}, {"KXFOOELECTIONZZ"})
            self.assertEqual(imm.info_risk_held("KXZZRUNZZ")["kind"], "runs or quits")
            enrolled, review = ieo.enroll_new_series(_Client(), dry=False)
        self.assertEqual({s for s, _w, _x in enrolled}, {"KXFOOELECTIONZZ"})
        self.assertNotIn("KXZZRUNZZ", {s for s, _w, _x in review})
        with open(vpath, encoding="utf-8") as f:
            v = json.load(f)["series"]
        self.assertEqual((v["KXZZRUNZZ"]["verdict"], v["KXFOOELECTIONZZ"]["verdict"]),
                         ("hold", "open"))
        self.assertEqual(imm.info_risk_held("KXZZRUNZZ")["word"], "run for")   # the bot's reading
        self.assertFalse(imm.IncentiveMarketMaker._allowed("KXZZRUNZZ-28-X"))
        with open(imm.election_extra_path(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["series"], ["KXFOOELECTIONZZ"])
        self.assertTrue(any(str(m).startswith("info-risk gate: 1 paying series held out of "
                                              "enrollment; newly held this run: KXZZRUNZZ")
                            for m in logs), logs)

    def test_a_series_the_sweep_did_not_read_waits_while_armed(self):
        # r4 2026-12-05: past the sweep's RUN_MAX_NEW a run, or on a failed read,
        # a series joined its family unread ("no verdict = open") and quoted
        # until a later sweep held it
        keep = os.path.join(self.tmp, imm.INFO_RISK_KEEP_FILE)

        def run(verdicts):
            logs = []
            imm._election_extra_state["mtime"] = 0.0
            imm.ELECTION_EXTRA_SERIES.clear()
            if os.path.exists(imm.election_extra_path()):
                os.remove(imm.election_extra_path())
            with mock.patch.dict(imm.PVD_MARKETS, {}, clear=True),                     mock.patch.object(ieo.imm_info_risk, "run_sweep",
                                      lambda *a, **k: (dict(verdicts), [], [])),                     mock.patch.object(ieo, "log", lambda m, *a, **k: logs.append(m)):
                enrolled, _ = ieo.enroll_new_series(self.client([]), dry=True)
            return {s for s, _w, _x in enrolled}, logs
        got, _ = run({})                                   # no keep file: not armed, as before
        self.assertIn("KXFOOELECTIONZZ", got)
        with open(keep, "w", encoding="utf-8") as f:
            json.dump({"series": {}}, f)
        got, logs = run({})                                # armed, unread: it waits
        self.assertNotIn("KXFOOELECTIONZZ", got)
        self.assertTrue(any("wait on their info-risk read" in str(m) and "KXFOOELECTIONZZ"
                            in str(m) for m in logs), logs)
        got, _ = run({"KXFOOELECTIONZZ": {"verdict": "open", "kind": "a vote"}})
        self.assertIn("KXFOOELECTIONZZ", got)               # read open: it joins
        off = os.path.join(imm.STATUS_DIR, imm.INFO_RISK_OFF_NAME)
        with open(off, "w", encoding="utf-8") as f:
            f.write("off")
        self.addCleanup(os.remove, off)
        with mock.patch.object(imm, "OFF_FILE_TTL_S", 0.0),                 mock.patch.dict(imm._off_files, {}, clear=True):
            got, _ = run({})                               # the gate off: as before
        self.assertIn("KXFOOELECTIONZZ", got)

    def test_a_dry_run_holds_what_the_real_run_holds(self):
        # NO KEEP FILE, NO GATE (landing review 2026-12-04): the bot holds
        # nothing until Jack's keep file is there. A dry run held KXZZRUNZZ
        # anyway, so it showed a hold the real run would not make (r3 12/05).
        # And Jack's keep lets his series through in both.
        self.gate_sweep.stop()
        keep = os.path.join(self.tmp, imm.INFO_RISK_KEEP_FILE)
        runs = {}
        for case in ("no keep file", "kept", "armed"):
            if case != "no keep file":
                with open(keep, "w", encoding="utf-8") as f:
                    json.dump({"series": {"KXZZRUNZZ": {"why": "x"}} if case == "kept" else {}}, f)
            for dry in (True, False):
                for p in (imm.election_extra_path(), *imm.info_risk_paths()[:1]):
                    if os.path.exists(p):
                        os.remove(p)
                imm.INFO_RISK_HELD.clear()
                imm.INFO_RISK_KEEP.clear()
                imm._info_risk_state["mtimes"] = (None, None)
                imm._info_risk_state.pop("unarmed", None)
                imm._election_extra_state["mtime"] = 0.0
                imm.ELECTION_EXTRA_SERIES.clear()
                logs = []
                with mock.patch.dict(imm.PVD_MARKETS, {}, clear=True), \
                        mock.patch.object(ieo, "log", lambda m, *a, **k: logs.append(m)), \
                        mock.patch.object(imm, "log", lambda m, *a, **k: logs.append(m)):
                    enrolled, _ = ieo.enroll_new_series(self._gate_client(), dry=dry)
                runs[(case, dry)] = ({s for s, _w, _x in enrolled},
                                     imm.info_risk_held("KXZZRUNZZ") is not None,
                                     any("NOT ARMED" in str(m) for m in logs))
        for case in ("no keep file", "kept", "armed"):
            self.assertEqual(runs[(case, True)], runs[(case, False)], case)
        self.assertEqual(runs[("no keep file", True)],
                         ({"KXFOOELECTIONZZ", "KXZZRUNZZ"}, False, True))
        self.assertEqual(runs[("armed", True)], ({"KXFOOELECTIONZZ"}, True, False))
        # kept: never held, so it goes the way any open series goes
        self.assertFalse(runs[("kept", True)][1])
        self.assertFalse(runs[("kept", True)][2])


if __name__ == "__main__":
    unittest.main()
