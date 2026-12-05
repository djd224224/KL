"""Will a registry wave's next relight list?  A dry run of its scan on a fresh period.

    python .claude/skills/market-wave/relight_dryrun.py NAME [--series S1,S2] [--hours 168] [--out DIR]

Runs the wave's own scan command and env (pvd_waves.scan_cmd, the main group) WITHOUT
--write, with PVD_SCAN_SIM_HOURS: every market of the series is scored as relit on a fresh
period of that many hours (listed, stopped and old-wave alike), against the $1.10 bar, the
wave's tiers, side caps, side / cost multiples, carry and budget, on the books right now.

Nothing live is written. The scan's lock, log, last-scan file and sim output go to the
scratch folder: run-logs/pvd-scan/scan.lock is shared by every wave's pass, and a pass that
finds it skips ("another scan is running (lock)"). The multiples and side-multiples files go
in as scratch copies (the scan writes those only with --write anyway).

First use, 12/05 16:37Z (Jack: "presidential wave upcoming today, ensure it'll quote fine"):
w1111-elec2028 --series KXPRESSTATE, 100 of 100 cleared $1.10 (median $3.78), $53k at risk
if filled, 0 over budget, 6.5 h before the 23:10:46Z roll.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile

KL = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("name", help="registry wave, e.g. w1111-elec2028")
    ap.add_argument("--series", help="comma list (default: the wave's main series)")
    ap.add_argument("--hours", type=float, default=168.0, help="the fresh period's length (168 = a week)")
    ap.add_argument("--out", help="scratch folder (default: a new temp folder)")
    a = ap.parse_args()
    out = os.path.abspath(a.out or tempfile.mkdtemp(prefix="relight_dryrun_"))
    os.makedirs(out, exist_ok=True)
    if os.path.normcase(out).startswith(os.path.normcase(os.path.join(KL, "run-logs"))):
        raise SystemExit("--out must not be under KL\\run-logs")

    sys.path.insert(0, KL)
    os.chdir(KL)
    import pvd_waves  # noqa: E402

    w = pvd_waves.load()["waves"].get(a.name)
    if not w:
        raise SystemExit(f"no wave {a.name}")
    cmd, env = pvd_waves.scan_cmd(w, write=False)
    if "--write" in cmd:
        raise SystemExit("refusing: the scan command carries --write")
    for k in ("PVD_SCAN_MULT_FILE", "PVD_SCAN_OFFS_FILE", "PVD_SCAN_SIDE_MULT_FILE"):
        if env.get(k) and os.path.exists(env[k]):
            dst = os.path.join(out, os.path.basename(env[k]))
            shutil.copyfile(env[k], dst)
            env[k] = dst
    env["PVD_SCAN_SIM_HOURS"] = f"{a.hours:g}"
    os.environ.clear()
    os.environ.update(env)
    args = list(cmd[2:])
    if a.series:
        args[args.index("--series") + 1] = a.series
    report = os.path.join(out, "report.json")
    args += ["--report", report]

    import pvd_scan  # noqa: E402  (after the env: it reads its knobs at import)

    pvd_scan.OUT_DIR = out
    pvd_scan.LOCK = os.path.join(out, "scan.lock")
    pvd_scan.LAST = os.path.join(out, "last_scan.json")
    sys.argv = ["pvd_scan.py"] + args
    rc = pvd_scan.main()

    try:
        with open(report, encoding="utf-8") as fh:
            sc = json.load(fh).get("scored") or []
    except (OSError, ValueError):
        sc = []
    if sc:
        pj = sorted(float(x.get("proj") or 0.0) for x in sc)
        n_bar = sum(p >= pvd_scan.BAR for p in pj)
        print(f"\n{a.name} {a.series or 'all series'}: {n_bar} of {len(pj)} clear ${pvd_scan.BAR:.2f} "
              f"over {a.hours:g} h (median ${statistics.median(pj):.2f}); "
              f"${sum(float(x.get('coll') or 0.0) for x in sc):,.0f} at risk if every side fills")
        for x in sorted(sc, key=lambda x: float(x.get("proj") or 0.0))[:5]:
            print(f"  lowest: {x['t']} book {x.get('book')} size {x.get('bs')}/{x.get('as_')} "
                  f"proj ${float(x.get('proj') or 0.0):.2f}")
    print(f"scratch: {out} (report.json / .csv, scan.log)")
    return rc


if __name__ == "__main__":
    sys.exit(main())
