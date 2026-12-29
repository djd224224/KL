"""Run the dashboard page's own script in a real browser, headless, and say
whether it drew (Jack 2026-12-28: "Do all", to "test the page's script").

Nothing tested the 4,000 lines of script in imm_dashboard_template.html: a
slip in it reached the phone before anyone saw it. This check takes a built
page (the live one by default), puts its data into THIS folder's template,
writes its light copy, serves both with THIS folder's server on a free local
port, and opens them in headless Chrome or Edge at desktop and at phone size:

    python imm_dashboard_script_check.py            # the live page's data
    python imm_dashboard_script_check.py --page P   # another built page
    python imm_dashboard_script_check.py --keep     # leave the temp folder

The page marks itself: <html data-ok="1"> once it drew to the end, data-err =
the first error it threw. A run passes when every view has data-ok, no
data-err, and its parts all came in (no section left "Loading"). Exit 0 on a
pass, 1 on a fail, 2 when there is no browser or no page to read.

A busy box is not a broken page (Jack 2026-12-28: "Yes", to "make the page
check wait out a busy box": one run in six that day failed with "3 section(s)
still waiting for their parts" and passed on the next, and a check that fails
falsely gets ignored). A view whose script ran clean to the end and whose only
fault is parts still on their way is opened again in a fresh profile with
twice the time, TRIES times in all; the line says which try passed. A script
error, or a page that did not run to its end, fails on the first look.

The light copy carries the review's cards AND the scoreboard with the tables
behind it, worked out here on the live books (until 2026-12-28 only the first
cards were staged, so the scoreboard's script was never drawn by this check).
They are read from copies under the temp folder -- the cards' cache, the
calibration, the tail of the risk daemon's newest log -- so a check from a
worktree whose cards have a new shape never writes the live cache.

Run it on a template, light-builder or server change before landing it.
Read-only on the live folder: everything is written under a temp folder; the
server listens on 127.0.0.1 only and stops with the run. test_imm_dashboard_
script.py runs the no-data page the same way (no live data in a test).
"""
import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
BROWSERS = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")
VIEWS = (("desktop", 1400, 900), ("phone", 390, 844))
BUDGET_MS = 20000                   # virtual time the page gets to fetch its parts and draw
TRIES = 3                           # looks a view gets while its only fault is parts still on their way
RUN_TIMEOUT = 180
STAGED = []                         # what the last stage() put in the light copy's cards (run() prints it)
HTML_RE = re.compile(r"<html\b([^>]*)>", re.I)
BODY_RE = re.compile(r"<body\b([^>]*)>", re.I)


def browser():
    """The first headless-capable browser on the box, or None."""
    for p in (os.environ.get("IMM_DASH_CHECK_BROWSER"),) + BROWSERS:
        if p and os.path.exists(p):
            return p
    return None


def dump_dom(exe: str, url: str, width: int, height: int, profile: str, budget_ms: int = BUDGET_MS) -> str:
    """The page's DOM after it ran, as the browser prints it."""
    r = subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                        "--disable-extensions", "--hide-scrollbars", f"--user-data-dir={profile}",
                        f"--window-size={width},{height}", f"--virtual-time-budget={budget_ms}", "--dump-dom", url],
                       capture_output=True, timeout=RUN_TIMEOUT)
    return (r.stdout or b"").decode("utf-8", "replace")


def read_marks(dom: str) -> dict:
    """What the page said of itself: {"ok", "err", "phone", "waiting", "sections", "folded"}."""
    m = HTML_RE.search(dom)
    attrs = m.group(1) if m else ""
    err = re.search(r'data-err="([^"]*)"', attrs)
    body = BODY_RE.search(dom)
    secs = re.findall(r'<section\b[^>]*\bid="[a-z]+"[^>]*>', dom)
    return {"ok": 'data-ok="1"' in attrs, "err": err.group(1) if err else "",
            "phone": bool(body and re.search(r'class="[^"]*\bphone\b', body.group(1))),
            "sections": len(secs), "folded": sum(1 for s in secs if re.search(r'class="[^"]*\bfold\b', s)),
            "waiting": sum(1 for s in secs if re.search(r'class="[^"]*\bwait\b', s))}


def verdict(view: str, kind: str, marks: dict) -> list:
    """The reasons this view fails ([] = it passes)."""
    bad = []
    if marks["err"]:
        bad.append(f"the script threw: {marks['err']}")
    if not marks["ok"]:
        bad.append("the script did not run to the end (no data-ok)")
    if not marks["sections"]:
        bad.append("no sections in the page")
    if marks["waiting"]:
        bad.append(f"{marks['waiting']} section(s) still waiting for their parts")
    if view == "phone" and kind != "none":
        if not marks["phone"]:
            bad.append("phone width did not fold the page (no body.phone)")
        elif marks["folded"] != marks["sections"]:
            bad.append(f"only {marks['folded']} of {marks['sections']} sections folded")
    if view == "desktop" and (marks["phone"] or marks["folded"]):
        bad.append("the desktop page folded")
    return bad


def only_waiting(marks: dict, bad: list) -> bool:
    """The script ran clean to the end and the one fault is parts not in yet: timing, not the page."""
    return bool(marks["ok"] and not marks["err"] and marks["waiting"] and len(bad) == 1)


def check_view(exe: str, url: str, view: str, kind: str, w: int, h: int, root: str, dump=dump_dom,
               tries: int = TRIES) -> tuple:
    """(the page's marks, the reasons it fails, the looks it took). A view
    whose only fault is parts still on their way gets another look in a fresh
    profile with twice the time, `tries` in all."""
    budget = BUDGET_MS
    for n in range(1, tries + 1):
        marks = read_marks(dump(exe, url, w, h, os.path.join(root, f"profile-{kind}-{view}-{n}"), budget))
        bad = verdict(view, kind, marks)
        if not bad or n == tries or not only_waiting(marks, bad):
            return marks, bad, n
        budget *= 2
    raise AssertionError("tries must be 1 or more")


def seed_cards(page: str, status: str, dash: str) -> None:
    """Copies, under the staged folders, of what the cards read beside the
    live page: their cache (it remembers where the review's books are), the
    calibration, and the tail of the risk daemon's newest log."""
    import imm_dash_cards as C
    live_dash = os.path.dirname(os.path.abspath(page))
    live_status = os.path.dirname(live_dash)
    for src, dst in ((os.path.join(live_dash, "cache", C.CACHE_NAME), os.path.join(dash, "cache", C.CACHE_NAME)),
                     (os.path.join(live_status, C.CALIB_NAME), os.path.join(status, C.CALIB_NAME))):
        if os.path.exists(src):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
    logs = sorted(glob.glob(os.path.join(os.path.dirname(live_status), C.RISK_DIR, "shadow_*.jsonl")))
    if logs:
        risk = os.path.join(os.path.dirname(status), C.RISK_DIR)
        os.makedirs(risk, exist_ok=True)
        with open(logs[-1], "rb") as f:
            f.seek(max(0, os.path.getsize(logs[-1]) - C.LIMITS_TAIL_BYTES))
            tail = f.read()
        with open(os.path.join(risk, os.path.basename(logs[-1])), "wb") as f:
            f.write(tail)


def stage(page: str, root: str) -> str:
    """A status folder under `root` holding `page`'s data in this folder's
    template (the full page) and its light copy. Returns the dashboard folder."""
    sys.path.insert(0, HERE)
    import imm_dashboard
    import imm_dashboard_light as light
    from imm_dashboard_serve import read_shared
    status = os.path.join(root, "incentive-mm")
    dash = os.path.join(status, "dashboard")
    os.makedirs(dash)
    model, _old = light.open_page(read_shared(page).decode("utf-8"))
    full = os.path.join(dash, "imm_dashboard.html")
    with open(full, "w", encoding="utf-8", newline="") as f:
        f.write(imm_dashboard.render(model))
    with open(full, encoding="utf-8") as f:
        model, shell = light.open_page(f.read())
    try:                                                # the review's cards and scoreboard, as the live copy carries them
        import imm_dash_cards
        seed_cards(page, status, dash)
        quiet = lambda _m: None                         # noqa: E731
        model["cards"] = dict(imm_dash_cards.cards(dash, say=quiet) or {}, **imm_dash_cards.scoreboard(dash, say=quiet))
    except Exception as e:                              # noqa: BLE001
        print(f"  (no review cards: {type(e).__name__}: {e})")
    del STAGED[:]
    c = model.get("cards") or {}
    STAGED.extend(sorted(k for k, v in c.items() if v)
                  + [f"{k}.{x}" for k, x in (("fam", "series"), ("tax", "rules")) if (c.get(k) or {}).get(x)])
    light.write_light(model, dash, shell)
    src = os.path.join(os.path.dirname(os.path.dirname(page)), "status_incentive_mm.json")
    if os.path.exists(src):
        shutil.copyfile(src, os.path.join(status, "status_incentive_mm.json"))
    return dash


def run(page: str, keep: bool = False, out=print) -> int:
    exe = browser()
    if not exe:
        out("no Chrome or Edge on this box: nothing checked")
        return 2
    if not os.path.exists(page):
        out(f"no page at {page}: nothing checked")
        return 2
    import imm_dashboard_serve as serve
    root = tempfile.mkdtemp(prefix="imm_dash_check_")
    srv = None
    fails = 0
    try:
        dash = stage(page, root)
        staged = STAGED[:]
        serve._log_path = os.path.join(root, "serve.log")
        srv = serve.make_server(dash, 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        for kind, path in (("light", "/imm_dashboard.html"), ("full", "/imm_dashboard_full.html")):
            for view, w, h in VIEWS:
                marks, bad, n = check_view(exe, base + path, view, kind, w, h, root)
                fails += bool(bad)
                out(f"{'FAIL' if bad else 'ok  '} {kind:5s} {view:7s} sections {marks['sections']}, folded {marks['folded']}"
                    + ("" if n == 1 else f" (look {n}: its parts were still on their way before)")
                    + ("" if not bad else ": " + "; ".join(bad)))
        out(f"the light copy's cards: {', '.join(staged) or 'none'}")
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        if keep:
            out(f"kept {root}")
        else:
            shutil.rmtree(root, ignore_errors=True)
    out("PASS: the page's script drew every view" if not fails else f"FAIL: {fails} view(s)")
    return 1 if fails else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--page", default=os.path.join(
        os.environ.get("IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm"),
        "dashboard", "imm_dashboard.html"))
    ap.add_argument("--keep", action="store_true", help="leave the temp folder for a look")
    a = ap.parse_args(argv)
    return run(a.page, a.keep)


if __name__ == "__main__":
    sys.exit(main())
