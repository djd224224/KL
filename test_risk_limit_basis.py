"""Tests for risk_limit_basis.py (R-261208-11): the resting book rebuilt from a synthetic order
sink and fills sink, its per-key sums, the snapshot percentiles and the held-stress read.
Nothing reads the live run-logs or imports incentive_mm: the parsers are stand-ins."""
import gzip
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# every test module installs the sandbox (test_imm_test_sandbox, rule of 12/03)
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()

import risk_limit_basis as R  # noqa: E402

T0 = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc).timestamp()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def keys(ticker, event, side):
    """A stand-in for the bot's parsers: the name is the ticker's last part, on bids only."""
    out = {"event": (event,)}
    if side == "bid":
        out["name"] = (ticker.rsplit("-", 1)[-1],)
        out["name@ser"] = (ticker.split("-")[0] + ":" + ticker.rsplit("-", 1)[-1],)
    return out


def ev(t, kind, oid, **kw):
    return {"ts": iso(t), "kind": kind, "order_id": oid, **kw}


class BookTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def sink(self, name, rows, gz=False):
        p = os.path.join(self.root, name + (".gz" if gz else ""))
        op = gzip.open if gz else open
        with op(p, "wt", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        return p

    def test_the_book_follows_place_amend_fill_cancel_and_expiry(self):
        place = dict(event_ticker="KXP-28AL", book_side="bid")
        orders = [
            # warm-up: placed 10 min before the window, alive in it
            ev(T0 - 600, "place", "A", ticker="KXP-28AL-AOC", price_cents=10, count=100.0,
               expiration_ts=T0 + 1200, **place),
            ev(T0 + 30, "place", "B", ticker="KXP-28AK-AOC", price_cents=5, count=200.0,
               expiration_ts=T0 + 1000, event_ticker="KXP-28AK", book_side="bid"),
            ev(T0 + 30, "place", "C", ticker="KXP-28AK-AOC", price_cents=90, count=50.0,
               expiration_ts=T0 + 1800, event_ticker="KXP-28AK", book_side="ask"),
            ev(T0 + 90, "amend", "A", price_cents=12, count=50.0),
            ev(T0 + 210, "cancel", "A"),
            ev(T0 + 300, "amend", "ZZ", price_cents=1, count=1.0),            # never placed: counted
        ]
        # a line well before the warm-up is skipped on its ts prefix, unparsed
        p = self.sink("orders_2026-12-08.jsonl", [ev(T0 - 7200, "place", "OLD", ticker="KXP-28AL-AOC",
                                                    price_cents=50, count=1e6, expiration_ts=T0 + 9e9,
                                                    **place)] + orders)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write('{"ts": "2026-12-08T09:00:00+00:00", "broken\n')
        fills = self.sink("fills_2026-12-08.jsonl", [
            {"ts": int(T0 + 150), "order_id": "B", "count": 100.0},
            {"ts": int(T0 + 150), "order_id": "NOPE", "count": 5.0}], gz=True)
        t_warm = T0 - R.EXPIRY_S
        res = R.replay(R._iter_orders([p], t_warm, T0 + 1500), R._iter_fills([fills], t_warm, T0 + 1500),
                       T0, T0 + 1500, 60.0, keys)
        self.assertEqual(res["snapshots"], 25)
        self.assertEqual((res["unknown_amends"], res["fills_matched"]), (1, 1))
        self.assertEqual(res["events"]["place"], 3)                     # OLD skipped
        # the name AOC (bids only): 0s A $10; 60s +B $10 = $20; 120s A amended $6 + B $10 = $16;
        # 180s B half filled: $6 + $5 = $11; 240s A cancelled: $5; 1020s+ B expired: 0
        name = res["measures"]["name"]
        self.assertEqual(name["max"], 20.0)
        self.assertEqual(name["max_key"], "AOC")
        self.assertEqual(name["max_at"], "2026-12-08T12:01Z")
        # the event KXP-28AK: B's bid and C's ask (50 x 10c = $5)
        e = res["measures"]["event"]
        self.assertEqual((e["max"], e["max_key"]), (15.0, "KXP-28AK"))
        self.assertEqual(e["top_key_days"][0], {"day": "2026-12-08", "key": "KXP-28AK", "usd": 15.0})
        # the largest name per snapshot: [10, 20, 16, 11, 5 x 13, 0 x 8]
        vals = sorted([10.0, 20.0, 16.0, 11.0] + [5.0] * 13 + [0.0] * 8)
        self.assertEqual(name["largest_key"]["p50"], R._pct(vals, 50))
        self.assertEqual(name["largest_key"]["p50"], 5.0)
        self.assertAlmostEqual(name["largest_key"]["p99"], R._pct(vals, 99))
        self.assertEqual(name["share_of_time_at_or_above"]["1000"], 0.0)

    def test_costs_and_the_percentile(self):
        self.assertEqual(R.order_cost("bid", 12, 50), 6.0)
        self.assertEqual(R.order_cost("ask", 90, 50), 5.0)
        self.assertEqual(R.order_cost("ask", 0.4, 1000), 996.0)
        self.assertEqual(R.order_cost("bid", 0.4, 1000), 4.0)
        self.assertEqual(R._pct([1.0, 2.0, 3.0, 4.0], 50), 2.5)
        self.assertEqual(R._pct([], 99), 0.0)
        self.assertEqual(R.ts_of("2026-12-08T12:00:00+00:00"), T0)
        self.assertEqual(R.ts_of(T0), T0)
        self.assertIsNone(R.ts_of("junk"))

    def test_the_bots_parsers_make_the_keys(self):
        imm = types.SimpleNamespace(
            cand_key_of=lambda t: ("KXDPRESPRIMARY", t.rsplit("-", 1)[-1]) if t.startswith("KXDPRES") else None,
            corr_groups=lambda t: (("person:2028:AOC", 1),) if t.endswith("AOC") else ())
        k = R.default_keys(imm)
        self.assertEqual(k("KXDPRESPRIMARY-28AL-AOC", "KXDPRESPRIMARY-28AL", "bid"),
                         {"event": ("KXDPRESPRIMARY-28AL",), "name": ("AOC",),
                          "name@ser": ("KXDPRESPRIMARY:AOC",), "group": ("person:2028:AOC:up",)})
        # an ask is no name bid, and adds the group's other direction
        self.assertEqual(k("KXDPRESPRIMARY-28AL-AOC", "KXDPRESPRIMARY-28AL", "ask"),
                         {"event": ("KXDPRESPRIMARY-28AL",), "group": ("person:2028:AOC:down",)})
        self.assertEqual(k("KXRAIN-X", "", "bid"), {"event": ("KXRAIN",)})

    def test_held_stress_reads_the_worse_direction(self):
        seen = []

        def stress(pos, mark):
            seen.append((dict(pos), mark("T1")))
            q = pos.get("T1", 0.0)
            return {"person:2028:AOC": {"up": q * 0.5, "down": -q * 0.02, "net": q, "n": 1}} if q else {}
        imm = types.SimpleNamespace(corr_group_stress=stress, CORR_KINDS={"person": (100.0, 7500.0)},
                                    corr_cap=lambda g: 7500.0)
        rows = {"2026-12-07": {"T1": {"pos0": None, "pos1": 1000.0, "mk0": None, "mk1": 2.0}},
                "2026-12-08": {"T1": {"pos0": 1000.0, "pos1": 50000.0, "mk0": 2.0, "mk1": 1.0}}}
        h = R.held_stress(["2026-12-07", "2026-12-08", "2026-12-09"], lambda d: rows.get(d, {}), imm)
        self.assertEqual(h["reads"], 3)                     # 12/07's start held nothing
        self.assertEqual(h["largest_group_loss"]["max"], 1000.0)
        self.assertEqual(h["by_kind"]["person"], {"group_days": 2, "p99": round(R._pct([20.0, 1000.0], 99), 2),
                                                  "max": 1000.0, "cap": 7500.0})
        self.assertEqual(h["top_group_days"][0], {"day": "2026-12-08", "group": "person:2028:AOC",
                                                  "loss": 1000.0, "cap": 7500.0})
        self.assertEqual(seen[0], ({}, 50.0))               # no mark: 50c


if __name__ == "__main__":
    unittest.main()
