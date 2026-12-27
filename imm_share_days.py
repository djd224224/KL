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

"Quoted" is read as "earned modeled rewards": the day files record no resting
dollars before the position log (2026-09-06), and after it the two counts are
nearly the same.

Sources: reward_programs.json (imm_reward_recon.refresh_programs, daily 07:50
ET; every program Kalshi has listed) and the dashboard's own day files
(cache/day_archive). The program list is 90 MB and reading it takes seconds, so
the answer is kept in cache/share_days.json until the list is written again. A
day therefore appears the morning after, and a later change to a day file shows
the next morning.

imm_dashboard_light.py calls this, not imm_dashboard.py: the live bot has that
file loaded and restarts when it changes.

    python imm_share_days.py [DASH_DIR]     print the days, from the files
"""
import bisect
import json
import os
import re
import sys
import time
from datetime import datetime

from imm_dashboard import event_of

VERSION = 2
PROGRAMS = "reward_programs.json"           # in the folder above DASH_DIR
CACHE = os.path.join("cache", "share_days.json")
ARCHIVE = os.path.join("cache", "day_archive")
FIELDS = ("mkts", "of_mkts", "evs", "of_evs", "rew", "pool", "pool_evs", "pool_mkts")
KEY = re.compile(rb'"([^"{}]+)": (?=\{"start")')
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
    """[(iso, start, end, {market: modeled rewards})] of the archived days that
    ended by `until`, oldest first."""
    out = []
    for n in sorted(os.listdir(arch_dir)):
        if not DAY_FILE.match(n):
            continue
        with open(os.path.join(arch_dir, n), encoding="utf-8") as f:
            d = json.load(f)
        if d["e"] > until:
            continue
        i = d["f"].index("rew")
        out.append((n[:10], d["s"], d["e"],
                    {t: r[i] for t, r in d["m"].items() if i < len(r) and (r[i] or 0) > 0}))
    return out


def shares(progs, days) -> dict:
    """{iso: FIELDS' values} for earned()'s days."""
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
    return {d[0]: [n[i][0], n[i][1], len(ours[i]), len(every[i]), round(n[i][2], 2), round(sum(every[i].values()), 2),
                   round(sum(every[i][ev] for ev in ours[i]), 2), round(n[i][3], 2)]
            for i, d in enumerate(days) if n[i][1]}


def share_days(dash_dir: str) -> dict:
    """{"f": FIELDS, "asof": when Kalshi's list was read, "d": {iso: values}}."""
    src = os.path.join(os.path.dirname(os.path.abspath(dash_dir)), PROGRAMS)
    cache = os.path.join(dash_dir, CACHE)
    st = os.stat(src)
    key = [VERSION, st.st_size, st.st_mtime_ns]
    try:
        with open(cache, encoding="utf-8") as f:
            c = json.load(f)
        if c["key"] == key:
            return c["out"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    days = earned(os.path.join(dash_dir, ARCHIVE), st.st_mtime)
    with open(src, "rb") as f:              # held for the read alone: Windows lets no one replace a file a reader holds
        raw = f.read()
    out = {"f": list(FIELDS), "asof": round(st.st_mtime), "d": shares(programs(raw), days)}
    with open(cache + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"key": key, "out": out}, f)
    os.replace(cache + ".tmp", cache)
    return out


def main(argv) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    t0 = time.time()
    out = share_days(argv[0] if argv else os.path.join(here, "run-logs", "incentive-mm", "dashboard"))
    def pct(a, b):
        return f"{100 * a / b:5.2f}%" if b else "    -"
    for iso, (mk, of_mk, ev, of_ev, rew, pool, pool_ev, pool_mk) in sorted(out["d"].items()):
        print(f"{iso}  markets {mk:5,} of {of_mk:6,} = {100 * mk / of_mk:5.1f}%   events {ev:4,} of {of_ev:5,} = "
              f"{100 * ev / of_ev:5.1f}%   rewards ${rew:8,.2f} of ${pool:10,.0f} = {pct(rew, pool)}, "
              f"of those events' ${pool_ev:8,.0f} = {pct(rew, pool_ev)}, of those markets' ${pool_mk:8,.0f} = {pct(rew, pool_mk)}")
    print(f"{len(out['d'])} days in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
