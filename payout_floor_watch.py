#!/usr/bin/env python3
"""payout_floor_watch.py -- watch for Kalshi's liquidity payout minimum moving from
$1.00 to $0.01 (Jack 2026-12-10: "kalshi confirmed that the $1 min threshold will go
away and be $0.01. it hasnt happened yet but this is an FYI to keep an eye on it and
make sure my systems and strategy adjust correspondingly").

THE RULE TODAY. A market's liquidity reward for one program period is paid only when it
reaches $1.00: the 37,816 liquidity credits on the ledger through 2026-12-06 are all
$1.00 or more. Much of the IMM is built on that cliff -- the bot's PAYOUT_FLOOR_DOLLARS
and the bars set over it, the floor boosts, the wave floor checks, the recon. What
changes on the day it moves, and who decides what: the switch plan, PLAN below
(the review's moat folder: private, so its $ figures stay off the public repo).

SIX CHECKS, once a day (task "KL payout-floor watch"):
  credits    the recon's ledger (reward_credits.csv, read from Kalshi's credit list
             every morning since 2026-12-26): a LIQUIDITY credit under $1.00 is proof
             the new minimum is live. Status "confirmed".
  spec       Kalshi's OpenAPI spec: a field added to IncentiveProgram or
             IncentiveSchedule, a new incentive / reward path, or wording about a
             payout minimum in them. Status "signal".
  changelog  the API changelog's RSS feed: an entry about incentives that speaks of a
             minimum, a threshold or payouts. "signal".
  programs   live GET /incentive_programs records: a key the spec did not have on
             2026-12-10. "signal".
  notices    the exchange's public folder of filings and notices: a document posted after
             the 2026-12-15 amendment that brings the $0.01 minimum in, which takes effect
             "upon exchange notice", on or after 2026-12-31. It is read by NAME: liquidity,
             LIP, incentive, reward or payout (2026-12-30: a notice that does not say
             "liquidity" was missed before), less the deposit and volume programs. "signal".
  filings    the CFTC's list of KalshiEX rule filings (review R-261226-14): the rewards
             program itself runs only to LIP_ENDS unless Kalshi files again. A Liquidity
             Incentive Program filing newer than LIP_FILING, that filing withdrawn or
             stayed, or none on file LIP_NOTICE_DAYS days before the end. Emailed, and never
             a sign of the $0.01 minimum: the status does not move.
IMM_PAYOUT_FLOOR_CHECKS (comma list) runs only the checks it names.
The credits check is as fresh as the ledger's last pull (imm_reward_recon.py, 07:50 ET;
this runs at 09:20); the status file says how fresh.

A new finding emails Jack once; the state is payout_floor_watch.json in the IMM's
run-logs folder. payout_floor_status.json says "watching", "signal" or "confirmed" for
the 04:30 review (imm_review.py section 6f). A check that fails BLIND_AFTER runs in a
row emails once that the watch is blind, and again only after it has worked between.
A failed send leaves its findings unsent, so the next run sends them.

Once the notice names a time, `python payout_floor.py set --at ...` starts the $0.01 rule in
the bot and the reports (that file's docstring); nothing here starts it.

  python payout_floor_watch.py            run the checks; email what is new
  python payout_floor_watch.py --dry      run the checks; print the email; change nothing
  python payout_floor_watch.py --status   print the status file
  python payout_floor_watch.py --retire   after the switch plan has run: status "retired",
                                          and the daily run reads only the filings
"""
from __future__ import annotations

import argparse
import csv
import html as _html
import json
import os
import re
import smtplib
import sys
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import quote
from xml.etree import ElementTree as ET

import alert_html as ah

KL = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.environ.get("IMM_STATUS_DIR", os.path.join(KL, "run-logs", "incentive-mm"))
STATE_PATH = os.path.join(STATUS_DIR, "payout_floor_watch.json")
STATUS_PATH = os.path.join(STATUS_DIR, "payout_floor_status.json")
LEDGER_PATH = os.path.join(STATUS_DIR, "reward_credits.csv")
PLAN = "run-logs/incentive-mm/daily_review/moat/payout_floor_switch.md"   # private: run-logs is git-ignored
TASK = "KL payout-floor watch"

SPEC_URL = "https://docs.kalshi.com/openapi.yaml"
RSS_URL = "https://docs.kalshi.com/changelog/rss.xml"
NOTICES_URL = "https://kalshi-public-docs.s3.amazonaws.com/?list-type=2&prefix=regulatory/notices/"
NOTICES_SINCE = "2026-12-16"  # the 12/15 amendment is known; what is posted after it is not
FILINGS_URL = "https://www.cftc.gov/IndustryOversight/IndustryFilings/TradingOrganizationRules?Organization=KEX"
# The Liquidity Incentive Program's own filing as of 2026-12-29: rules12152670719.pdf,
# received 12/15, runs the program to June 1, 2027. A newer one: read it, then set these.
LIP_FILING, LIP_FILED, LIP_ENDS = "70269", "2026-12-15", "2027-06-01"
LIP_NOTICE_DAYS = 7
UA = "Mozilla/5.0 (compatible; KL-payout-floor-watch)"
TIMEOUT = 30

OLD_FLOOR = 1.00              # the exchange minimum to 2026-12 (37,816 liquidity credits, none under it)
NEW_FLOOR = 0.01              # what Kalshi told Jack it becomes; the date is not known
BLIND_AFTER = 3               # failed runs of one check in a row before the "blind" email
LEDGER_STALE_DAYS = 3         # a ledger older than this: the credits check is only that fresh
SEND_TRIES = 3

ALL_CHECKS = ("credits", "spec", "changelog", "programs", "notices", "filings")
_named = [c.strip() for c in os.environ.get("IMM_PAYOUT_FLOOR_CHECKS", "").split(",") if c.strip()]
CHECKS = tuple(c for c in ALL_CHECKS if not _named or c in _named)
RETIRED_CHECKS = ("filings",)  # what a retired watch goes on reading
NOTICE_RX = re.compile(r"liquidity|(?<![A-Za-z])LIP(?![A-Za-z])|incentive|reward|payout", re.I)
# Kalshi's other reward programs, which post to the same folder (four documents 9/15-12/15).
NOTICE_NOT_RX = re.compile(r"deposit and trading|volume incentive", re.I)

# The spec's incentive objects as they stood on 2026-12-10 (docs.kalshi.com/openapi.yaml).
KNOWN_PROGRAM_FIELDS = frozenset({
    "id", "market_id", "market_ticker", "series_ticker", "event_ticker", "incentive_type",
    "incentive_description", "start_date", "end_date", "period_reward", "paid_out",
    "discount_factor_bps", "target_size_fp", "max_reward_per_account"})
KNOWN_SCHEDULE_FIELDS = frozenset({
    "series_ticker", "series_title", "series_category", "event_ticker", "event_title",
    "incentive_type", "source", "reward", "window_days", "description", "all_markets",
    "posted_ts", "updated_ts", "discount_factor_bps", "target_size_fp", "ends"})
SCHEMA_FIELDS = {"IncentiveProgram": KNOWN_PROGRAM_FIELDS, "IncentiveSchedule": KNOWN_SCHEDULE_FIELDS}
KNOWN_INCENTIVE_PATHS = frozenset({"/incentive_programs", "/incentive_schedules", "/dlp_programs"})
PATH_RX = re.compile(r"incentive|reward|payout|rebate|dlp", re.I)

# Wording that names a payout minimum, in a field name or a description.
FLOOR_WORDS_RX = re.compile(
    r"min(?:imum)?[\s_-]*(?:payout|reward|credit|accrual|amount)"
    r"|(?:payout|reward|credit)s?[\s_-]*(?:minimum|min\b|threshold|floor)"
    r"|(?:below|under|less than)\s+\$\s*1(?:\.00)?\b", re.I)
# A changelog entry counts when it is about incentives AND speaks of a minimum or payouts.
INCENTIVE_RX = re.compile(r"incentive|liquidity (?:reward|program)|rewards? program|market[- ]maker", re.I)
MINIMUM_RX = re.compile(r"minimum|threshold|\bfloor\b|\bat least\b|\$\s*0?\.01\b|\$\s*1(?:\.00)?\b|payout",
                        re.I)
_TAG_RX = re.compile(r"<[^>]+>")
LIP_RX = re.compile(r"liquidity incentive program", re.I)
NOT_LIP_RX = re.compile(r"component legs|combo|market[- ]making", re.I)
PULLED_RX = re.compile(r"withdraw|stay|disapprov|object|reject", re.I)


def log(msg: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    print(f"{stamp} {msg}".encode("ascii", "replace").decode("ascii"), flush=True)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _brief(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"[:300]


def _plain(text: str) -> str:
    return " ".join(_html.unescape(_TAG_RX.sub(" ", text or "")).split())


def finding(check: str, key: str, level: str, title: str, detail: str = "") -> dict:
    return {"check": check, "key": key, "level": level, "title": title, "detail": detail}


# ---------------------------------------------------------------- the checks

def check_credits(path: Optional[str] = None, floor: float = OLD_FLOOR) -> Tuple[List[dict], dict]:
    """Liquidity credits on the recon's ledger under `floor`: the proof. Volume credits
    were never floored (the 3 on the ledger are $0.30-0.60), so they never count."""
    path = path or LEDGER_PATH
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if rows and not {"credit_date", "amount", "kind"} <= set(rows[0]):
        raise ValueError(f"ledger columns changed: {sorted(rows[0])}")
    liq = [r for r in rows if str(r.get("kind") or "").strip().lower().startswith("liq")]
    through = max((r.get("credit_date") or "" for r in rows), default="")
    under = []
    for r in liq:
        try:
            amt = float(r.get("amount") or "")
        except ValueError:
            continue
        if amt < floor - 1e-9:
            under.append((r.get("credit_date") or "", r.get("event_ticker") or "", amt))
    info = {"ledger_through": through, "liquidity_credits": len(liq), "under_floor": len(under)}
    if not under:
        return [], info
    under.sort()
    first = under[0][0]
    smallest = min(a for _, _, a in under)
    ex = "; ".join(f"{t} ${a:.2f} ({d})" for d, t, a in under[:5])
    return [finding("credits", "credits:under-floor", "confirmed",
                    f"{len(under)} liquidity credit(s) under ${floor:.2f} on the ledger, the first on {first}",
                    f"smallest ${smallest:.2f}; {ex}; ledger through {through}")], info


def check_spec(text: str) -> List[dict]:
    """New fields on the incentive objects, new incentive paths, and payout-minimum wording
    in either, against the spec of 2026-12-10."""
    import yaml
    doc = yaml.safe_load(text)
    if not isinstance(doc, dict) or not isinstance(doc.get("paths"), dict) \
            or not isinstance((doc.get("components") or {}).get("schemas"), dict):
        raise ValueError("not the OpenAPI document (no paths / components.schemas)")
    schemas, paths = doc["components"]["schemas"], doc["paths"]
    out: List[dict] = []

    def wording(where: str, obj) -> None:
        blob = yaml.safe_dump(obj, sort_keys=True)
        for w in sorted({m.group(0).lower() for m in FLOOR_WORDS_RX.finditer(blob)}):
            out.append(finding("spec", f"spec:wording:{where}:{w}", "signal",
                               f"the spec's {where} now says \"{w}\"", _plain(blob)[:300]))

    for name, known in SCHEMA_FIELDS.items():
        sc = schemas.get(name)
        if not isinstance(sc, dict):
            out.append(finding("spec", f"spec:schema-gone:{name}", "signal",
                               f"the spec no longer has {name}",
                               "renamed or restructured: read the spec's incentive section"))
            continue
        props = sc.get("properties") or {}
        for field in sorted(set(props) - known):
            desc = _plain(str((props.get(field) or {}).get("description") or ""))
            out.append(finding("spec", f"spec:field:{name}.{field}", "signal",
                               f"new field {name}.{field}", desc[:300]))
        wording(name, sc)
    for p in sorted(paths):
        if PATH_RX.search(p) and p not in KNOWN_INCENTIVE_PATHS:
            ops = paths[p] if isinstance(paths[p], dict) else {}
            summ = "; ".join(f"{m.upper()}: {(o or {}).get('summary', '')}" for m, o in ops.items()
                             if isinstance(o, dict))
            out.append(finding("spec", f"spec:path:{p}", "signal", f"new path {p}", summ[:300]))
    for p in sorted(KNOWN_INCENTIVE_PATHS & set(paths)):
        wording(p, paths[p])
    return out


def rss_items(text: str) -> List[dict]:
    root = ET.fromstring(text)
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        items.append({"guid": (it.findtext("guid") or it.findtext("link") or title).strip(),
                      "title": title, "desc": (it.findtext("description") or "").strip(),
                      "date": (it.findtext("pubDate") or "").strip(),
                      "link": (it.findtext("link") or "").strip()})
    return items


def check_changelog(text: str) -> List[dict]:
    items = rss_items(text)
    if not items:
        raise ValueError("the changelog feed has no entries")
    out = []
    for it in items:
        body = _plain(it["title"] + " " + it["desc"])
        if INCENTIVE_RX.search(body) and MINIMUM_RX.search(body):
            out.append(finding("changelog", "changelog:" + it["guid"], "signal",
                               f"changelog {it['date'][:16]}: {_plain(it['title'])[:140]}",
                               (body[:400] + (f" ({it['link']})" if it["link"] else ""))))
    return out


def check_programs(records: List[dict]) -> List[dict]:
    if not records:
        raise ValueError("no incentive programs returned")
    sample: Dict[str, object] = {}
    for r in records:
        for k, v in (r or {}).items():
            if k not in KNOWN_PROGRAM_FIELDS and k not in sample:
                sample[k] = v
    out = []
    for k in sorted(sample):
        floorish = bool(FLOOR_WORDS_RX.search(k)) or k.lower().startswith("min")
        out.append(finding("programs", f"programs:key:{k}", "signal",
                           f"program records carry a new key \"{k}\""
                           + (" (it reads like a payout minimum)" if floorish else ""),
                           f"e.g. {k} = {json.dumps(sample[k], default=str)[:160]}"))
    return out


def read_notices(fetch: Callable[[str], str]) -> List[Tuple[str, str]]:
    """[(posted, key)] of every document in Kalshi's public notices folder, all pages."""
    out, token = [], ""
    for _ in range(20):
        root = ET.fromstring(fetch(NOTICES_URL + (f"&continuation-token={quote(token, safe='')}" if token else ""))
                             .encode("utf-8"))
        ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
        for c in root.findall(f"{ns}Contents"):
            out.append((c.findtext(f"{ns}LastModified") or "", c.findtext(f"{ns}Key") or ""))
        token = root.findtext(f"{ns}NextContinuationToken") or ""
        if not token:
            break
    return out


def check_notices(rows: List[Tuple[str, str]]) -> List[dict]:
    if not rows:
        raise ValueError("Kalshi's notices folder lists nothing")
    return [finding("notices", f"notices:{key}@{posted[:10]}", "signal",
                    f"Kalshi posted \"{key.rsplit('/', 1)[-1]}\" on {posted[:10]}",
                    "read it for the date the $0.01 minimum starts and whether running periods are covered: "
                    + NOTICES_URL.split("?")[0] + quote(key))
            for posted, key in sorted(rows)
            if posted[:10] >= NOTICES_SINCE and NOTICE_RX.search(key.rsplit("/", 1)[-1])
            and not NOTICE_NOT_RX.search(key.rsplit("/", 1)[-1])]


def filing_rows(text: str) -> List[dict]:
    """The CFTC list's KalshiEX rows: {id, title, received, status}, dates as YYYY-MM-DD."""
    out = []
    for tr in re.findall(r"<tr\b.*?</tr>", text or "", re.S | re.I):
        c = [_plain(td) for td in re.findall(r"<td\b.*?</td>", tr, re.S | re.I)]
        link = re.search(r"TradingOrganizationRules/(\d+)", tr)
        if len(c) < 4 or c[0] != "KEX" or not link:
            continue
        try:
            got = datetime.strptime(c[2], "%m/%d/%Y").strftime("%Y-%m-%d")
        except ValueError:
            raise ValueError(f"the filing list's dates changed: {c[2][:40]!r}") from None
        out.append({"id": link.group(1), "title": c[1], "received": got, "status": c[3]})
    return out


def check_filings(rows: List[dict], today: Optional[date] = None) -> List[dict]:
    """News about the program's own term: a newer filing, the standing one pulled, or none on
    file as the term runs out. The combo-leg and market-maker programs are not it."""
    if not rows:
        raise ValueError("the CFTC list shows no KalshiEX filing")
    today = today or datetime.now(timezone.utc).date()
    lip = [r for r in rows if LIP_RX.search(r["title"]) and not NOT_LIP_RX.search(r["title"])]
    page = FILINGS_URL.split("?")[0] + "/"
    out = []
    newer = [r for r in lip if r["received"] >= LIP_FILED and int(r["id"]) > int(LIP_FILING)]
    for r in newer:
        out.append(finding("filings", f"filings:{r['id']}", "filing",
                           f"Kalshi filed \"{r['title'][:120]}\" with the CFTC on {r['received']}",
                           "read it for the program's new end date, the payout minimum and who is left out, then set "
                           f"LIP_FILING, LIP_FILED and LIP_ENDS in payout_floor_watch.py: {page}{r['id']}"))
    for r in lip:
        if r["id"] == LIP_FILING and PULLED_RX.search(r["status"]):
            out.append(finding("filings", f"filings:{r['id']}:{r['status'].lower()}", "filing",
                               f"the filing that runs the rewards program to {LIP_ENDS} is now \"{r['status']}\"",
                               f"the terms before it ended on January 1, 2027: {page}{r['id']}"))
    if not newer and today >= date.fromisoformat(LIP_ENDS) - timedelta(days=LIP_NOTICE_DAYS):
        out.append(finding("filings", f"filings:none-on-file:{LIP_ENDS}", "filing",
                           f"no filing extends it past {LIP_ENDS}",
                           f"nothing newer than {LIP_FILED} on the CFTC's list: ask Kalshi whether it goes on; "
                           + FILINGS_URL))
    return out


# ---------------------------------------------------------------- reads

def http_get(url: str) -> str:
    """The page as text, UTF-8 when the server names no charset: docs.kalshi.com serves the
    spec as bare text/yaml, which requests reads as Latin-1 (an em dash became \\x80 and
    the YAML parser refused it, 2026-12-10)."""
    import requests
    r = requests.get(url, headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    if "charset=" not in (r.headers.get("content-type") or "").lower():
        return r.content.decode("utf-8", errors="replace")
    return r.text


def read_programs() -> List[dict]:
    import kalshi_reads
    js = kalshi_reads.kalshi_get("/incentive_programs", {"status": "active", "limit": 1000})
    return js.get("incentive_programs") or []


def run_checks(fetch: Callable[[str], str] = http_get,
               programs: Callable[[], List[dict]] = read_programs,
               ledger: Optional[str] = None,
               checks: Optional[Tuple[str, ...]] = None) -> Tuple[List[dict], Dict[str, str], dict]:
    """(findings, {check: error}, info). One failed check never costs the others."""
    checks = CHECKS if checks is None else checks
    findings: List[dict] = []
    errors: Dict[str, str] = {}
    info: dict = {}
    if "credits" in checks:
        try:
            f, info = check_credits(ledger)
            findings += f
        except Exception as e:  # noqa: BLE001
            errors["credits"] = _brief(e)
    for name, fn in (("spec", lambda: check_spec(fetch(SPEC_URL))),
                     ("changelog", lambda: check_changelog(fetch(RSS_URL))),
                     ("programs", lambda: check_programs(programs())),
                     ("notices", lambda: check_notices(read_notices(fetch))),
                     ("filings", lambda: check_filings(filing_rows(fetch(FILINGS_URL))))):
        if name not in checks:
            continue
        try:
            findings += fn()
        except Exception as e:  # noqa: BLE001
            errors[name] = _brief(e)
    return findings, errors, info


# ---------------------------------------------------------------- state

def load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _stale(through: str, now: datetime) -> Optional[bool]:
    try:
        d = datetime.strptime(through, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return (now - d).total_seconds() > LEDGER_STALE_DAYS * 86400


def decide(state: dict, findings: List[dict], errors: Dict[str, str], info: dict,
           now: Optional[datetime] = None) -> Tuple[dict, List[dict], List[str], dict]:
    """(new state, the findings new this run, the checks gone blind this run, the status)."""
    now = now or datetime.now(timezone.utc)
    iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    st = json.loads(json.dumps(state or {}))
    known: Dict[str, dict] = st.setdefault("findings", {})
    streak: Dict[str, int] = st.setdefault("fail_streak", {})
    blind_sent: Dict[str, str] = st.setdefault("blind_sent", {})
    new: List[dict] = []
    for f in findings:
        if f["key"] in known:
            known[f["key"]]["last_seen"] = iso
        else:
            known[f["key"]] = dict(f, first_seen=iso, last_seen=iso)
            new.append(known[f["key"]])
    blind_now: List[str] = []
    for c in CHECKS:
        if c in errors:
            streak[c] = int(streak.get(c, 0)) + 1
            if streak[c] >= BLIND_AFTER and c not in blind_sent:
                blind_sent[c] = iso
                blind_now.append(c)
        else:
            streak[c] = 0
            blind_sent.pop(c, None)
    st["last_errors"] = dict(errors)
    st["last_run"] = iso
    if info.get("ledger_through"):
        st["ledger_through"] = info["ledger_through"]
    allf = sorted(known.values(), key=lambda f: (f.get("first_seen") or "", f["key"]))
    level = next((lv for lv in ("confirmed", "signal") if any(f["level"] == lv for f in allf)), "watching")
    lead = [f for f in allf if f["level"] == level]
    through = st.get("ledger_through") or ""
    status = {
        "status": level,
        "since": lead[0]["first_seen"] if lead else None,
        "updated": iso,
        "old_floor": OLD_FLOOR, "new_floor": NEW_FLOOR,
        "ledger_through": through or None,
        "ledger_stale": _stale(through, now),
        "findings": [{k: f.get(k) for k in ("key", "check", "level", "title", "first_seen")} for f in allf],
        "blind_checks": [c for c in CHECKS if int(streak.get(c, 0)) >= BLIND_AFTER],
        "last_errors": dict(errors),
        "plan": PLAN, "task": TASK,
    }
    return st, new, blind_now, status


def unmark(st: dict, new: List[dict], blind_now: List[str]) -> None:
    """A send failed: forget this run's new findings and blind marks, so the next run sends them."""
    for f in new:
        st.get("findings", {}).pop(f["key"], None)
    for c in blind_now:
        st.get("blind_sent", {}).pop(c, None)


# ---------------------------------------------------------------- the email

def render(new: List[dict], blind_now: List[str], status: dict, errors: Dict[str, str]) -> Tuple[str, str, str]:
    """(subject, plain text, HTML). ASCII subject and text: the task console is cp1252."""
    conf = [f for f in new if f["level"] == "confirmed"]
    if conf:
        subject = (f"Kalshi payout floor CHANGED: liquidity credits under ${OLD_FLOOR:.2f} are being paid "
                   f"({conf[0]['title']})")
        tone, head = "bad", "Kalshi now pays liquidity credits under $1.00: the switch plan runs today"
    elif new and all(f["level"] == "filing" for f in new):
        subject = f"Kalshi rewards program: {new[0]['title']}" + (f" (+{len(new) - 1} more)" if new[1:] else "")
        tone, head = "amber", "The CFTC list has news on how long Kalshi's rewards program runs"
    elif new:
        signs = [f for f in new if f["level"] == "signal"]
        checks = ", ".join(sorted({f["check"] for f in signs}))
        subject = f"Kalshi payout floor: {len(signs)} new sign(s) of the ${NEW_FLOOR:.2f} minimum ({checks})"
        tone, head = "amber", "Kalshi has started to show the $0.01 payout minimum"
    else:
        subject = (f"Kalshi payout floor watch is blind: {', '.join(blind_now)} failed "
                   f"{BLIND_AFTER} runs running")
        tone, head = "muted", "The payout-floor watch cannot read part of what it watches"
    lines = [head, ""]
    for f in new:
        lines.append(f"- [{f['check']}] {f['title']}")
        if f.get("detail"):
            lines.append(f"    {f['detail']}")
    for c in blind_now:
        lines.append(f"- [{c}] failing {BLIND_AFTER} runs running: {errors.get(c, '?')}")
    lines += ["", f"Status: {status['status']} (ledger through {status.get('ledger_through') or 'n/a'}).",
              "Once Kalshi names a time: python payout_floor.py set --at <time with zone> (no restart).",
              f"What changes and who decides: {PLAN} (KL folder).",
              f"Task \"{TASK}\"; state {os.path.basename(STATE_PATH)} in the IMM run-logs."]
    text = "\n".join(lines).encode("ascii", "replace").decode("ascii")
    rows = [[ah.esc(f["check"]), ah.esc(f["title"]), ah.esc(f.get("detail") or "")] for f in new]
    rows += [[ah.esc(c), ah.esc(f"failing {BLIND_AFTER} runs running"), ah.esc(errors.get(c, "?"))]
             for c in blind_now]
    sub = (f"Status {ah.esc(status['status'])}; ledger through "
           f"{ah.esc(status.get('ledger_through') or 'n/a')}"
           + (" (over 10 days old: the credits check is only that fresh)"
              if status.get("ledger_stale") else ""))
    html = ah.page(
        ah.headline(ah.esc(head), tone=tone, sub_html=sub),
        ah.h("New this run", len(rows)),
        ah.table(["Check", "What", "Detail"], rows, widths={0: "80px"}),
        ah.note("What changes on the day and who decides what: " + ah.code(PLAN)
                + " (KL folder). The bot and the reports keep the $1.00 rule until "
                + ah.code("python payout_floor.py set --at <time with zone>") + " is run; no restart."),
        ah.note(f"Task {ah.esc(TASK)}; state {ah.esc(os.path.basename(STATE_PATH))} and "
                f"{ah.esc(os.path.basename(STATUS_PATH))} in the IMM run-logs folder."))
    return subject[:200], text, html


def send(subject: str, text: str, html: str, tries: int = SEND_TRIES) -> bool:
    frm = os.environ.get("ALERT_EMAIL_FROM", "")
    pw = os.environ.get("ALERT_EMAIL_PASSWORD", "")
    to = os.environ.get("ALERT_EMAIL_TO", "") or frm
    if not frm or not pw:
        log("email not configured (ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD): not sent")
        return False
    msg = MIMEMultipart("alternative")
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    msg["Subject"], msg["From"], msg["To"] = subject, frm, to
    recipients = [r.strip() for r in to.split(",") if r.strip()]
    for i in range(tries):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
                server.login(frm, pw)
                server.sendmail(frm, recipients, msg.as_string())
            return True
        except Exception as e:  # noqa: BLE001
            log(f"send failed ({i + 1}/{tries}): {_brief(e)}")
            if i + 1 < tries:
                time.sleep(30 * (i + 1))
    return False


# ---------------------------------------------------------------- main

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry", action="store_true", help="run the checks and print the email; change nothing")
    ap.add_argument("--status", action="store_true", help="print the status file and exit")
    ap.add_argument("--retire", action="store_true",
                    help="the switch plan has run: mark the status retired (the review stops asking); "
                         "the task stays, for the rewards program's CFTC filings")
    a = ap.parse_args(argv)
    if a.status:
        print(json.dumps(load_json(STATUS_PATH, {"status": "never run"}), indent=1))
        return 0
    if a.retire:
        prev = load_json(STATUS_PATH, {}) or {}
        save_json(STATUS_PATH, dict(prev, status="retired", retired_from=prev.get("status"),
                                    updated=_now_iso(), plan=PLAN, task=TASK))
        log(f"retired (was {prev.get('status')}); the task \"{TASK}\" goes on reading {', '.join(RETIRED_CHECKS)}")
        return 0
    was = load_json(STATUS_PATH, {}) or {}
    retired = was.get("status") == "retired"
    checks = tuple(c for c in CHECKS if c in RETIRED_CHECKS) if retired else CHECKS
    if not checks:
        log(f"retired: the switch plan has run; nothing to watch (delete the task \"{TASK}\")")
        return 0
    findings, errors, info = run_checks(checks=checks)
    for c in checks:
        log(f"{c}: " + (f"FAILED {errors[c]}" if c in errors
                        else f"{sum(1 for f in findings if f['check'] == c)} finding(s)"))
    if info:
        log(f"ledger through {info.get('ledger_through')}: {info.get('liquidity_credits')} liquidity "
            f"credits, {info.get('under_floor')} under ${OLD_FLOOR:.2f}")
    st, new, blind_now, status = decide(load_json(STATE_PATH, {}), findings, errors, info)
    if retired:
        status = dict(status, status="retired", retired_from=was.get("retired_from"))
    if new or blind_now:
        subject, text, html = render(new, blind_now, status, errors)
        if a.dry:
            print(subject)
            print(text)
            return 0
        if send(subject, text, html):
            log(f"emailed: {subject}")
        else:
            unmark(st, new, blind_now)
            log("NOT emailed: the next run sends it again")
    else:
        log(f"nothing new; status {status['status']}")
    if a.dry:
        log(f"dry: status would be {status['status']}; nothing written")
        return 0
    save_json(STATE_PATH, st)
    save_json(STATUS_PATH, status)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:            # noqa: BLE001 -- the task log keeps the trace
        log("payout_floor_watch crashed:\n" + traceback.format_exc())
        sys.exit(1)
