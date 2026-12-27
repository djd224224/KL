"""The bot's share of Kalshi's incentive programs per ET day, for the IMM dashboard
(Jack 2026-12-27: "% share of quoted markets, quoted events, and kalshi-wide
incentive rewards").

For each ET day that ended before Kalshi's program list was last read:

  markets   markets the bot earned modeled rewards on / every market a
            liquidity program paid during that day
  events    the same by event
  rewards   the bot's modeled rewards on those markets / the dollars Kalshi's
            liquidity programs paid out for that day, a period's reward spread
            evenly over the time it runs; and out of the dollars for the events
            it earned on (all their markets), and for the markets it earned on
            (Jack 2026-12-27: "Also want Reward dollars % of rewards for those
            events, and those markets")

And, since 2026-09-07, the first full day of the position log (Jack 2026-12-27:
"Yes", to "Should I add 1 to 3, and check whether the fourth is possible?"):

  the book  trading P&L, the part of it on positions already held at the start
            of the day (re-marked or settled), the average dollars resting, and
            every modeled reward, from the day files
  missed    the dollars on markets the bot earned nothing on, by the reason the
            bot's own selection snapshots give: a market's dollars are split over
            its reasons that day by how often each was logged. MISSED groups the
            reasons; a market in no snapshot was never a candidate, which is a
            series the bot is not set to quote or one it is told not to, and the
            snapshots do not say which

"Quoted" is read as "earned modeled rewards": the day files record no resting
dollars before the position log (2026-09-06), and after it the two counts are
nearly the same.

Sources: reward_programs.json (imm_reward_recon.refresh_programs, daily 07:50
ET; every program Kalshi has listed) and the dashboard's own day files
(cache/day_archive). The program list is 90 MB and reading it takes seconds, so
the answer is kept in cache/share_days.json until the list is written again. A
day therefore appears the morning after, and a later change to a day file shows
the next morning.

A day's reasons take about 15 seconds to read out of its snapshots, so they are
kept for good in cache/missed_days.json. A page build works out at most NEW_DAYS
of them; --backfill does more. The kept split is applied to the missed dollars
the program list shows today, so the groups always add up to them.

imm_dashboard_light.py calls this, not imm_dashboard.py: the live bot has that
file loaded and restarts when it changes.

    python imm_share_days.py [DASH_DIR]                 print the days, from the files
    python imm_share_days.py [DASH_DIR] --backfill N    first work out N more days' reasons
"""
import argparse
import bisect
import json
import os
import re
import sys
import time
import zlib
from datetime import datetime, timedelta, timezone

import imm_logfiles
from imm_dashboard import event_of

VERSION = 3
PROGRAMS = "reward_programs.json"           # in the folder above DASH_DIR
CACHE = os.path.join("cache", "share_days.json")
ARCHIVE = os.path.join("cache", "day_archive")
MISSED_CACHE = os.path.join("cache", "missed_days.json")
SNAPSHOTS = "selection_snapshot_%s.jsonl"   # by UTC day, in the folder above DASH_DIR
BOOK_START = "2026-09-07"                   # the first full day of the position log and of the snapshots
NEW_DAYS = 2                                # days whose reasons one page build works out
NEVER = ""                                  # the reason of a market in no snapshot
MISSED = {"miss_never": (NEVER,), "miss_extreme": ("extreme_mid",), "miss_floor": ("payout_floor",),
          "miss_cutoff": ("cutoff",), "miss_other": None}       # None: every other reason
SHARES = ("mkts", "of_mkts", "evs", "of_evs", "rew", "pool", "pool_evs", "pool_mkts")
BOOK = ("pnl", "held", "rest", "rew_all")
FIELDS = SHARES + BOOK + tuple(MISSED)
KEY = re.compile(rb'"([^"{}]+)": (?=\{"start")')
SNAP_LINE = re.compile(rb'^\{"ts": "([^"]+)", "ticker": "([^"]+)", "decision": "([^"]+)"')
DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")
REWARD_UNIT = 1e-4                          # a period_reward in dollars


def programs(raw: bytes):
    """(ticker, record) of every market in reward_programs.json's bytes, one at
    a time: parsed whole, the file takes over a gigabyte."""
    dec = json.JSONDecoder()
    at = None
    for m in KEY.finditer(raw):
        if at:
            yield at[0], dec.raw_decode(raw[at[1]:m.start()].decode("utf-8"))[0]
        at = (m.group(1).decode("utf-8"), m.end())
    if at:
        yield at[0], dec.raw_decode(raw[at[1]:].decode("utf-8"))[0]


def earned(arch_dir: str, until: float):
    """[(iso, start, end, {market: modeled rewards}, BOOK's values)] of the archived
    days that ended by `until`, oldest first; no BOOK before the position log."""
    out = []
    for n in sorted(os.listdir(arch_dir)):
        if not DAY_FILE.match(n):
            continue
        with open(os.path.join(arch_dir, n), encoding="utf-8") as f:
            d = json.load(f)
        if d["e"] > until:
            continue
        i, at = d["f"].index("rew"), {k: j for j, k in enumerate(d["f"])}

        def total(*names):
            return round(sum(r[at[k]] or 0 for r in d["m"].values() for k in names if k in at and at[k] < len(r)), 2)
        out.append((n[:10], d["s"], d["e"],
                    {t: r[i] for t, r in d["m"].items() if i < len(r) and (r[i] or 0) > 0},
                    [total("pnl"), total("cr", "cs"), total("rest"), total("rew")] if n[:10] >= BOOK_START else [None] * len(BOOK)))
    return out


def shares(progs, days, missed=None) -> dict:
    """{iso: SHARES' values} for earned()'s days. `missed`: {iso: {}} of the days to
    fill with {market the bot earned nothing on: its dollars}."""
    missed = missed or {}
    starts, ends = [d[1] for d in days], [d[2] for d in days]
    n = [[0, 0, 0.0, 0.0] for _ in days]    # our markets, all markets, our rewards, our markets' pool
    ours, every = [set() for _ in days], [{} for _ in days]     # events; every: its pool
    memo = {}

    def ts(s):
        if s not in memo:
            memo[s] = datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
        return memo[s]

    for t, rec in progs:
        ev, seen = event_of(t), {}
        for (a, b, _paid), w in zip(rec.get("periods") or [], rec.get("period_rewards") or []):
            a, b = ts(a), ts(b)
            if b <= a or not w:
                continue
            for i in range(bisect.bisect_right(ends, a), bisect.bisect_left(starts, b)):
                seen[i] = seen.get(i, 0.0) + w * REWARD_UNIT * (min(b, ends[i]) - max(a, starts[i])) / (b - a)
        for i, usd in seen.items():
            n[i][1] += 1
            every[i][ev] = every[i].get(ev, 0.0) + usd
            r = days[i][3].get(t)
            if r:
                n[i][0] += 1
                n[i][2] += r
                n[i][3] += usd
                ours[i].add(ev)
            elif days[i][0] in missed:
                missed[days[i][0]][t] = usd
    return {d[0]: [n[i][0], n[i][1], len(ours[i]), len(every[i]), round(n[i][2], 2), round(sum(every[i].values()), 2),
                   round(sum(every[i][ev] for ev in ours[i]), 2), round(n[i][3], 2)]
            for i, d in enumerate(days) if n[i][1]}


def reasons(snap_dir: str, start: float, end: float, missed: dict) -> dict:
    """{reason: dollars} of a day's missed {market: dollars}; {} if the bot took no
    snapshot that day."""
    counts, last, inside, took = {}, None, False, False
    d, stop = (datetime.fromtimestamp(t, timezone.utc).date() for t in (start, end - 1))
    while d <= stop:
        path = imm_logfiles.resolve(os.path.join(snap_dir, SNAPSHOTS % d))
        d += timedelta(days=1)
        if not os.path.exists(path):
            continue
        with imm_logfiles.open_bin(path) as f:
            for line in f:
                m = SNAP_LINE.match(line)
                if not m:                   # the last line of a file still being written
                    continue
                if m.group(1) != last:
                    last = m.group(1)
                    ts = datetime.fromisoformat(last.decode().replace("Z", "+00:00")).timestamp()
                    if ts >= end:
                        break
                    inside = ts >= start
                    took = took or inside
                if inside:
                    t = m.group(2).decode()
                    if t in missed:
                        c, k = counts.setdefault(t, {}), m.group(3).decode()
                        c[k] = c.get(k, 0) + 1
    out = {}
    for t, usd in missed.items() if took else ():
        c = counts.get(t) or {NEVER: 1}
        for k, n in c.items():
            out[k] = out.get(k, 0.0) + usd * n / sum(c.values())
    return {k: round(v, 2) for k, v in out.items()}


def grouped(why: dict, usd: float) -> list:
    """MISSED's values: `usd` split the way a day's reasons are."""
    had = sum((why or {}).values())
    if not had:
        return [None] * len(MISSED)
    named = {k for ks in MISSED.values() if ks for k in ks}
    return [round(usd / had * sum(v for k, v in why.items() if (k in ks if ks else k not in named)), 2) for ks in MISSED.values()]


def read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: str, obj) -> None:
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(path + ".tmp", path)


def share_days(dash_dir: str, new: int = NEW_DAYS, again: bool = False) -> dict:
    """{"f": FIELDS, "asof": when Kalshi's list was read, "d": {iso: values}}.
    `new`: how many more days' reasons to work out; `again`: whatever the cache holds."""
    src = os.path.join(os.path.dirname(os.path.abspath(dash_dir)), PROGRAMS)
    cache = os.path.join(dash_dir, CACHE)
    st = os.stat(src)
    key = [VERSION, st.st_size, st.st_mtime_ns]
    c = read_json(cache)
    if c.get("key") == key and c.get("out") and not again:
        return c["out"]
    days = earned(os.path.join(dash_dir, ARCHIVE), st.st_mtime)
    kept_path = os.path.join(dash_dir, MISSED_CACHE)
    kept = read_json(kept_path)
    todo = [d for d in reversed(days) if d[0] >= BOOK_START and d[0] not in kept][:new]
    missed = {d[0]: {} for d in todo}
    with open(src, "rb") as f:              # held for the read alone: Windows lets no one replace a file a reader holds
        raw = f.read()
    got = shares(programs(raw), days, missed)
    del raw
    for iso, start, end, *_ in todo:
        try:
            why = reasons(os.path.dirname(src), start, end, missed.pop(iso))
        except (OSError, EOFError, zlib.error) as e:        # tried again when the list is next read
            print(f"! no reasons for {iso}: {type(e).__name__}: {e}")
            continue
        kept = {**read_json(kept_path), iso: why}           # read again: a backfill may be adding days too
        write_json(kept_path, kept)
    pool, ours = SHARES.index("pool"), SHARES.index("pool_mkts")
    out = {"f": list(FIELDS), "asof": round(st.st_mtime),
           "d": {d[0]: v + d[4] + grouped(kept.get(d[0]), v[pool] - v[ours]) for d in days for v in [got.get(d[0])] if v}}
    write_json(cache, {"key": key, "out": out})
    return out


def main(argv) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("dash_dir", nargs="?", default=os.path.join(here, "run-logs", "incentive-mm", "dashboard"))
    ap.add_argument("--backfill", type=int, default=0, metavar="N")
    a = ap.parse_args(argv)
    t0 = time.time()
    out = share_days(a.dash_dir, a.backfill, True) if a.backfill else share_days(a.dash_dir)

    def pct(a, b):
        return f"{100 * a / b:5.2f}%" if b else "    -"
    for iso, v in sorted(out["d"].items()):
        r = dict(zip(out["f"], v))
        print(f"{iso}  markets {r['mkts']:5,} of {r['of_mkts']:6,} = {pct(r['mkts'], r['of_mkts'])}   "
              f"events {r['evs']:4,} of {r['of_evs']:5,} = {pct(r['evs'], r['of_evs'])}   "
              f"rewards ${r['rew']:8,.2f} of ${r['pool']:10,.0f} = {pct(r['rew'], r['pool'])}, of those events' ${r['pool_evs']:8,.0f} = "
              f"{pct(r['rew'], r['pool_evs'])}, of those markets' ${r['pool_mkts']:8,.0f} = {pct(r['rew'], r['pool_mkts'])}")
        if r["pnl"] is not None:
            print(f"            trading ${r['pnl']:9,.2f}, on positions held ${r['held']:9,.2f}   resting ${r['rest']:11,.0f}   "
                  + ("missed: " + ", ".join(f"{k[5:]} ${r[k]:,.0f}" for k in MISSED) if r["miss_never"] is not None else "no reasons"))
    print(f"{len(out['d'])} days in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
