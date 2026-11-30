"""pvd_relight_lift.py -- LIFT A WAVE'S HAND OFFS AT ITS NEXT RELIGHT (Jack 2026-11-27, on the
102 w1111-elec2028 markets turned off for projecting under $0.75 this period: "Yes, at the
relight").

An off is a 0 in the wave's --size-mult-file, and it carries into the next period: the scan's
relight carry never lifts one, and the tune keeps it off. So the lift is a dated one-shot:

  run-logs/pvd-scan/lift_at_relight_<WAVE>.json =
    {"wave": NAME, "after": ISO-Z, "tune_from": ISO-Z (default "after"), "why": TEXT,
     "markets": {ticker: the multiple to give back, or null = x1 (the key is dropped)},
     "done": null}

Lift a minute or two BEFORE the period's stop: the relight's scan then scores each market at
its own multiple (pvd_scan.carry_for; a 0 scores at x1), and the bot quotes no entry past its
stop, so the old period is not quoted again.

At or after "after", under the wave's pass lock (a pass mid-scan writes the multiples file too):
  * every listed ticker whose multiple is still 0 gets its multiple back;
  * one that is no longer 0 (lifted or changed by hand since) is left alone;
  * the file is stamped "done", so it never runs twice;
  * then, from "tune_from" on (the stop), the wave's tune runs (pvd_waves.py run --only NAME
    --write), and a relit entry rests its size at the bot's next reload; before it, the
    15-min pass's own tune does that after the relight's scan.
Before "after" it changes nothing.

  python pvd_relight_lift.py WAVE --dry                          # the plan, nothing written
  python pvd_relight_lift.py WAVE --dry --now 2026-12-04T05:05Z  # the plan at a later time

Registered as a one-time task by register_pvd_relight_lift.ps1 ("KL pvd relight-lift WAVE").
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pvd_waves as pw  # noqa: E402
from replace_retry import replace_retry  # noqa: E402


def _ts(s: str) -> datetime:
    s = str(s).strip().replace("Z", "+00:00")
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def lift_path(wave: str) -> str:
    return os.path.join(os.path.dirname(pw.REGISTRY), f"lift_at_relight_{wave}.json")


def mult_file_for(wave: str) -> str:
    w = pw.load()["waves"].get(wave)
    if not w:
        raise SystemExit(f"no wave {wave} in {pw.REGISTRY}")
    v = pw._vals(w.get("tune") or [], "--size-mult-file")
    if not v:
        raise SystemExit(f"{wave} has no --size-mult-file in its tune: nothing to lift")
    return v[-1]


def plan(spec: dict, cur: dict) -> tuple:
    """(lift {ticker: multiple or None}, left {ticker: why})."""
    lift, left = {}, {}
    for t, x in (spec.get("markets") or {}).items():
        now = cur.get(t)
        if now is None or float(now) != 0.0:
            left[t] = f"not off now ({'no entry' if now is None else f'x{float(now):g}'})"
            continue
        lift[t] = None if x is None or float(x) == 1.0 else float(x)
    return lift, left


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="give a wave's hand offs back their multiples at the next relight")
    ap.add_argument("wave")
    ap.add_argument("--file", help="default run-logs/pvd-scan/lift_at_relight_WAVE.json")
    ap.add_argument("--mult-file", help="default: the wave's --size-mult-file")
    ap.add_argument("--now", help="preview at this time (ISO, Z)")
    ap.add_argument("--dry", action="store_true", help="print the plan; write nothing")
    ap.add_argument("--no-run", action="store_true", help="do not run the wave's tune after")
    a = ap.parse_args(argv)
    fp = a.file or lift_path(a.wave)
    now = _ts(a.now) if a.now else datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(fp, encoding="utf-8") as fh:
        spec = json.load(fh)
    if spec.get("wave") not in (None, a.wave):
        raise SystemExit(f"{fp} is for {spec.get('wave')}, not {a.wave}")
    if spec.get("done"):
        print(f"{stamp} already done {spec['done']}: nothing to do")
        return 0
    after = _ts(spec["after"])
    mp = a.mult_file or mult_file_for(a.wave)
    print(f"{stamp} {a.wave}: {len(spec.get('markets') or {})} market(s) to lift at or after "
          f"{after.strftime('%Y-%m-%dT%H:%M:%SZ')} in {mp}")
    if now < after:
        print(f"  not yet ({(after - now).total_seconds() / 3600:.1f} h to go): nothing changed")
        return 0

    def edit() -> tuple:
        with open(mp, encoding="utf-8") as fh:
            cur = {str(k): float(v) for k, v in (json.load(fh) or {}).items()}
        lift, left = plan(spec, cur)
        if a.dry:
            return lift, left
        for t, x in lift.items():
            if x is None:
                cur.pop(t, None)
            else:
                cur[t] = x
        if lift:
            with open(mp + ".lift.tmp", "w", encoding="utf-8") as fh:
                json.dump(cur, fh, indent=0, sort_keys=True)
            replace_retry(mp + ".lift.tmp", mp)
        spec["done"] = {"at": stamp, "lifted": len(lift), "left": left}
        with open(fp + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(spec, fh, indent=1)
        replace_retry(fp + ".tmp", fp)
        return lift, left

    if a.dry or a.wave not in pw.load()["waves"]:
        lift, left = edit()
    else:
        with pw.wave_pass_lock(a.wave, pw.REG_EDIT_WAIT_S, "relight-lift") as lk:
            if lk.waited >= 1:
                print(f"  (waited {lk.waited:.0f} s for the running pass of {a.wave})")
            lift, left = edit()
    xs = sorted(f"x{x:g}" if x else "x1" for x in lift.values())
    print(f"  {'would lift' if a.dry else 'lifted'} {len(lift)}: "
          + ", ".join(f"{n} at {x}" for x, n in sorted({x: xs.count(x) for x in xs}.items())))
    for t, why in sorted(left.items())[:20]:
        print(f"  left alone {t}: {why}")
    tune_from = _ts(spec.get("tune_from") or spec["after"])
    if a.dry or a.no_run or not lift:
        return 0
    if (_ts(a.now) if a.now else datetime.now(timezone.utc)) < tune_from:
        print(f"  tune left to the wave's 15-min pass (before {tune_from.strftime('%Y-%m-%dT%H:%M:%SZ')})")
        return 0
    r = subprocess.run([pw.PY, os.path.join(HERE, "pvd_waves.py"), "run", "--only", a.wave, "--write"],
                       cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("\n".join(ln for ln in (r.stdout + r.stderr).splitlines()
                    if "WROTE" in ln or "skipped" in ln or "waiting" in ln or "rror" in ln)[-1500:])
    print(f"  tune exit {r.returncode}")
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
