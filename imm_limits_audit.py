#!/usr/bin/env python3
"""IMM LIMITS AUDIT: an independent, read-only check of what the IMM has resting and
held on Kalshi against the limits its own config files set.

WHY (2026-12-05). On 12/04 06:12Z a hand restore left two wave-list entries without
bid_max / ask_min (KXDPRESPRIMARY-28DC-WMOO, -28NJ-JTAL; their stop already past). The
bot skipped them, they fell to the plain path, and from its 12:04Z restart they rested
40-320 a side -- asks at 96-97c a contract, past their wave's 90c side cap -- for 31
hours, until Jack saw it on the wave page (12/05 19:46Z). Every check that existed ran
inside the bot, on the bot's own reading of the same files. This script reads those
files itself, reads the IMM's orders and positions from Kalshi, and reports where the
two disagree. It does not import incentive_mm (a bug there cannot hide itself here) and
never writes to Kalshi.

RULES. Each restates one of the bot's own rules; the comment at each check names where
that rule lives in incentive_mm.py. Knob values come from the running bot's
config_history record (imm_launcher_env.bot_record), else the code's defaults (KNOBS).
  halt          STATUS_DIR/HALT exists: no IMM order rests (the cycle cancels all, idles).
  hand_stop     market_stop.json (any market) or crypto_event_stop.json (KX<coin>EVENT
                strikes): no IMM order while the market's "until" is ahead, not even a
                close.
  unwind_only   STATUS_DIR/UNWIND_ONLY exists: every order closes. A live wave entry is
                exempt while UNWIND_ONLY_EXCEPT_WAVES exists too; a cheap-side book is not.
  waves_unwind  STATUS_DIR/UNWIND_ONLY_WAVES exists: a live wave entry the switch covers
                closes only. Covered: no wave_added, or one no later than the switch
                file's mtime; a newer wave's market while its position cost over $250
                (WAVE_UNWIND_MIN_USD; THE UNWIND LINE IN DOLLARS below), or is 300+
                contracts (WAVE_UNWIND_MIN_CONTRACTS) where its cost is not known or the
                running bot has no $ line, but for the bids of a long on a person the
                bot is buying back (THE CANDIDATE UNWIND below).
  past_stop     a list entry whose stop has passed: the stop is its cutoff, so closes only.
  skipped_entry a wave-list entry the bot cannot load (no stop anywhere, not an object,
                or -- with IMM_PVD_NO_LIMITS_OFF=0 -- no limits) falls to the plain path in
                its event: any order there is the 12/04 leak's shape.
  no_limits     a live wave entry without bid_max / ask_min loads OFF both sides: closes
                only.
  side_off      a live wave entry's side sized 0 is OFF: that side closes only.
  position_cap  a live wave entry: position + resting bids <= bid_size x k, and
                -position + resting asks <= ask_size x k, where
                k = max_position / max(size, bid_size, ask_size); first in dollars, against
                the bot's $ cap on the market (DOLLAR BASIS below).
  cheap_book    a live cheap-side book: its own side at its px or cheaper -- a whole-cent
                px on a sub-penny book may move up inside its own cent (under px + 1c)
                keeping the entry's dollars, (position + resting) x price <= size x px --
                with position + resting <= its size; the other side closes only.
"Closes only" allows, on the side that reduces the position, resting orders that come to
no more than the position (+ --tol); nothing on the other side; nothing while flat.

WAVE UNWIND AT FULL SIZE (Jack 2026-12-05: "when unwinding market waves, if the new quote
is <50c then can rest full size, not just the size to unwind"). Under waves_unwind, when
every order on the reducing side costs under the bot's cost line (a bid's YES price, an
ask's 100 - YES; default 50c), that side may rest up to the larger of the position and
the side's own size as pvd_side_sizes gives it (bid_size / ask_size; flip_through: + the
position; flip_to_flat: max(size, position)). Never on an OFF side, never under bot-wide
UNWIND_ONLY (without UNWIND_ONLY_EXCEPT_WAVES), never past the stop. The bot also requires
the market to be in its selection and the price to pass the side's guard and fair caps;
the audit can't see those, so it allows the size wherever the switch covers a live entry
(looser there, never a false alarm). The cost line comes from what the RUNNING bot has:
its config_history row's code:WAVE_UNWIND_FULL_*_C, else the knob in incentive_mm.py's
source (the launcher's IMM_ value, else its default), else 0 = the rule is not in the bot.

THE UNWIND LINE IN DOLLARS (Jack 2027-01-01: "instead of a contract threshold e.g. 300,
make it a dollar threshold of > $250"). The cost is the account's position x the bot's own
average price (imm_state.json own_avg: a long x the average, a short x 100 - it), as the
bot's wave_held_usd. The line is what the RUNNING bot has: its config_history row's
code:WAVE_UNWIND_MIN_USD; a record without that name is a bot from before the rule (the
contract line); with no record at all, the launcher's IMM_ value, else the default. With no
imm_state.json no cost is known: the contract line. When it is there and can't be read, a
newer wave's held market is not judged under waves_unwind that run (the row's
wave_unwind.cost says "unread"): never a false alarm.

THE CANDIDATE UNWIND (Jack 2026-12-26: "Yes", to "Should I teach the audit about the
candidate buy-back, so it stops flagging these bids?"). While the bot buys back a person it
is far net short, a state it is LONG there bids on like a flat one: its close would add to
the short (incentive_mm._waves_switch_covers, 5f0d6cb). On 12/26 17:12Z that emailed as a
waves_unwind breach: DeSantis in Ohio, long 450 and bidding ~3,500 while net short 8,710. So
on a newer wave's market held long, waves_unwind leaves the bids alone while (1) the bot marks
that person "unwinding" in corr_groups.json, the file under PERSON_UNWIND_MAX_S old (missing,
unreadable or older = nobody), and (2) the account's own positions still come to a net short
on that person, so a mark the bot left on hides nothing. The asks stay under closes-only, a
short is judged as ever, and every other rule reads the market as before. Each run's row
names the people ("person_unwind") and the longs it left alone (cover "person_unwind_long").

THE BOT'S OWN REASON (review R-261226-02; Jack 2026-12-27: "Do 1-5"). The candidate buy-back
emailed as a breach because the bot had an exemption this audit was never taught. The bot now
names each order it rests past a standing limit in limit_exemptions.json (market, rule, side,
reason, its position; incentive_mm._limit_exempt), and before a finding counts as a breach
this reads it. A fresh record (file and row under BOT_EXEMPT_MAX_S old) on the same market,
rule and side, at the account's own position (within BOT_EXEMPT_POS_TOL), makes the finding
a bot_exempt WARNING that names the reason: in the run's row, never in an email. A reason
this audit judges itself (AUDIT_JUDGED: the candidate unwind above, which also asks the
account's own net) stays a breach, and its line says what the bot gave: the bot's word never
loosens a test made here. A missing, stale or unreadable file exempts nothing. The bot records
under waves_unwind only today; every other rule reads as before.
IMM_LIMITS_AUDIT_READ_BOT_REASON=0 turns it off.
And a breach email under a rule whose bot code is pinned (BOT_RULE_CODE) says whether that
code still reads as it did when this audit was last matched to it: if it changed, suspect the
audit first. TestBotSourceDrift fails on such a change, so the two are re-read together.

THE KEPT-RUNG BAND. The bot keeps a resting rung while its size is within ATREF_COUNT_TOL
(0.2) of the size it now wants (diff_orders, atref ladder) and replaces it at its TTL
refresh (ORDER_REFRESH_SECS: 1500 s live), so a list that cuts a side leaves the bigger
order up to ~25 minutes (12/05 23:37Z: KXPRESSTATE-MA-28-R rested 22,115 after its bid size
went to 20,000). While every order on a side is younger than the refresh + 5 minutes, the
size bounds (position_cap, the cheap size, "past flat") stretch by that fraction of the
room; an older order is held to the bound itself.

WRITE RACE (review R-261205-07; Jack 2026-12-06: "do ... R-261205-07"). The wave tuner
rewrites an entry's sizes and the bot acts on the file at its next cycle, so a run inside
that gap sees the old, bigger orders against the new, smaller size: on 12/06 two usd-cap
cuts written at 04:46:29Z read as 4 breaches at 04:47:02Z (85,394 resting against a bid
size cut 99,000 -> 36,231), and the bot re-placed at 04:47:19Z. A position_cap, side_off
or waves_unwind finding on a live wave entry is a write_race WARNING, not a breach, when
(1) the run is less than --write-grace-secs (env IMM_LIMITS_AUDIT_WRITE_GRACE_SECS, default
120; 0 turns it off) after the entry's last size write, (2) every order on the side was
placed at or before that write, and (3) where the write recorded the sizes it replaced
(usd_cap / pace_off "pre"), the same finding clears at those sizes. An order placed after
the write still breaches. The write: the newest stamp among the entry fields the tuner
stamps when it changes sizes (STAMP_DICTS / STAMP_STRS), else the list file's mtime.

JOINT WRITE (Jack 2026-12-11, of 11 "IMM LIMITS" emails that day: "Yes, build both").
Check (3) skipped every race where one tuner run changed sizes in two steps. A run stamps
every step with the same time, and the $ cap's "pre" holds the sizes after the run's
cheap pass, not before it. So when the cheap pass turned an ask OFF (its 90c-a-contract
cap, the Dem-primary asks flipping at a 9c/10c touch) and the $ cap re-sized the bid in
the same run, the ask was 0 in "pre" too: the finding "stood at the old sizes" and
counted. 10 of the 11 emails were this, seen 14-49 s after a :01/:16/:31/:46 pass and
gone by the next run. Now a "pre" whose write shares its time with another size stamp
is dropped (entry_written), and (1) + (2) judge the race. A breach the bot does not fix
still shows 5 minutes later, past the grace.

CHEAP LIST WRITE (review R-261211-07; Jack 2026-12-13: "Make the limits audit print the
bot's own size (R-261211-07): yes"). The cheap scan (cheap_scan.py, every hour at :25)
writes the cheap-side list about a minute later, and its $1-floor top-up moves a size each
hour on a market whose period sits at its $1.20 aim (POPVOTEMOV-28NOV07-REP800T899: 10,000
and 15,000 by turns on 12/12). The bot re-places at its next cycle; the :27 run in between
saw the old orders against the new size. Of the 50 cheap_book size findings 12/08 23:27Z -
12/14 00:27Z, 42 were this (the list cut the size 41-69 s before the run, the resting no
more than the size before), among them 4 confirmed emails (12/11 19:27Z
KXHOUSENOM-NY14D-28-COSS, 12/12 20:27Z and 22:27Z POPVOTEMOV, 12/13 01:27Z ECMOV). So every
cheap_book size finding records the list's write ("written", the file's mtime when the
write changed the entry) and "bot_size": the size the list gave when the side's orders were
placed -- the entry the write replaced (list_history.jsonl's listing before its newest,
when the newest is the file's) if every order predates the write, else the size now. And a
cheap_book size finding is a write_race WARNING under WRITE RACE's tests: (1) the run is
under the grace after the write, (2) every order on the side was placed at or before it,
(3) where list_history gives the entry it replaced, the same finding clears at that entry.
An entry the newest write left as it was has no write stamp: its findings stand.
A MARKET THAT JUST JOINED THE LIST (review R-261223-09; Jack 2026-12-26: "1,2,3"). The scan
lists markets the ordinary book already quotes, and until the bot's next cycle that book's
two-sided orders still rest: on 12/23 24 KXLOCALELECTION names joined at the 18:25Z scan,
their asks were from 18:03Z, and the 18:27:01Z run read every one as "the other side of a
cheap-side book"; the bot took them as cheap books at 18:27:34Z. The race was judged on size
findings only; it now covers a side or price finding too, under the same three tests.
BOTH TRIALS' LISTS TOO (2026-12-15, of 4 "breach confirmed" emails overnight 12/14-15, 3 of
them this): ca_ft_trial.py writes run-logs/<its trial>/list_history.jsonl the same way, and
until now the trial lists merged in with no write stamp at all, so every finding on one stood
however fresh the write. The longshot trial rewrites 55 KXTRUMPADMINLEAVE entries every 15
min and pick_rung moves 2-5 of their sizes each run ($10/$20/$25/$30/$40 of risk by turns),
and this audit runs at :02/:17/:32/:47 -- 19-120 s after each write. The three cheap_book
emails of 12/15 were rungs correctly sized for the entry the write had just replaced (RVOU
2,500 at 08:17:02Z, 26 s after the 08:16:36Z write; SDUF 1,600 at 10:47:02Z, 22 s after
10:46:40Z; BPUL 2,000 at 11:32:02Z, 19 s after 11:31:43Z). A rung the bot does NOT fix still
shows past the grace, and one placed AFTER the write still breaches: SBES 1,562 at 08:57:02Z
(placed 08:56:27Z off a 10-minute-old entry, the bot's wake grace freezing its reload)
alerts either way.
IMM_LIMITS_AUDIT_CHEAP_RACE=0 judges cheap-side sizes as before (the fields are still
recorded); --write-grace-secs 0 turns both lists' races off.

DOLLAR BASIS (review R-261216-02; Jack 2026-12-17: "do 1,2, ...", then 2026-12-19: "Do audit
fix and change reward ledger email"). The bot's own limit on a market is dollars, not
contracts: its orders together, both sides, may ADD at most MARKET_USD_CAP ($2,500), or on a
series with its own cap (MARKET_USD_CAP_SERIES; MARKET_USD_CAP_NEAR_SERIES, the higher one a
strike pacing close to $1 steps to) as far as the entry's "usd_max" has stepped
(incentive_mm.market_usd_cap / market_usd_cap_now). The wave tuner turns a $ level into the
entry's bid_size / ask_size at the touch it reads, every 15 minutes, so on a market it sizes
that way ("usd_cap", not released) the contract number moves with the price and the level
while the bot is mid-cycle: on 12/18, 37 of the 38 breaches confirmed and emailed were
position_cap, none resting over $2,500 -- 278 of the day's 370 findings were orders placed
before the list shrank, read 2-5 minutes after it did. So such an entry breaches position_cap
when its orders add more than the dollars the bot allows it (+ 1% and $1; + the kept-rung
band while every order is young), whether or not it is inside its contract number. Past the
contract number but inside the dollars, it is an inside_usd_cap WARNING, recorded with both
numbers and never emailed, when the list's own timing explains it: the list was written under
USD_LIST_SETTLED_S ago, or an order on the side was placed before that write or within
USD_PLACED_AFTER_S of it. Otherwise (a settled list, every order placed well after it) the
contract breach stands: nothing about the list explains the size. That is what two bots at
once looked like from 05:00Z on 12/17. The recorded findings of 12/10-12/19 replayed through
advance and count_day_sightings (which reproduce what the live audit confirmed): dollars
alone first confirm it at 13:07Z, on 8 keys; with this test at 05:17Z, on 163 (206 before);
12/18's 37 and 12/19's 2 go to none. Swept (age 0-1,800 s, after 0-300 s): 900 s keeps 120 of
the 163 and 1,800 s 100, first at 05:42Z; 120 s adds 6-7; after 0 or 120 s reads the same at
300 s.
EVERY WAVE ENTRY (review R-261221-01; Jack 2026-12-26: "1,2,3"). Until then an entry with no
"usd_cap", or a released one, kept the contract test alone, though the bot's $ cap holds every
market it quotes. 12/21's one confirmed breach was that: KXRPRESPRIMARY-28VT-TCAR rested
80,642 at 2.4c ($1,935 of its $2,500) 50 s after the tuner's cheap pass wrote 45,000, and
again at 22:02Z, 52 s after a write. So the dollars now judge every wave entry, and past its
contract number inside them it is the same warning while the list is under USD_LIST_SETTLED_S
old. The older-order half of the test stays with the entries the $ cap sized: on any other a
bot past 5 minutes has had its cycles, and a bigger order left resting is a breach. (An
entry with no size stamp reads as written at the file's mtime, so the tuner's 15-minute
rewrite explains it on one run in three; the other two still confirm a breach.) Replayed on
the recorded findings of 12/18-12/26 (420 judged in contracts): 417 become warnings, 3 stand,
none of them confirmed; 12/17's two bots still leave 800+ standing. The caps
are the running bot's (its config_history row: code:MARKET_USD_CAP, code:MARKET_USD_CAP_SERIES,
code:MARKET_USD_CAP_NEAR_SERIES), else its IMM_ env, else the $2,500 default with no series cap (stricter). A bot running
with no $ cap (0) is judged in contracts. IMM_LIMITS_AUDIT_USD_BASIS=0 turns this off.

EXCHANGE CLOSED (Jack 2026-12-10, of four "IMM LIMITS: ... breaches confirmed" emails at
03:12-03:32 ET: "Yes, build it"). Kalshi closes 03:00-05:00 ET every Thursday (its standard
hours). While it is closed it refuses every place and amend (trading_is_paused) -- cancels
still go -- and nothing fills. On 12/10 the wave lists' 08:00Z passes cut sizes as the
closure began; the bot could not amend down to them and pulled its ~4,600 orders for the
closure at its paced rate (0 resting by 08:33Z), so 18 orders not yet pulled read as
position_cap / cheap_book breaches: 0 fills 07:59-10:05Z, nothing to act on. Each run now
reads GET /exchange/status after the orders and positions, as incentive_mm's
exchange_status_paused reads it (the whole exchange, or the exchange_index of each shard
not trading; every order carries its exchange_index). A finding whose orders all rest on a
shard that is not trading -- any finding, when the whole exchange is not -- is an
exchange_closed WARNING, not a breach: it never alerts, and an unconfirmed clock on it is
dropped, so once trading resumes it needs --confirm-runs runs again (the bot's held writes
go out at the reopen). A breach confirmed (alerted) before the closure stays open as it
was. A status that can't be read judges as before: never a reason to stay quiet.
--closure-check 0 (env IMM_LIMITS_AUDIT_CLOSURE=0) turns it off.

NOT CHECKED (v1): wave entries' price limits (the bot moves them with the book:
pvd_limits, the crypto / FX fair gates), the plain path's family caps, event caps, a
series' news bar (politics_wave_barred: such an entry is checked as live, which is looser,
so it never false-alarms), the Carbon Arc family unwinds. Positions are the ACCOUNT's
(Kalshi), the bot's own book is not on Kalshi: a hand trade in a listed market shows up
as the bot's.

CONFIRMATION. A breach is FLAGGED on the run that first sees it and CONFIRMED when a later
run still sees it (--confirm-runs, default 2, at least --confirm-secs apart, default 120):
the bot needs a cycle to act on a file change, a switch or a fill. Only a confirmed breach
alerts (--alert) and sets exit 1.
CONFIRM GRACE (review R-261209-03; Jack 2026-12-10: "do 2"). A breach a run does not see
stays on file for --confirm-grace-runs more runs (default 12, an hour at every 5 min: the
card's ask, "two sightings within an hour"), its runs counting sightings only, so a breach
that comes and goes confirms on its second sighting inside the hour. Until 12/10 a run that missed it dropped the record and the count
started over: 17 breaches on 14 runs on 12/09 (one wave ask resting 256 lots on 5 runs over
8 hours) and none ever confirmed. Replayed on the day files 12/09 00:02 - 12/10 08:07 ET
(386 runs): grace 0 confirms the 18 the live audit did (all 12/10 03:12-03:32), grace 6 the
same 18, grace 12 those plus side_off KXDPRESPRIMARY-28MD-KHAR ask at 12/09 10:02 (its
sightings 1-4 h apart: 22:17, 02:02, 05:17, 07:32, 09:02, 10:02). A record in its grace is not "seen now": it is not in the
run's confirmed count, the alert's open list or status's exit code, and it is CLEARED only
once it has missed the whole grace. --confirm-grace-runs 0 is the old behaviour exactly.
CONFIRM BY DAY (review R-261210-02; Jack 2026-12-11: "do 3"). A breach that comes back more
slowly than the grace still never confirmed: on 12/10 cheap_book KXSTATE51-29-CO bid_size
rested 50,000 lots at 0.3c against its 40,000, a fresh order each time, at 17:27, 21:27 and
23:27 ET (and 02:27 the next day), so each record cleared before the next sighting and
nothing alerted. So a second path: the same key (rule, ticker, side) seen on
--confirm-day-sightings runs in one ET day (default 3, env IMM_LIMITS_AUDIT_DAY_SIGHTINGS),
however far apart, confirms on the run that reaches it and alerts with the sighting times.
At most once a key an ET day: a key already confirmed that day, by either path, does not
confirm by day again (an email that failed is retried on the next sighting). The count
lives in state.json ("day_sightings": the ET day and each key's runs and times) and starts
over at ET midnight; an exchange_closed warning never counts. Replayed on the day files
12/06 00:40Z - 12/11 13:52Z (1,587 runs): 13 keys reached 3 sightings in an ET day, 11 of them
confirmed by the live audit, and the path adds the other two -- side_off
KXDPRESPRIMARY-28MD-KHAR ask on 12/09 (5 sightings 02:02-10:02 ET) and the KXSTATE51 rung on
12/10. --confirm-day-sightings 0 is the old behaviour exactly.
A run that can't finish its check (a read, a read still
going at --deadline-secs, the check itself, or any crash: main() catches it) is a FAILED run,
and so is a truncated read; failed runs in a row alert once at --blind-runs. Never silent: an alert whose email fails (nonzero exit) is not marked sent,
so the next run sends it again.

OUTPUT. OUT_DIR/state.json (open breaches, failures in a row) and
OUT_DIR/audit_<UTC day>.jsonl (one row per run, alert_rc = the email's exit). OUT_DIR
defaults to STATUS_DIR/limits_audit.

THE RUN RECORD (review R-261206-03; Jack 2026-12-07: "do 3"). A day-file row is written
only by a run that finishes, so a gap in the day file could not say why: on 12/06 the audit
went 41 minutes without a row and nothing recorded a cause. Every `run` now appends to
OUT_DIR/runs_<UTC day>.jsonl a start row as its first act -- {"ev": "start", "at", "pid",
"avail_mb"} -- and an end row as its last, after the prune -- {"ev": "end", "at", "pid",
"secs", "exit", "avail_mb"} (avail_mb: free physical memory, null where unread). Inside a
gap, no start rows mean the task started no run (the scheduler, or IgnoreNew while one ran
on); a start with no end means the run hung or was killed (the task's 10-minute limit). The
record never raises and never changes the exit code.

THE TWO ACCOUNTS (Jack 2027-01-01: "Build both"). `run` audits account A, then account B:
the same rules on the second bot's own folder (STATUS_DIR plus "-b"), config record and key,
written to that folder's limits_audit, its alerts marked [ACCOUNT B]; the exit code is the
worse of the two. B is audited once its bot has saved an imm_state.json; IMM_REPORT_B=0
turns it off. And one more rule on each account, both_accounts: a listed side resting past
what its position cap (or a cheap book's size) leaves beside the OTHER account's position,
read from the bots' shared registry (the bot's CAPS OVER BOTH ACCOUNTS; off with the bot's
own IMM_SIB_POS_CAPS=off; never a closing order). The event, group and family caps over both
accounts are not audited here: the bot's own log line counts what they cut.

RETENTION (Jack 2026-12-06: "Yes, add the 60-day retention prune"). After every run --
a failed one too -- and once a UTC day, the day files more than --keep-days old go
(default 60; env IMM_LIMITS_AUDIT_KEEP_DAYS; 0 keeps everything; any other value under 7
counts as 7). Deliberate, never silent: only audit_<YYYY-MM-DD>.jsonl[.gz] and
runs_<YYYY-MM-DD>.jsonl[.gz] in OUT_DIR, by the day in its name; before a file goes, a line
in OUT_DIR/pruned.jsonl records what it held (a day file: rows, failed runs, runs with a
breach, the breaches confirmed, its first and last row; a run record: rows, starts, ends;
both: bytes, sha1). OUT_DIR/prune_last.json is the last prune (deleted, kept, oldest kept,
errors); the daily review reads both. A prune never changes the run's exit code.

usage:
  python imm_limits_audit.py run [--alert] [--text] [--status-dir D] [--out-dir D] [--json]
                                 [--keep-days N] [--write-grace-secs S]
                                 [--confirm-day-sightings N]
  python imm_limits_audit.py status [--out-dir D]
  python imm_limits_audit.py prune [--dry-run] [--keep-days N] [--out-dir D]
exit: 0 clean, 1 a confirmed breach open, 3 a failed run (a read, the check, a crash) or a
truncated read (prune: a file it could not delete), 4 a crash that couldn't even be recorded.
"""
from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
import tokenize
import traceback
import urllib.parse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# incentive_mm.STATUS_DIR's default (env IMM_STATUS_DIR overrides, as in the bot)
LIVE_STATUS_DIR = r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm"
CLIENT_PREFIX = "imm-"                       # incentive_mm.CLIENT_ORDER_PREFIX + "-"
# incentive_mm._CRYPTO_ASSETS and _CRYPTO_EVENT_RE (crypto_event_stop.json's reach)
CRYPTO_ASSETS = ("SOL", "ETH", "BTC", "XRP", "ZEC", "HYPE", "DOGE", "BNB")
CRYPTO_EVENT_RE = re.compile(r"^KX(" + "|".join(CRYPTO_ASSETS) + r")EVENT$")
PVD_FILE = "post_vote_dead_books.json"       # incentive_mm.PVD_FILE
CHEAP_FILE = "cheap_side_books.json"         # incentive_mm.CHEAP_FILE
CA_TRIAL_FILE = "ca_cheap_trial.json"        # incentive_mm.CA_TRIAL_FILE (the foot traffic trial)
LS_TRIAL_FILE = "longshot_trial.json"        # incentive_mm.LS_TRIAL_FILE (the longshot trial)
CORR_STATUS_FILE = "corr_groups.json"        # incentive_mm.CORR_STATUS_FILE (THE CANDIDATE UNWIND)
BOT_STATE_FILE = "imm_state.json"            # own_avg: THE UNWIND LINE IN DOLLARS
PERSON_UNWIND_MAX_S = 1800.0                 # (written every 5 min and on a change; pvd_wave_tune's bound)
LIMIT_EXEMPT_FILE = "limit_exemptions.json"  # incentive_mm.LIMIT_EXEMPT_FILE (THE BOT'S OWN REASON)
BOT_EXEMPT_MAX_S = 900.0                     # (written every 60 s while a row stands)
BOT_EXEMPT_POS_TOL = (50.0, 0.20)            # contracts, or this fraction of the position
AUDIT_JUDGED = frozenset({"candidate unwind"})        # the reasons evaluate() tests itself
# the bot's functions a rule here restates -> their code's fingerprint (bot_code_print) when
# the two were last read together
BOT_RULE_CODE: Dict[str, Dict[str, str]] = {
    "waves_unwind": {"_waves_switch_covers": "e33ab4bc3a4a", "_wave_after_switch": "cdaa1a7fa672",
                     "_person_unwinding": "fd792410c2c3"},
}
# incentive_mm._CORR_PERSON: the series whose markets are one person's
PERSON_SERIES = frozenset({"KXDPRESPRIMARY", "KXRPRESPRIMARY", "KXDPRESDELEGATE", "KXRPRESDELEGATE",
                           "KXPRESNOMD", "KXPRESNOMR", "KXPRESPERSON", "KXPRESSTATEPERSON"})
HALT_FILE = "HALT"
UNWIND_ONLY_FILE = "UNWIND_ONLY"
UNWIND_WAVES_FILE = "UNWIND_ONLY_EXCEPT_WAVES"
UNWIND_WAVES_ONLY_FILE = "UNWIND_ONLY_WAVES"
ORDER_PAGE = 1000                            # Kalshi's max (incentive_mm.RESTING_READ_LIMIT)
ORDER_PAGES = 40                             # incentive_mm.RESTING_READ_PAGES
POSITION_PAGE = 200                          # incentive_mm.fetch_positions
POSITION_PAGES = 40
# a kept rung's band (count_band) holds while the order is younger than the bot's refresh
# (ORDER_REFRESH_SECS, less jitter) plus this slack for the cycle that renews it
REFRESH_SLACK_S = 300.0
# the bot's source, read as text for WAVE UNWIND AT FULL SIZE's knob (never imported)
BOT_SOURCE = os.path.join(HERE, "incentive_mm.py")
# WAVE UNWIND AT FULL SIZE's cost line, as the bot's source defines it (2026-12-05: two
# builds named it ..._COST_C and ..._UNDER_C)
UNWIND_FULL_RE = re.compile(
    r'^(WAVE_UNWIND_FULL_\w+)\s*=\s*max\(\s*0(?:\.0)?\s*,\s*_env_float\(\s*"(IMM_WAVE_UNWIND_FULL_\w+)"'
    r'\s*,\s*([0-9]+(?:\.[0-9]*)?)\s*\)\s*\)', re.M)
UNWIND_FULL_ASSUMED_C = 50.0     # an unreadable or unrecognised source: assumed on (looser)
# retention (RETENTION above): the day files, the prune's record and its last run
KEEP_DAYS = 60
KEEP_DAYS_FLOOR = 7                # a nonzero keep under this counts as this
DAY_FILE_RE = re.compile(r"^audit_(\d{4}-\d{2}-\d{2})\.jsonl(\.gz)?$")
RUNS_FILE_RE = re.compile(r"^runs_(\d{4}-\d{2}-\d{2})\.jsonl(\.gz)?$")   # THE RUN RECORD
PRUNED_LOG = "pruned.jsonl"        # one line per day file deleted (what it held), or failed
PRUNE_LAST = "prune_last.json"     # the last prune: deleted, kept, oldest kept, errors
# WRITE RACE (above): the grace after an entry's size write, the rules it covers, and the
# entry fields that stamp a size write -- pvd_wave_tune.py writes each one only when it
# changes sizes (test_imm_limits_audit pins them)
WRITE_GRACE_S = 120.0
DAY_SIGHTINGS = 3                   # CONFIRM BY DAY: sightings of one key in an ET day that confirm
DAY_SIGHTING_TIMES = 12             # the sighting times kept per key (the last ones)
EXCHANGE_STATUS_PATH = "/exchange/status"     # EXCHANGE CLOSED (incentive_mm.exchange_status_paused)
WRITE_RACE_RULES = ("position_cap", "side_off", "waves_unwind")
# DOLLAR BASIS: what a market's adding dollars may read over its cap -- whole contracts and
# the book's sub-cent prices against the bot's own rounding
USD_TOL_FRAC = 0.01
USD_TOL = 1.0
# ...and past the contract number but inside the dollars: the list's timing explains it while
# the list is younger than this, or an order on the side is no older than the write + this
USD_LIST_SETTLED_S = 300.0
USD_PLACED_AFTER_S = 120.0
# CHEAP LIST WRITE (above): the cheap scan's record of every listing it wrote
# (cheap_scan.write_list), beside the status dir; the tail read for its last two lines
CHEAP_HISTORY = os.path.join("cheap-scan", "list_history.jsonl")
# ...and each trial lister's (ca_ft_trial.py HISTORY, by its profile's "out" folder)
CA_TRIAL_HISTORY = os.path.join("ca-ft-trial", "list_history.jsonl")
LS_TRIAL_HISTORY = os.path.join("ls-trial", "list_history.jsonl")
CHEAP_HISTORY_TAIL = 1 << 20
CHEAP_KEYS = ("side", "px", "size", "stop")             # what a listing records
STAMP_DICTS = ("usd_cap", "pace_off", "tpause")      # "since", "released", "why"'s lead stamp
STAMP_STRS = ("bank", "cheap", "scaled", "scaled_at", "pinned", "unpinned")   # lead stamp
PRE_DICTS = ("usd_cap", "pace_off")                   # record the sizes they replaced ("pre")
LEAD_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z)")

# The bot's knobs this audit mirrors: env name -> the bot's own default (incentive_mm.py;
# test_imm_limits_audit reads that file's source and fails when one moves).
KNOBS: Dict[str, Optional[str]] = {
    "IMM_PVD": "1",                          # PVD_ENABLE: == "1"
    "IMM_PVD_SIZE": "40",                    # PVD_SIZE
    "IMM_PVD_MAX_POSITION": "40",            # PVD_MAX_POSITION
    "IMM_MARKET_USD_CAP": "2500.0",          # MARKET_USD_CAP: max(0, x); 0 = off (DOLLAR BASIS)
    "IMM_MARKET_USD_CAP_SERIES": None,       # MARKET_USD_CAP_SERIES: read from the bot's record
    "IMM_MARKET_USD_CAP_NEAR_SERIES": None,  # MARKET_USD_CAP_NEAR_SERIES: the same
    "IMM_PVD_ZERO_OFF": "1",                 # PVD_ZERO_OFF: != "0"
    "IMM_PVD_NO_LIMITS_OFF": "1",            # PVD_NO_LIMITS_OFF: != "0"
    "IMM_UNWIND_WAVES_EXEMPT_NEW": "1",      # UNWIND_WAVES_EXEMPT_NEW: != "0"
    "IMM_UNWIND_WAVES_HELD": "1",            # UNWIND_WAVES_HELD: != "0"
    "IMM_WAVE_UNWIND_MIN_CONTRACTS": "300",  # WAVE_UNWIND_MIN_CONTRACTS: max(1, x)
    "IMM_WAVE_UNWIND_MIN_USD": "250.0",      # WAVE_UNWIND_MIN_USD: max(0, x); 0 = the contract line
    "IMM_CHEAP_SIDE": "on",                  # CHEAP_MODE: "off" ignores the file
    "IMM_CHEAP_PX_MAX": "2",                 # CHEAP_PX_MAX: max(1, x)
    "IMM_CHEAP_PX_MIN": "0.1",               # CHEAP_PX_MIN: min(1, max(0.1, x))
    "IMM_CHEAP_MAX_SIZE": "200000",          # CHEAP_MAX_SIZE: max(1, x)
    "IMM_CHEAP_MAX_USD": "200.0",            # CHEAP_MAX_USD
    "IMM_CA_CHEAP_TRIAL": "on",              # CA_TRIAL_MODE: "off" ignores the trial's file
    "IMM_CA_TRIAL_MAX_USD": "100.0",         # CA_TRIAL_MAX_USD
    "IMM_LS_TRIAL": "on",                    # LS_TRIAL_MODE: "off" ignores the longshot trial's file
    "IMM_LS_TRIAL_MAX_USD": "50.0",          # LS_TRIAL_MAX_USD
    "IMM_CRYPTO_EVENT_FAIR": "1",            # CRYPTO_EVENT_FAIR: == "1"
    "IMM_ENS_EVENTS": "",                    # ENS_EVENTS: a comma list
    "IMM_LADDER_MODE": "offsets",            # LADDER_MODE (the launcher runs "atref")
    "IMM_ATREF_COUNT_TOL": "0.2",            # ATREF_COUNT_TOL_FRAC: diff_orders' kept-size band
    "IMM_ORDER_REFRESH_SECS": "420",         # ORDER_REFRESH_SECS (the launcher runs 1500)
    "IMM_MARKET_STOP_FILE": None,            # MARKET_STOP_FILE: STATUS_DIR/market_stop.json
    "IMM_CRYPTO_EVENT_STOP_FILE": None,      # CRYPTO_EVENT_STOP_FILE: .../crypto_event_stop.json
}

RULES = ("halt", "hand_stop", "unwind_only", "waves_unwind", "past_stop", "skipped_entry",
         "no_limits", "side_off", "position_cap", "cheap_book")
RULE_TEXT = {
    "halt": "HALT is on: nothing may rest",
    "hand_stop": "stopped by hand (market_stop.json / crypto_event_stop.json): nothing may rest",
    "unwind_only": "UNWIND_ONLY is on: closes only",
    "waves_unwind": "UNWIND_ONLY_WAVES covers this wave market: closes only",
    "past_stop": "its list stop has passed (the stop is its cutoff): closes only",
    "skipped_entry": "its wave-list entry is one the bot cannot load: it quotes on the plain path",
    "no_limits": "its wave entry has no bid_max / ask_min (loads OFF both sides): closes only",
    "side_off": "its wave entry sizes this side 0 (OFF): closes only",
    "position_cap": "resting + held past the wave entry's position cap",
    "cheap_book": "past its cheap-side book's side, price or size",
    "both_accounts": "resting past what its position cap leaves beside the other account's position",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_z(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(s: Any) -> Optional[datetime]:
    """An ISO time as an aware UTC datetime (a naive one is UTC, as in the bot), else None."""
    s = str(s or "").strip()
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def series_of(ticker: str) -> str:
    return str(ticker or "").split("-")[0]


# ---------------------------------------------------------------------------------------
# knobs: the running bot's values
# ---------------------------------------------------------------------------------------

def _f(v: Optional[str], d: float) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else d
    except (TypeError, ValueError):
        return d


def _i(v: Optional[str], d: int) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return d


def resolve_knobs(record: Dict[str, str], status_dir: str) -> Dict[str, Any]:
    """The knob values the audit uses: the bot's record where it set a name, else the
    bot's default, parsed the way incentive_mm parses each."""
    def raw(n: str) -> Optional[str]:
        v = record.get(n)
        return KNOBS[n] if v is None else v

    k: Dict[str, Any] = {
        "pvd_enable": (raw("IMM_PVD") or "") == "1",
        "pvd_size": max(1, _i(raw("IMM_PVD_SIZE"), 40)),
        "pvd_max_position": _f(raw("IMM_PVD_MAX_POSITION"), 40.0),
        "zero_off": (raw("IMM_PVD_ZERO_OFF") or "") != "0",
        "no_limits_off": (raw("IMM_PVD_NO_LIMITS_OFF") or "") != "0",
        "exempt_new": (raw("IMM_UNWIND_WAVES_EXEMPT_NEW") or "") != "0",
        "waves_held": (raw("IMM_UNWIND_WAVES_HELD") or "") != "0",
        "wave_unwind_min": max(1.0, _f(raw("IMM_WAVE_UNWIND_MIN_CONTRACTS"), 300.0)),
        "wave_unwind_usd": max(0.0, _f(raw("IMM_WAVE_UNWIND_MIN_USD"), 250.0)),
        "cheap_mode": (raw("IMM_CHEAP_SIDE") or "on").strip().lower(),
        "cheap_px_max": max(1, _i(raw("IMM_CHEAP_PX_MAX"), 2)),
        "cheap_px_min": min(1.0, max(0.1, _f(raw("IMM_CHEAP_PX_MIN"), 0.1))),
        "cheap_max_size": max(1, _i(raw("IMM_CHEAP_MAX_SIZE"), 200000)),
        "cheap_max_usd": _f(raw("IMM_CHEAP_MAX_USD"), 200.0),
        "ca_trial_mode": (raw("IMM_CA_CHEAP_TRIAL") or "on").strip().lower(),
        "ca_trial_max_usd": _f(raw("IMM_CA_TRIAL_MAX_USD"), 100.0),
        "ls_trial_mode": (raw("IMM_LS_TRIAL") or "on").strip().lower(),
        "ls_trial_max_usd": _f(raw("IMM_LS_TRIAL_MAX_USD"), 50.0),
        "crypto_event_fair": (raw("IMM_CRYPTO_EVENT_FAIR") or "") == "1",
        "ens_series": frozenset(e.strip().split("-")[0]
                                for e in (raw("IMM_ENS_EVENTS") or "").split(",") if e.strip()),
        # diff_orders keeps a resting rung (atref ladder) while its size is within this
        # fraction of the size the bot now wants, until the order's TTL refresh
        "count_band": (_f(raw("IMM_ATREF_COUNT_TOL"), 0.2)
                       if (raw("IMM_LADDER_MODE") or "offsets").strip().lower() == "atref" else 0.0),
        "refresh_secs": _i(raw("IMM_ORDER_REFRESH_SECS"), 420),
        "market_stop_file": raw("IMM_MARKET_STOP_FILE") or os.path.join(status_dir, "market_stop.json"),
        "crypto_stop_file": raw("IMM_CRYPTO_EVENT_STOP_FILE") or os.path.join(
            status_dir, "crypto_event_stop.json"),
        # CHEAP LIST WRITE: run-logs/cheap-scan/list_history.jsonl beside run-logs/incentive-mm,
        # and each trial lister's own, beside it
        "cheap_history_file": os.path.join(os.path.dirname(os.path.abspath(status_dir)), CHEAP_HISTORY),
        "ca_trial_history_file": os.path.join(os.path.dirname(os.path.abspath(status_dir)),
                                              CA_TRIAL_HISTORY),
        "ls_trial_history_file": os.path.join(os.path.dirname(os.path.abspath(status_dir)),
                                              LS_TRIAL_HISTORY),
    }
    return k


def parse_series_usd(v: Any) -> Dict[str, float]:
    """{SERIES: $} of MARKET_USD_CAP_SERIES as the bot's config_history row holds it (a dict's
    repr) or as its IMM_ env does ("SERIES:USD,..."); {} for anything else (no series cap: the
    $2,500 is the stricter reading)."""
    s = str(v or "").strip()
    out: Dict[str, float] = {}
    try:
        pairs = (list(ast.literal_eval(s).items()) if s.startswith("{") else
                 [p.split(":") for p in s.split(",") if p.strip()])
        for ser, usd in pairs:
            x = float(usd)
            if math.isfinite(x) and x > 0 and str(ser).strip():
                out[str(ser).strip().upper()] = x
    except (ValueError, SyntaxError, TypeError, AttributeError):
        return {}
    return out


def wave_unwind_usd_knob(code: Dict[str, str], record: Dict[str, str]) -> Tuple[float, str]:
    """($, where from): THE UNWIND LINE IN DOLLARS as the running bot has it; 0 = the
    contract line (the knob at 0, or a bot from before the rule)."""
    if code:
        v = code.get("WAVE_UNWIND_MIN_USD")
        if v is None:
            return 0.0, "the running bot's record has no WAVE_UNWIND_MIN_USD: the contract line"
        return max(0.0, _f(v, 250.0)), f"the running bot's record: code:WAVE_UNWIND_MIN_USD={v}"
    v = record.get("IMM_WAVE_UNWIND_MIN_USD")
    d = float(KNOBS["IMM_WAVE_UNWIND_MIN_USD"] or 0)
    return max(0.0, d if v is None else _f(v, d)), ("no code record: "
                                                    + ("the default" if v is None else "the launcher's"))


def usd_cap_knobs(code: Dict[str, str], record: Dict[str, str]) -> Dict[str, Any]:
    """DOLLAR BASIS: {"usd_cap", "usd_cap_series", "usd_cap_near", "usd_basis"} as the running bot has
    them -- its config_history row's code:MARKET_USD_CAP(_SERIES, _NEAR_SERIES), else its IMM_ env, else the bot's
    $2,500 default and no series cap. 0 = the bot has no $ cap: nothing is judged in dollars."""
    v = code.get("MARKET_USD_CAP", record.get("IMM_MARKET_USD_CAP"))
    d = float(KNOBS["IMM_MARKET_USD_CAP"] or 0)
    ser = code.get("MARKET_USD_CAP_SERIES", record.get("IMM_MARKET_USD_CAP_SERIES"))
    near = code.get("MARKET_USD_CAP_NEAR_SERIES", record.get("IMM_MARKET_USD_CAP_NEAR_SERIES"))
    return {"usd_cap": max(0.0, _f(v, d)), "usd_cap_series": parse_series_usd(ser),
            "usd_cap_near": parse_series_usd(near),
            "usd_basis": os.environ.get("IMM_LIMITS_AUDIT_USD_BASIS", "1").strip() != "0"}


def bot_knob_record(status_dir: str) -> Tuple[Optional[dict], Dict[str, str]]:
    """(meta, {IMM_<NAME>: value}) of the running bot's newest LIVE config_history row."""
    try:
        import imm_launcher_env
        return imm_launcher_env.bot_record(status_dir)
    except Exception as e:  # noqa: BLE001 -- no record: the bot's defaults
        return {"error": f"{type(e).__name__}: {str(e)[:120]}"}, {}


def bot_code_knobs(meta: Optional[dict]) -> Dict[str, str]:
    """{NAME: value} of the code knobs (config key "code:<NAME>") in the running bot's own
    config_history row, the one bot_record found (it keeps only the IMM_ env names)."""
    path, rid = (meta or {}).get("path"), (meta or {}).get("run_id")
    if not path or not rid:
        return {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return {}
    for ln in reversed(lines):
        if str(rid) not in ln:
            continue
        try:
            row = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("run_id") != rid:
            continue
        c = row.get("config") if isinstance(row.get("config"), dict) else {}
        return {str(n)[5:]: str(v) for n, v in c.items() if str(n).startswith("code:") and v is not None}
    return {}


def read_bot_source(path: Optional[str] = None) -> Optional[str]:
    """incentive_mm.py's text (read, never imported); None when it can't be read."""
    try:
        with open(path or BOT_SOURCE, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def bot_code_print(source: str, name: str) -> Optional[str]:
    """A fingerprint of one bot method's code, its comments, docstring and layout left out;
    None when the source has no such method."""
    m = re.search(r"^    def " + re.escape(name) + r"\(.*?(?=^ {0,4}\S|\Z)", source, re.M | re.S)
    if m is None:
        return None
    skip = (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
            tokenize.ENDMARKER)
    out: List[str] = []
    fresh = False                            # at the start of a statement: a string is a docstring
    try:
        for tok in tokenize.generate_tokens(io.StringIO("if 1:\n" + m.group(0)).readline):
            if tok.type in skip:
                fresh = fresh or tok.type in (tokenize.NEWLINE, tokenize.INDENT)
                continue
            if not (fresh and tok.type == tokenize.STRING):
                out.append(tok.string)
            fresh = False
    except (tokenize.TokenError, SyntaxError):
        return None
    return hashlib.sha1("\n".join(out).encode("utf-8")).hexdigest()[:12]


def bot_code_notes(rules: Iterable[str], source: Optional[str]) -> List[str]:
    """THE BOT'S OWN REASON: for each pinned rule in `rules`, whether the bot's code for it
    still reads as when this audit was last matched to it. Never raises."""
    notes = []
    for rule in sorted(set(rules) & set(BOT_RULE_CODE)):
        pins = BOT_RULE_CODE[rule]
        if source is None:
            notes.append(f"{rule}: the bot's code could not be read, so whether it changed is unknown")
            continue
        moved = [n for n, h in sorted(pins.items()) if bot_code_print(source, n) != h]
        notes.append(f"{rule}: the bot's code for this rule CHANGED since the audit was last matched "
                     f"to it ({', '.join(moved)}): suspect the audit first" if moved else
                     f"{rule}: the bot's code for this rule is as the audit last matched it")
    return notes


def unwind_full_knob(code: Dict[str, str], record: Dict[str, str],
                     source: Optional[str]) -> Tuple[float, str]:
    """(cents, where from): WAVE UNWIND AT FULL SIZE's cost line as the running bot has it;
    0 = off or not in the bot.
      1. the bot's config_history row: code:WAVE_UNWIND_FULL_*_C, the value it started with;
      2. else incentive_mm.py's source: the knob's IMM_ name in the bot's record (the
         launcher's), else its default;
      3. else 0: the rule is not in the bot.
    A source that names the rule in a form this can't read counts as on at 50c (looser:
    never a false alarm; TestBotSourceDrift fails until the audit is updated)."""
    for n, v in sorted(code.items()):
        if n.startswith("WAVE_UNWIND_FULL_") and n.endswith("_C"):
            return max(0.0, _f(v, 0.0)), f"the running bot's record: code:{n}={v}"
    if source is None:
        return UNWIND_FULL_ASSUMED_C, (f"incentive_mm.py unreadable: assumed on at "
                                       f"{UNWIND_FULL_ASSUMED_C:g}c (looser)")
    m = UNWIND_FULL_RE.search(source)
    if m is None:
        if "WAVE_UNWIND_FULL_" in source:
            return UNWIND_FULL_ASSUMED_C, (f"incentive_mm.py names WAVE_UNWIND_FULL_ in a form the "
                                           f"audit can't read: assumed on at {UNWIND_FULL_ASSUMED_C:g}c")
        return 0.0, "not in the bot (incentive_mm.py has no WAVE_UNWIND_FULL_*_C)"
    const, env, dflt = m.group(1), m.group(2), float(m.group(3))
    v = record.get(env)
    val = max(0.0, dflt if v is None else _f(v, dflt))
    return val, (f"incentive_mm.py {const}: {env} "
                 + (f"{v} (the bot's record)" if v is not None else f"unset, default {dflt:g}"))


# ---------------------------------------------------------------------------------------
# the config files, read the way the bot reads them
# ---------------------------------------------------------------------------------------

class FileReadError(RuntimeError):
    pass


def _load_json(path: str) -> Optional[dict]:
    """The file's JSON object; None when the file is missing. Raises FileReadError when it
    is there but unreadable (the bot keeps its last good read then; the audit can't)."""
    if not os.path.exists(path):
        return None
    last: Optional[Exception] = None
    for _ in range(3):                       # a writer's replace can race the read
        try:
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError) as e:
            last = e
            time.sleep(0.3)
    raise FileReadError(f"{os.path.basename(path)}: {type(last).__name__}: {str(last)[:160]}")


def _lead_ts(v: Any) -> Optional[float]:
    """The UTC timestamp a stamp string starts with ("2026-12-06T04:46:29Z: ..."), else None."""
    m = LEAD_TS_RE.match(str(v or "").strip())
    d = parse_iso_utc(m.group(1)) if m else None
    return d.timestamp() if d else None


def entry_written(raw: dict, file_mtime: Optional[float] = None
                  ) -> Tuple[Optional[float], Optional[dict]]:
    """WRITE RACE: (the entry's last size write, the sizes that write replaced or None).
    The newest of its own stamps (STAMP_DICTS, STAMP_STRS), else the list file's mtime.

    JOINT WRITE (2026-12-11): one tuner run stamps every step it takes with the same time,
    and a usd_cap / pace_off "pre" holds the sizes just before ITS OWN step -- after that
    run's earlier steps (the cheap pass, the bank, the $ cap before pace off). When another
    size stamp carries the newest write's time, "pre" is not what the write replaced, so it
    is None and the race is judged on the time and the order ages alone."""
    best: Optional[float] = None
    pre: Optional[dict] = None
    src: Optional[str] = None
    stamps: List[Tuple[str, float]] = []
    for key in STAMP_DICTS:
        rec = raw.get(key)
        if not isinstance(rec, dict):
            continue
        for ts in (_lead_ts(rec.get("since")), _lead_ts(rec.get("released")), _lead_ts(rec.get("why"))):
            if ts is None:
                continue
            stamps.append((key, ts))
            if best is None or ts > best:
                best, src = ts, key
                p = rec.get("pre") if key in PRE_DICTS and not rec.get("released") else None
                pre = dict(p) if isinstance(p, dict) and p else None
    for key in STAMP_STRS:
        ts = _lead_ts(raw.get(key))
        if ts is None:
            continue
        stamps.append((key, ts))
        if best is None or ts > best:
            best, pre, src = ts, None, key
    if best is None:
        return file_mtime, None
    if pre is not None and any(key != src and ts == best for key, ts in stamps):
        pre = None                       # JOINT WRITE: the run changed more than its "pre" saw
    return best, pre


def _entry_sizes(raw: dict, k: Dict[str, Any], no_limits: bool) -> Dict[str, Any]:
    """An entry's sizes as load_pvd_markets reads them: size, bsize, asize, off, max_pos."""
    try:
        size = max(1, int(raw.get("size") or k["pvd_size"]))
    except (TypeError, ValueError):
        size = k["pvd_size"]
    try:
        bsize = max(1, int(raw.get("bid_size") or size))
        asize = max(1, int(raw.get("ask_size") or size))
    except (TypeError, ValueError):
        bsize = asize = size
    off = set()
    for key, side in (("bid_size", "bid"), ("ask_size", "ask")):
        v = raw.get(key)
        try:
            zero = v is not None and v != "" and int(v) <= 0
        except (TypeError, ValueError):
            zero = False
        if zero:
            if side == "bid":
                bsize = 1
            else:
                asize = 1
            if k["zero_off"]:
                off.add(side)
    if no_limits:
        off = {"bid", "ask"}
    biggest = max(size, bsize, asize)
    try:
        max_pos = float(raw.get("max_position") or k["pvd_max_position"] * biggest / k["pvd_size"])
    except (TypeError, ValueError):
        max_pos = k["pvd_max_position"] * biggest / k["pvd_size"]
    return {"size": size, "bsize": bsize, "asize": asize, "off": off, "max_pos": max_pos}


def entry_usd_max(raw: dict) -> Optional[float]:
    """An entry's stepped $ limit, as incentive_mm.pvd_usd_max reads it (0 < $ <= 10,000)."""
    v = raw.get("usd_max")
    try:
        x = float(v["usd"] if isinstance(v, dict) else v)
    except (TypeError, ValueError, KeyError):
        return None
    return x if 0 < x <= 10000 else None


def usd_cap_now(t: str, w: dict, k: Dict[str, Any]) -> float:
    """DOLLAR BASIS: the dollars the bot lets `t`'s orders add now (market_usd_cap_now): the
    market $ cap, or on a series with its own, higher one, as far as "usd_max" has stepped (past
    that one, up to the close-to-$1 cap, where the tuner stepped it there). 0 = no cap."""
    base = float(k.get("usd_cap") or 0.0)
    if base <= 0:
        return 0.0
    top = float((k.get("usd_cap_series") or {}).get(series_of(t).upper(), base))
    if top <= base:
        return top
    top = max(top, float((k.get("usd_cap_near") or {}).get(series_of(t).upper(), 0.0)))
    return min(top, max(base, float(w.get("usd_max") or 0.0)))


def adding_usd(bids: List[dict], asks: List[dict], pos: float) -> float:
    """DOLLAR BASIS: what a market's resting orders would add in dollars, both sides together,
    as incentive_mm.market_usd_cap counts it: a bid's YES price, an ask's 100 - YES, with the
    contracts that close the position free (an ask up to a long, the cheapest ask first; a bid
    up to a short, the dearest bid first)."""
    usd = 0.0
    for os_, left, asc in ((asks, math.floor(pos + 1e-9) if pos >= 1 else 0, True),
                           (bids, math.floor(-pos + 1e-9) if pos <= -1 else 0, False)):
        for o in sorted(os_, key=lambda o: o["yes_c"] if asc else -o["yes_c"]):
            free = min(o["n"], left)
            left -= free
            usd += (o["n"] - free) * (100.0 - o["yes_c"] if asc else o["yes_c"]) / 100.0
    return usd


def list_timing_explains(w: dict, os_: List[dict], now_ts: float) -> bool:
    """DOLLAR BASIS: True when the bot may rest other contracts than the list now says because
    of when the list was written: under USD_LIST_SETTLED_S ago, or, on an entry the wave
    tuner's $ cap sized, an order on the side was placed before that write or within
    USD_PLACED_AFTER_S of it (the bot had not read it yet). False with no write time, or an
    order whose time can't be read."""
    wts = w.get("written")
    made = [parse_iso_utc(o.get("created")) for o in os_]
    if wts is None or any(d is None for d in made):
        return False
    return (now_ts - wts < USD_LIST_SETTLED_S
            or bool(w.get("usd_sized"))
            and any(d.timestamp() <= wts + USD_PLACED_AFTER_S for d in made))


def load_wave_list(doc: Optional[dict], k: Dict[str, Any], file_mtime: Optional[float] = None
                   ) -> Tuple[Dict[str, dict], Dict[str, str]]:
    """(entries the bot loads, {ticker: why} for entries it skips), as load_pvd_markets.
    Each entry also carries WRITE RACE's "written" (its last size write; `file_mtime` when
    it has no stamp) and "pre" (its sizes before that write, when the write recorded them)."""
    out: Dict[str, dict] = {}
    skipped: Dict[str, str] = {}
    if not k["pvd_enable"] or not doc:
        return out, skipped
    default_stop = parse_iso_utc(doc.get("stop"))
    for t, raw in (doc.get("markets") or {}).items():
        t = str(t).strip()
        if "-" not in t:
            continue                         # (not a market ticker: the bot ignores it)
        if not isinstance(raw, dict):
            skipped[t] = "entry is not an object"
            continue
        stop = parse_iso_utc(raw.get("stop")) or default_stop
        no_limits = False
        try:
            int(raw["bid_max"])
            int(raw["ask_min"])
        except (KeyError, TypeError, ValueError):
            if not k["no_limits_off"]:
                skipped[t] = "no bid_max / ask_min (IMM_PVD_NO_LIMITS_OFF=0 skips it)"
                continue
            no_limits = True
        if series_of(t) in k["ens_series"]:
            continue                         # an election night session's: his, not the bot's
        if stop is None:
            skipped[t] = "no stop (entry or file)"
            continue
        wa = parse_iso_utc(raw.get("wave_added"))
        written, pre = entry_written(raw, file_mtime)
        uc = raw.get("usd_cap")
        out[t] = dict(_entry_sizes(raw, k, no_limits), stop=stop, no_limits=no_limits,
                      # DOLLAR BASIS: sized by the tuner's $ cap now, and its stepped $ limit
                      usd_sized=isinstance(uc, dict) and bool(uc) and not uc.get("released"),
                      usd_max=entry_usd_max(raw),
                      wave_added=wa.timestamp() if wa else None,
                      # pvd_side_sizes: the reducing side rests its size + the position
                      # (flip_through), or max(its size, the position) (flip_to_flat too)
                      flip=bool(raw.get("flip_through")), to_flat=bool(raw.get("flip_to_flat")),
                      written=written,
                      pre=_entry_sizes(dict(raw, **pre), k, no_limits) if pre else None)
    return out, skipped


def cheap_px(v: Any, k: Dict[str, Any]) -> Optional[float]:
    """incentive_mm.cheap_px: a whole cent 1..CHEAP_PX_MAX, or 0.1-0.9c on the 0.1c grid."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    if abs(x - round(x)) < 1e-9:
        w = int(round(x))
        return float(w) if 1 <= w <= k["cheap_px_max"] else None
    n = round(x * 10)
    if abs(x * 10 - n) > 1e-6 or not k["cheap_px_min"] - 1e-9 <= x < 1.0:
        return None
    return round(n / 10.0, 1)


def load_cheap(doc: Optional[dict], k: Dict[str, Any],
               trial=False) -> Tuple[Dict[str, dict], Dict[str, str]]:
    """(cheap-side books the bot loads, {ticker: why} for the ones it skips), as
    load_cheap_entries; with `trial` (its key; True is "ca"), a trial's list: the
    foot traffic trial's ("ca") or the longshot trial's ("ls") -- a whole cent
    only, size x px <= that trial's IMM_*_TRIAL_MAX_USD (the series each trial
    admits is the bot's check, not re-read here)."""
    out: Dict[str, dict] = {}
    bad: Dict[str, str] = {}
    key = "ca" if trial is True else (trial or "")
    if not k["pvd_enable"] or not doc or k["cheap_mode"] == "off" \
            or (key and k.get(f"{key}_trial_mode", "on") == "off"):
        return out, bad
    default_stop = parse_iso_utc(doc.get("stop"))
    for t, raw in (doc.get("markets") or {}).items():
        t = str(t).strip()
        if not isinstance(raw, dict) or "-" not in t:
            continue
        stop = parse_iso_utc(raw.get("stop")) or default_stop
        side = str(raw.get("side") or "").strip().lower()
        px = cheap_px(raw.get("px"), k)
        try:
            size = int(raw.get("size"))
        except (TypeError, ValueError):
            size = 0
        if stop is None or side not in ("yes", "no") or px is None \
                or not 1 <= size <= k["cheap_max_size"] or size * px / 100.0 > k["cheap_max_usd"] + 1e-9:
            bad[t] = f"side {side or '-'}, px {raw.get('px')}, size {size}, stop {raw.get('stop')}"
            continue
        if key and (px < 1 or size * px / 100.0 > k.get(f"{key}_trial_max_usd", 50.0) + 1e-9):
            bad[t] = f"trial: px {raw.get('px')}, size {size}"
            continue
        if series_of(t) in k["ens_series"]:
            continue
        out[t] = {"stop": stop, "side": side, "px": px, "size": size}
    return out, bad


def load_stops(doc: Optional[dict], now_ts: float) -> Dict[str, str]:
    """{ticker: why} for every stop whose "until" is ahead (incentive_mm._stop_file_reason)."""
    out: Dict[str, str] = {}
    for t, e in ((doc or {}).get("tickers") or {}).items():
        if not isinstance(e, dict):
            continue
        until = parse_iso_utc(e.get("until"))
        if until is not None and until.timestamp() > now_ts:
            out[str(t)] = str(e.get("why") or "stopped")[:120]
    return out


def person_key_of(ticker: str) -> Optional[str]:
    """"person:2028:RDES", the person's group a market belongs to, or None
    (incentive_mm.person_key_of over corr_groups' _CORR_PERSON branch)."""
    p = str(ticker or "").split("-")
    if p[0] not in PERSON_SERIES:
        return None
    if len(p) == 4:                              # KXPRESSTATEPERSON-WI-28-JOSS
        if re.fullmatch(r"[A-Za-z]{2}", p[1]) and re.fullmatch(r"\d{2}", p[2]) and p[3].isalnum():
            return f"person:20{p[2]}:{p[3]}"
        return None
    if len(p) == 3 and re.match(r"\d{2}", p[1]) and p[2].isalnum():    # KXRPRESPRIMARY-28OH-RDES
        return f"person:20{p[1][:2]}:{p[2]}"
    return None


def load_person_unwind(path: str, now_ts: float) -> frozenset:
    """THE CANDIDATE UNWIND: the people the bot marks "unwinding" in corr_groups.json; none
    when it is missing, unreadable or over PERSON_UNWIND_MAX_S old (the stricter reading).
    Never raises."""
    try:
        doc = _load_json(path) or {}
        at = parse_iso_utc(doc.get("generated_at"))
        if at is None or now_ts - at.timestamp() > PERSON_UNWIND_MAX_S:
            return frozenset()
        return frozenset(str(g) for g, e in (doc.get("groups") or {}).items()
                         if str(g).startswith("person:") and isinstance(e, dict)
                         and e.get("unwinding") is True)
    except (FileReadError, AttributeError, TypeError, ValueError):
        return frozenset()


def load_bot_exempt(path: str, now_ts: float) -> Dict[Tuple[str, str, str], dict]:
    """THE BOT'S OWN REASON: (ticker, rule, side) -> the bot's fresh record; empty when the
    file is missing, unreadable or stale, or the switch is off. Never raises."""
    if os.environ.get("IMM_LIMITS_AUDIT_READ_BOT_REASON", "1").strip() == "0":
        return {}
    try:
        doc = _load_json(path) or {}
        at = parse_iso_utc(doc.get("generated_at"))
        if at is None or now_ts - at.timestamp() > BOT_EXEMPT_MAX_S:
            return {}
        out = {}
        for r in doc.get("exempt") or []:
            made = parse_iso_utc(r.get("at"))
            if made is None or now_ts - made.timestamp() > BOT_EXEMPT_MAX_S or not r.get("why"):
                continue
            out[(str(r["ticker"]), str(r["rule"]), str(r["side"]))] = {
                "why": str(r["why"])[:120], "pos": float(r["pos"]), "at": str(r["at"])}
        return out
    except (FileReadError, AttributeError, KeyError, TypeError, ValueError):
        return {}


def load_own_avg(path: str) -> Optional[Dict[str, float]]:
    """THE UNWIND LINE IN DOLLARS: {ticker: the bot's average YES price, cents} from
    imm_state.json's own_avg; {} with no such file (no cost known: the contract line), None
    when it is there and can't be read. Never raises."""
    try:
        doc = _load_json(path)
        if doc is None:
            return {}
        return {str(t): float(v) for t, v in doc["own_avg"].items() if v is not None}
    except (FileReadError, AttributeError, KeyError, TypeError, ValueError):
        return None


def wave_held_usd(pos: float, avg: Optional[float]) -> Optional[float]:
    """incentive_mm.wave_held_usd: $ a position cost (a long x its average, a short x 100 -
    it); None when the average is not known (the state file saves a missing one as 0)."""
    if avg is None or not 0.0 < float(avg) < 100.0:
        return None
    c = float(avg) if pos > 0 else 100.0 - float(avg)
    return abs(float(pos)) * c / 100.0


def over_unwind_line(t: str, pos: float, k: Dict[str, Any],
                     avgs: Optional[Dict[str, float]]) -> Tuple[bool, str]:
    """(is a newer wave's position past THE WAVE UNWIND LINE, the words for a breach):
    incentive_mm.wave_over_unwind_line. `avgs` None = imm_state.json unread: not judged."""
    line = float(k.get("wave_unwind_usd") or 0.0)
    if line > 0:
        if avgs is None:
            return False, ""
        usd = wave_held_usd(pos, avgs.get(t))
        if usd is not None:
            return usd > line + 1e-9, (f" (held {abs(pos):g} that cost ${usd:,.0f}, over the "
                                       f"${line:,.0f} line)")
    return abs(pos) >= k["wave_unwind_min"], f" (held {abs(pos):g} >= {k['wave_unwind_min']:g})"


def _cheap_key(e: Any) -> Optional[tuple]:
    return tuple(e.get(x) for x in CHEAP_KEYS) if isinstance(e, dict) else None


def cheap_list_writes(hist_path: Optional[str], markets: Dict[str, Any],
                      file_mtime: Optional[float]) -> Dict[str, Tuple[Optional[float], Optional[dict]]]:
    """CHEAP LIST WRITE: {ticker: (its write, the raw entry the write replaced)} for the
    cheap-side list's entries. When list_history.jsonl's newest listing is the file's (every
    entry as the file has it), an entry it changed has the file's mtime and the listing
    before's entry (None: new to the list); one it left as it was has (None, None). A history
    that can't be read, or whose newest listing is not the file's (a hand edit), gives every
    entry the file's mtime and no entry before, as a wave entry without a stamp. Never raises."""
    cur = {str(t).strip(): e for t, e in (markets or {}).items()}
    plain = {t: (file_mtime, None) for t in cur}
    try:
        with open(hist_path or "", "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - CHEAP_HISTORY_TAIL))
            tail = fh.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError, ValueError):
        return plain
    if size > CHEAP_HISTORY_TAIL:
        tail = tail[1:]                          # (a partial first line)
    rows: List[dict] = []
    for line in reversed(tail):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("markets"), dict):
            rows.append(d)
            if len(rows) == 2:
                break
    if not rows:
        return plain
    last = rows[0]["markets"]
    if set(last) != set(cur) or any(_cheap_key(last[t]) != _cheap_key(e) for t, e in cur.items()):
        return plain
    prev = rows[1]["markets"] if len(rows) > 1 else None
    out: Dict[str, Tuple[Optional[float], Optional[dict]]] = {}
    for t, e in cur.items():
        if prev is None:
            out[t] = (file_mtime, None)
            continue
        was = prev.get(t)
        out[t] = (None, None) if _cheap_key(was) == _cheap_key(e) else (
            file_mtime, dict(was) if isinstance(was, dict) else None)
    return out


def read_config(status_dir: str, k: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """Every file the rules read, as one snapshot. Raises FileReadError."""
    sd = status_dir
    sw = {}
    for name in (HALT_FILE, UNWIND_ONLY_FILE, UNWIND_WAVES_FILE, UNWIND_WAVES_ONLY_FILE):
        p = os.path.join(sd, name)
        try:
            sw[name] = os.path.getmtime(p)
        except OSError:
            sw[name] = None
    pvd_path = os.path.join(sd, PVD_FILE)
    try:                                     # (before the read: WRITE RACE's fallback stamp)
        pvd_mtime: Optional[float] = os.path.getmtime(pvd_path)
    except OSError:
        pvd_mtime = None
    waves, skipped = load_wave_list(_load_json(pvd_path), k, file_mtime=pvd_mtime)
    # Every cheap-side list the bot loads, in ITS order: the cheap scan's, then the foot
    # traffic trial's (CA_TRIAL_FILE) and the longshot trial's (LS_TRIAL_FILE), whose rungs
    # are cheap-side books too. A ticker on the wave list keeps its wave entry; one on an
    # earlier list here keeps that entry. CHEAP LIST WRITE stamps every one of them from its
    # own lister's list_history.jsonl -- the trials' listers write one each (2026-12-15).
    cheap: Dict[str, dict] = {}
    cheap_bad: Dict[str, str] = {}
    for _fname, _trial, _hist in ((CHEAP_FILE, False, k.get("cheap_history_file")),
                                  (CA_TRIAL_FILE, True, k.get("ca_trial_history_file")),
                                  (LS_TRIAL_FILE, "ls", k.get("ls_trial_history_file"))):
        _path = os.path.join(sd, _fname)
        try:                                 # (before the read: CHEAP LIST WRITE's stamp)
            _mtime: Optional[float] = os.path.getmtime(_path)
        except OSError:
            _mtime = None
        _doc = _load_json(_path)
        _got, _bad = load_cheap(_doc, k, trial=_trial)
        _writes = cheap_list_writes(_hist, (_doc or {}).get("markets") or {}, _mtime)
        for t, e in _got.items():
            wts, was = _writes.get(t, (_mtime, None))
            pre = None
            if was is not None:              # the entry it replaced, read as the bot reads one
                _was_got, _ = load_cheap({"markets": {t: was}}, k, trial=_trial)
                pre = _was_got.get(t)
            e["written"], e["pre"] = wts, pre
            if t not in waves:
                cheap.setdefault(t, e)
        for t, why in _bad.items():
            cheap_bad.setdefault(t, why)
    now_ts = now.timestamp()
    stops = load_stops(_load_json(k["market_stop_file"]), now_ts)
    cstops = {t: w for t, w in load_stops(_load_json(k["crypto_stop_file"]), now_ts).items()
              if k["crypto_event_fair"] and CRYPTO_EVENT_RE.match(series_of(t))}
    return {"switches": sw, "waves": waves, "skipped": skipped, "cheap": cheap,
            "cheap_bad": cheap_bad, "stops": stops, "crypto_stops": cstops,
            "person_unwind": load_person_unwind(os.path.join(sd, CORR_STATUS_FILE), now_ts),
            "own_avg": (load_own_avg(os.path.join(sd, BOT_STATE_FILE))
                        if k.get("wave_unwind_usd") else {}),
            "bot_exempt": load_bot_exempt(os.path.join(sd, LIMIT_EXEMPT_FILE), now_ts),
            "cheap_race": os.environ.get("IMM_LIMITS_AUDIT_CHEAP_RACE", "1").strip() != "0"}


# ---------------------------------------------------------------------------------------
# THE TWO ACCOUNTS (Jack 2027-01-01: "Build both")
# ---------------------------------------------------------------------------------------

def instance_of(status_dir: str) -> str:
    """"b" for the second account's folder (incentive-mm-b), else "a"."""
    return "b" if os.path.basename(os.path.normpath(status_dir)).endswith("-b") else "a"


def b_status_dir(a_dir: str) -> Optional[str]:
    """ACCOUNT B's folder beside A's, once its bot has saved a state there; None without one,
    or with IMM_REPORT_B=0."""
    if os.environ.get("IMM_REPORT_B", "1").strip().lower() in ("0", "off", "false", "no"):
        return None
    d = os.path.normpath(a_dir) + "-b"
    return d if os.path.isfile(os.path.join(d, "imm_state.json")) else None


def beside_book(status_dir: str) -> Dict[str, float]:
    """CAPS OVER BOTH ACCOUNTS: what the OTHER account's bot holds, {ticker: YES contracts}, as
    it published it to the bots' shared registry (mirror/registry.sqlite in A's folder; opened
    read-only). {} = nothing to count: no registry, nothing published, or unreadable.
    Once one bot is left: what still counts of the old account's book (imm_old_account)."""
    me = instance_of(status_dir)
    try:
        import imm_old_account
        old = imm_old_account.counted(status_dir)[0]
    except (ImportError, OSError, ValueError):
        old = {}
    if old:
        return {t: q for t, (q, _mark) in old.items()}
    d = os.path.normpath(status_dir)
    shared = d[:-2] if me == "b" else d
    path = os.path.join(shared, "mirror", "registry.sqlite")
    if not os.path.isfile(path):
        return {}
    out: Dict[str, float] = {}
    try:
        db = sqlite3.connect("file:" + urllib.parse.quote(path.replace(os.sep, "/")) + "?mode=ro", uri=True,
                             timeout=5.0)
        try:
            for (js,) in db.execute("SELECT book FROM positions WHERE instance != ?", (me,)):
                for t, v in json.loads(js).items():
                    out[t] = out.get(t, 0.0) + float(v[0])
        finally:
            db.close()
    except (sqlite3.Error, ValueError, TypeError, IndexError, AttributeError):
        return {}
    return out


def past_both(cap: float, held: float, n: float, beside: float, band: float, tol: float) -> Optional[float]:
    """CAPS OVER BOTH ACCOUNTS, one side: the contracts it may rest (incentive_mm's room:
    imm_sibling.room_beside) when `n` resting is past it, else None. `held` / `beside` = what
    this account / the other holds in the direction the side adds to."""
    if beside <= 0:
        return None
    room = max(0.0, min(cap - held, max(cap - held - beside, -held, 0.0)))
    return room if n > room * (1.0 + band) + tol else None


# ---------------------------------------------------------------------------------------
# Kalshi: the IMM's resting orders and the account's positions (read-only)
# ---------------------------------------------------------------------------------------

Getter = Callable[[str, Dict[str, Any]], Any]


class KalshiReadFailed(RuntimeError):
    pass


def kalshi_getter(instance: str = "a") -> Getter:
    """kalshi_reads' signed GET (the IMM's key, paced); a failure raises. Account B's pass
    reads with B's own key, in a second copy of the reader (imm_two_accounts.reads_as)."""
    if instance != "a":
        import imm_two_accounts
        kalshi_reads = imm_two_accounts.reads_as(instance)
    else:
        import kalshi_reads

    def get(path: str, params: Dict[str, Any]) -> Any:
        return kalshi_reads.kalshi_get(path, params, prefer="signed")
    return get


def with_deadline(get: Getter, secs: float, clock: Callable[[], float] = time.monotonic) -> Getter:
    """`get`, refusing any call once `secs` have passed. A hung Kalshi (one signed GET can
    take ~80 s: 3 tries of 5 s connect + 20 s read) is then a FAILED run the audit records
    and counts toward the blind alert, never a run the task scheduler kills with nothing
    written."""
    end = clock() + secs

    def g(path: str, params: Dict[str, Any]) -> Any:
        if clock() > end:
            raise TimeoutError(f"run deadline: {secs:g} s passed before GET {path}")
        return get(path, params)
    return g


def _cents(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x * 100.0 if math.isfinite(x) else None


def parse_order(o: dict) -> Optional[dict]:
    """A resting order as {ticker, side: bid|ask, yes_c (exact YES cents), n (remaining),
    id, created}; None when its side or price can't be read (incentive_mm.order_yes_book_cents,
    exact instead of bucketed, and order_remaining)."""
    side = o.get("book_side")
    if side not in ("bid", "ask"):
        s, a = o.get("side"), o.get("action")
        if s not in ("yes", "no") or a not in ("buy", "sell"):
            return None
        side = "bid" if (s == "yes") == (a == "buy") else "ask"
    yes_c: Optional[float] = None
    for key in ("price_dollars", "yes_price_dollars"):
        if o.get(key) is not None:
            yes_c = _cents(o.get(key))
            break
    if yes_c is None and o.get("yes_price") is not None:
        yes_c = _f(o.get("yes_price"), float("nan"))
    if yes_c is None and o.get("no_price_dollars") is not None:
        c = _cents(o.get("no_price_dollars"))
        yes_c = None if c is None else 100.0 - c
    if yes_c is None and o.get("no_price") is not None:
        yes_c = 100.0 - _f(o.get("no_price"), float("nan"))
    if yes_c is None or not math.isfinite(yes_c):
        return None
    n = 0.0
    # (the V2 read carries the _fp strings; the bots' client copies them to the legacy names)
    for key in ("remaining_count", "remaining_count_fp", "count", "initial_count_fp"):
        if o.get(key) is not None:
            try:
                n = float(o.get(key))
                break
            except (TypeError, ValueError):
                pass
    try:            # the order's exchange shard (EXCHANGE CLOSED); None where unread
        xi: Optional[int] = int(o["exchange_index"]) if o.get("exchange_index") is not None else None
    except (TypeError, ValueError):
        xi = None
    return {"ticker": str(o.get("ticker") or ""), "side": side, "yes_c": round(yes_c, 4), "n": n,
            "id": str(o.get("order_id") or ""), "created": str(o.get("created_time") or ""),
            "xi": xi}


def read_orders(get: Getter, pages: int = ORDER_PAGES) -> Tuple[List[dict], bool, int]:
    """(the IMM's resting orders parsed, truncated?, orders it couldn't parse): every
    resting order on the account with the IMM's client prefix, 1,000 a page."""
    out: List[dict] = []
    bad = 0
    cursor = None
    truncated = False
    for i in range(pages):
        p: Dict[str, Any] = {"status": "resting", "limit": ORDER_PAGE}
        if cursor:
            p["cursor"] = cursor
        js = get("/portfolio/orders", p) or {}
        batch = js.get("orders") or []
        for o in batch:
            if o.get("status") not in (None, "resting"):
                continue
            if not str(o.get("client_order_id") or "").startswith(CLIENT_PREFIX):
                continue
            po = parse_order(o)
            if po is None or not po["ticker"]:
                bad += 1
                continue
            if po["n"] > 1e-9:
                out.append(po)
        cursor = js.get("cursor")
        if not cursor or not batch:
            break
        if i == pages - 1:
            truncated = True
    return out, truncated, bad


def read_positions(get: Getter, pages: int = POSITION_PAGES) -> Tuple[Dict[str, float], bool]:
    """({ticker: signed YES position}, truncated?): the account's unsettled positions."""
    out: Dict[str, float] = {}
    cursor = None
    truncated = False
    for i in range(pages):
        p: Dict[str, Any] = {"limit": POSITION_PAGE, "settlement_status": "unsettled"}
        if cursor:
            p["cursor"] = cursor
        js = get("/portfolio/positions", p) or {}
        rows = js.get("market_positions") or js.get("positions") or []
        for r in rows:
            v = r.get("position")
            if v is None:
                v = r.get("position_fp")
            try:
                x = float(v)
            except (TypeError, ValueError):
                continue
            if r.get("ticker") and abs(x) > 1e-9:
                out[str(r["ticker"])] = x
        cursor = js.get("cursor")
        if not cursor or not rows:
            break
        if i == pages - 1:
            truncated = True
    return out, truncated


# ---------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------

def _orders_brief(os_: List[dict], limit: int = 4) -> str:
    os_ = sorted(os_, key=lambda o: (-o["n"], o["yes_c"]))
    s = ", ".join(f"{o['n']:g}@{o['yes_c']:g}c" for o in os_[:limit])
    return s + (f" +{len(os_) - limit} more" if len(os_) > limit else "")


def _finding(rule: str, t: str, side: str, os_: List[dict], pos: float, detail: str,
             **extra: Any) -> dict:
    f = {"key": f"{rule}|{t}|{side}", "rule": rule, "ticker": t, "side": side,
         "orders": len(os_), "resting": round(sum(o["n"] for o in os_), 4),
         "prices": sorted({o["yes_c"] for o in os_}), "pos": round(pos, 4),
         "detail": detail, "ids": [o["id"] for o in os_][:5],
         "oldest": min((o["created"] for o in os_ if o["created"]), default=""),
         "xis": sorted({o["xi"] for o in os_ if o.get("xi") is not None}),
         "xi_all": bool(os_) and all(o.get("xi") is not None for o in os_)}
    f.update(extra)
    return f


def bot_size_of(e: dict, os_: List[dict], now_size: Any, key: str) -> Dict[str, Any]:
    """R-261211-07: a size finding's list write and the size the bot placed under --
    "written" (the entry's last size write, ISO; None without one), "bot_size" (the size the
    write replaced when every order on the side predates it and the write recorded it, else
    the size now; None when the orders predate a write that recorded nothing) and
    "bot_size_from" ("before the write" / "now" / "unknown")."""
    wts = e.get("written")
    if wts is None:
        return {"written": None, "bot_size": now_size, "bot_size_from": "now"}
    made = [parse_iso_utc(o.get("created")) for o in os_]
    before = bool(os_) and all(d is not None and d.timestamp() <= wts for d in made)
    if not before:
        return {"written": iso_z(wts), "bot_size": now_size, "bot_size_from": "now"}
    pre = e.get("pre")
    if isinstance(pre, dict) and pre.get(key) is not None:
        return {"written": iso_z(wts), "bot_size": pre[key], "bot_size_from": "before the write"}
    return {"written": iso_z(wts), "bot_size": None, "bot_size_from": "unknown"}


def _no_band(os_: List[dict]) -> float:
    return 0.0


def closes_only(rule: str, t: str, bids: List[dict], asks: List[dict], pos: float, tol: float,
                band: Callable[[List[dict]], float] = _no_band,
                sides: Iterable[str] = ("bid", "ask"), why: str = "",
                allow: Optional[Dict[str, float]] = None, allow_why: str = "") -> List[dict]:
    """Breaches of "closes only" on `sides`: the side that reduces the position may rest
    up to the position (+ tol, + the kept-rung band while young) in all -- or, where
    `allow` names that side (WAVE UNWIND AT FULL SIZE), up to the larger of the position
    and allow[side]; the other side, and either side while flat, nothing."""
    out = []
    for side in sides:
        os_ = bids if side == "bid" else asks
        n = sum(o["n"] for o in os_)
        if n <= 1e-9:
            continue
        reduces = (side == "ask" and pos > 0) or (side == "bid" and pos < 0)
        bound = abs(pos)
        if reduces and allow and side in allow:
            bound = max(bound, float(allow[side]))
        if not reduces:
            out.append(_finding(rule, t, side, os_, pos,
                                f"{RULE_TEXT[rule]}{why}; {n:g} resting on the {side} "
                                f"({_orders_brief(os_)}) "
                                + ("while flat" if abs(pos) < 1e-9 else
                                   f"adds to a {'long' if pos > 0 else 'short'} {abs(pos):g}")))
        elif n > bound * (1.0 + band(os_)) + tol:
            out.append(_finding(rule, t, side, os_, pos,
                                f"{RULE_TEXT[rule]}{why}; {n:g} resting on the {side} "
                                f"({_orders_brief(os_)}) closes {abs(pos):g} and goes "
                                f"{n - abs(pos):g} past flat"
                                + (f", past the {bound:g} {allow_why}" if bound > abs(pos) else "")))
    return out


def unwind_full_allow(w: dict, k: Dict[str, Any], pos: float, bids: List[dict],
                      asks: List[dict], bot_wide: bool) -> Tuple[Optional[Dict[str, float]], str]:
    """WAVE UNWIND AT FULL SIZE (wave_unwind_full_quotes / _wave_unwind_full_ok, Jack
    2026-12-05): ({reducing side: the most it may rest}, why) for a live wave entry under
    the waves' switch, else (None, ""). It applies when the bot's cost line is on, bot-wide
    UNWIND ONLY is not (`bot_wide`), the side is not OFF, and every order on the side
    costs under the line (a bid's YES price, an ask's 100 - YES). The most: the side's
    size as pvd_side_sizes gives it (flip_through: + the position; flip_to_flat: max(size,
    position)); the caller keeps the position as the floor."""
    c = float(k.get("unwind_full_c") or 0.0)
    if c <= 0 or bot_wide or abs(pos) < 1:
        return None, ""
    red = "ask" if pos > 0 else "bid"
    os_ = asks if red == "ask" else bids
    if not os_ or red in w["off"]:
        return None, ""

    def cost(o: dict) -> float:
        return o["yes_c"] if red == "bid" else 100.0 - o["yes_c"]
    if any(not cost(o) < c - 1e-9 for o in os_):
        return None, ""
    s = int(w["bsize"] if red == "bid" else w["asize"])
    if w.get("flip"):
        s = max(s, int(abs(pos))) if w.get("to_flat") else s + int(abs(pos))
    return {red: float(s)}, f"its full size (wave unwind at full size: costs under {c:g}c)"


def write_races(now: datetime, cfg: Dict[str, Any], k: Dict[str, Any],
                by_t: Dict[str, Dict[str, List[dict]]], positions: Dict[str, float],
                breaches: List[dict], tol: float, grace: float) -> Tuple[List[dict], List[dict]]:
    """WRITE RACE: (the breaches that stand, the write_race warnings). A size finding on a
    live wave entry is a race while the run is under `grace` seconds after the entry's last
    size write, every order on its side was placed at or before that write, and -- where
    the write recorded the sizes it replaced -- the finding clears at those sizes."""
    now_ts = now.timestamp()
    keep: List[dict] = []
    races: List[dict] = []
    at_pre: Dict[Tuple[str, bool], set] = {}
    for f in breaches:
        t, side = f["ticker"], f["side"]
        # CHEAP LIST WRITE: a cheap-side book's size, price or other side, its list rewritten
        # the same way (or the market new to it)
        cheap = (f["rule"] == "cheap_book" and side in ("bid_size", "ask_size", "bid", "ask")
                 and bool(cfg.get("cheap_race", True)))
        w = (cfg["cheap"].get(t) if cheap else cfg["waves"].get(t)) or {}
        wts = w.get("written")
        if (grace <= 0 or (not cheap and (f["rule"] not in WRITE_RACE_RULES or side not in ("bid", "ask")))
                or wts is None or not 0 <= now_ts - wts < grace):
            keep.append(f)
            continue
        os_ = by_t[t][side[:-5] if side.endswith("_size") else side]
        made = [parse_iso_utc(o.get("created")) for o in os_]
        if not os_ or any(d is None or d.timestamp() > wts for d in made):
            keep.append(f)                   # an order placed after the write still breaches
            continue
        if w.get("pre") is not None:
            if (t, cheap) not in at_pre:
                was = dict(w, **w["pre"])
                was.update(pre=None, written=None)
                c0 = dict(cfg, cheap={t: was}, waves={}) if cheap else dict(cfg, waves={t: was})
                b0, _, _ = evaluate(now, c0, k, by_t[t]["bid"] + by_t[t]["ask"], positions, tol=tol)
                at_pre[(t, cheap)] = {x["key"] for x in b0}
            if f["key"] in at_pre[(t, cheap)]:
                keep.append(f)               # it breaches at the sizes the write replaced too
                continue
        races.append(dict(f, key="write_race|" + f["key"], rule="write_race", race_rule=f["rule"],
                          written=iso_z(wts),
                          detail=(f"{f['detail']} -- its {'cheap-side list entry was' if cheap else 'sizes were'} "
                                  f"rewritten at {iso_z(wts)}, "
                                  f"{now_ts - wts:.0f} s before this run, after every order on "
                                  f"the side: the bot had not had its cycle yet")))
    return keep, races


def exchange_paused(js: Any) -> Optional[set]:
    """EXCHANGE CLOSED: what GET /exchange/status shows not trading, as
    incentive_mm.exchange_status_paused reads it -- {-1} for the whole exchange
    (trading_active or exchange_active false overall), else the exchange_index of each
    shard that is not (empty: all trading); None when the answer can't be read."""
    if not isinstance(js, dict) or "trading_active" not in js:
        return None
    if js.get("trading_active") is False or js.get("exchange_active") is False:
        return {-1}
    out: set = set()
    for x in js.get("exchange_index_statuses") or []:
        try:
            if x.get("trading_active") is False or x.get("exchange_active") is False:
                out.add(int(x["exchange_index"]))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return out


def read_exchange_paused(get: Getter) -> Tuple[Optional[set], str]:
    """(exchange_paused of Kalshi's status, a note for the row). Never raises: a failed or
    unreadable read is (None, why) and the run judges as before."""
    try:
        js = get(EXCHANGE_STATUS_PATH, {})
    except Exception as e:  # noqa: BLE001 -- the status is a refinement, never a failed run
        return None, f"status unread: {type(e).__name__}: {str(e)[:120]}"
    p = exchange_paused(js)
    if p is None:
        return None, "status unreadable"
    if not p:
        return p, "trading"
    return p, ("not trading: the whole exchange" if -1 in p else
               "not trading: exchange index " + ", ".join(str(x) for x in sorted(p)))


def closure_split(breaches: List[dict], paused: Optional[set]) -> Tuple[List[dict], List[dict]]:
    """EXCHANGE CLOSED: (the breaches that stand, the exchange_closed warnings). A finding
    whose orders all rest on a shard in `paused` (every finding under {-1}) can't fill and
    the bot can't amend it while Kalshi is not trading."""
    if not paused:
        return breaches, []
    whole = -1 in paused
    keep: List[dict] = []
    out: List[dict] = []
    for f in breaches:
        xis = f.get("xis") or []
        if whole or (f.get("xi_all") and xis and all(x in paused for x in xis)):
            where = ("the whole exchange" if whole else
                     "exchange index " + ", ".join(str(x) for x in xis))
            out.append(dict(f, key="exchange_closed|" + f["key"], closed_key=f["key"],
                            rule="exchange_closed", closed_rule=f["rule"],
                            detail=(f"{f['detail']} -- Kalshi is not trading ({where}): nothing "
                                    f"fills and the bot can't amend; judged again once it trades")))
        else:
            keep.append(f)
    return keep, out


def bot_exempt_split(breaches: List[dict], exempt: Dict[Tuple[str, str, str], dict]
                     ) -> Tuple[List[dict], List[dict]]:
    """THE BOT'S OWN REASON: (the breaches that stand, the bot_exempt warnings)."""
    keep: List[dict] = []
    out: List[dict] = []
    for f in breaches:
        r = exempt.get((f["ticker"], f["rule"], f["side"]))
        if r is None:
            keep.append(f)
            continue
        off = abs(r["pos"] - f["pos"])
        said = f"the bot's own record: {r['why']}, holding {r['pos']:g}, at {r['at']}"
        if r["why"] in AUDIT_JUDGED:
            keep.append(dict(f, bot_reason=r["why"], detail=(
                f"{f['detail']} -- {said}; this audit tests that reason itself, and it did not hold")))
        elif off > max(BOT_EXEMPT_POS_TOL[0], BOT_EXEMPT_POS_TOL[1] * abs(f["pos"])):
            keep.append(dict(f, bot_reason=r["why"], detail=(
                f"{f['detail']} -- {said}, but the account holds {f['pos']:g}")))
        else:
            out.append(dict(f, key="bot_exempt|" + f["key"], rule="bot_exempt",
                            exempt_rule=f["rule"], bot_reason=r["why"],
                            detail=f"{f['detail']} -- exempt by {said}"))
    return keep, out


def evaluate(now: datetime, cfg: Dict[str, Any], k: Dict[str, Any], orders: List[dict],
             positions: Dict[str, float], tol: float = 1.0,
             write_grace: float = 0.0,
             beside: Optional[Dict[str, float]] = None) -> Tuple[List[dict], List[dict], dict]:
    """(breaches, warnings, coverage) for one snapshot. Pure: no I/O. `write_grace` > 0
    turns WRITE RACE on (run() passes --write-grace-secs)."""
    now_ts = now.timestamp()
    sw = cfg["switches"]
    halt = sw.get(HALT_FILE) is not None
    uo = sw.get(UNWIND_ONLY_FILE) is not None
    uo_except = uo and sw.get(UNWIND_WAVES_FILE) is not None
    uow_since = sw.get(UNWIND_WAVES_ONLY_FILE)
    uow = uow_since is not None
    waves, cheap = cfg["waves"], cfg["cheap"]
    cb = float(k.get("count_band") or 0.0)
    young_s = float(k.get("refresh_secs") or 420) + REFRESH_SLACK_S

    def band(os_: List[dict]) -> float:
        """THE KEPT-RUNG BAND (diff_orders): the bot keeps a resting rung while its size is
        within ATREF_COUNT_TOL of the size it now wants -- a list that cuts a side leaves the
        old, bigger order up to its TTL refresh (ORDER_REFRESH_SECS). So while every order
        on the side is younger than that (+ REFRESH_SLACK_S), a size bound stretches by the
        band; an older one is held to the bound itself."""
        if cb <= 0 or not os_:
            return 0.0
        for o in os_:
            d = parse_iso_utc(o.get("created"))
            if d is None or now_ts - d.timestamp() > young_s:
                return 0.0
        return cb

    by_t: Dict[str, Dict[str, List[dict]]] = defaultdict(lambda: {"bid": [], "ask": []})
    for o in orders:
        by_t[o["ticker"]][o["side"]].append(o)

    # THE CANDIDATE UNWIND: the people the bot marks as being bought back, and that the
    # account's own positions still have net short
    unwinding = frozenset(cfg.get("person_unwind") or ())
    if unwinding:
        net: Dict[str, float] = defaultdict(float)
        for t, n in positions.items():
            net[person_key_of(t) or ""] += float(n)
        unwinding = frozenset(p for p in unwinding if net[p] <= -1.0)
    unwind_longs: List[str] = []

    breaches: List[dict] = []
    warns: List[dict] = []
    checked = unchecked = 0
    unchecked_n = 0.0
    beside = beside or {}                    # CAPS OVER BOTH ACCOUNTS: the other bot's book
    both_seen = 0
    for t, sides in sorted(by_t.items()):
        bids, asks = sides["bid"], sides["ask"]
        pos = float(positions.get(t, 0.0))
        allo = bids + asks
        hit: List[dict] = []
        # HALT (incentive_mm: the cycle's HALT_FILE check cancels all and returns)
        if halt:
            hit.append(_finding("halt", t, "*", allo, pos, f"{RULE_TEXT['halt']}; {len(allo)} "
                                f"order(s) resting ({_orders_brief(allo)})"))
        # HAND STOPS (market_stopped -> cancel_market_orders; crypto_event_gate's stop)
        why = cfg["stops"].get(t) or cfg["crypto_stops"].get(t)
        if why:
            hit.append(_finding("hand_stop", t, "*", allo, pos, f"{RULE_TEXT['hand_stop']} "
                                f"({why}); {len(allo)} order(s) resting ({_orders_brief(allo)})"))
        w = waves.get(t)
        c = cheap.get(t) if w is None else None
        w_live = w is not None and now_ts < w["stop"].timestamp()
        c_live = c is not None and now_ts < c["stop"].timestamp()
        # UNWIND ONLY (_unwinds: unwind_only and not (EXCEPT_WAVES and a live wave entry))
        if uo and not (uo_except and w_live):
            hit += closes_only("unwind_only", t, bids, asks, pos, tol, band=band)
        # WAVES UNWIND ONLY (_waves_switch_covers)
        if uow and w_live:
            newer = k["exempt_new"] and w["wave_added"] is not None and w["wave_added"] > uow_since
            over, over_why = over_unwind_line(t, pos, k, cfg.get("own_avg", {}))
            covered = (not newer) or (k["waves_held"] and over)
            # THE CANDIDATE UNWIND: a newer wave's long on a person being bought back bids on
            # like a flat market; its asks still only close
            bids_on = newer and covered and pos >= 1 and person_key_of(t) in unwinding
            if bids_on and bids:
                unwind_longs.append(t)
            if covered:
                # WAVE UNWIND AT FULL SIZE: the reducing side may rest its full size
                allow, allow_why = unwind_full_allow(w, k, pos, bids, asks, uo and not uo_except)
                hit += closes_only("waves_unwind", t, bids, asks, pos, tol, band=band,
                                   sides=("ask",) if bids_on else ("bid", "ask"), why=(
                    over_why if newer else
                    " (its wave was listed before the switch)"), allow=allow, allow_why=allow_why)
        if t in cfg["skipped"] and t not in cheap:
            hit.append(_finding("skipped_entry", t, "*", allo, pos,
                                f"{RULE_TEXT['skipped_entry']} ({cfg['skipped'][t]}); "
                                f"{len(allo)} order(s) resting ({_orders_brief(allo)})"))
        if w is not None and not w_live:
            # PAST ITS STOP: the list stop caps the cutoff of every listed market (the
            # cutoff code reads PVD_MARKETS, stop passed or not); only the held-wave unwind
            # (a close) rests past it
            hit += closes_only("past_stop", t, bids, asks, pos, tol, band=band,
                               why=f" ({w['stop']:%Y-%m-%d %H:%MZ})")
        elif w_live:
            if w["no_limits"]:
                hit += closes_only("no_limits", t, bids, asks, pos, tol, band=band)
            else:
                hit += closes_only("side_off", t, bids, asks, pos, tol, band=band, sides=sorted(w["off"]))
            # POSITION CAP (the quote loop's pvd room: long to bid_size x k, short to
            # ask_size x k)
            kk = w["max_pos"] / max(w["size"], w["bsize"], w["asize"], 1)
            # DOLLAR BASIS: the market's adding dollars against what the bot allows it
            ucap = usd_cap_now(t, w, k) if k.get("usd_basis") else 0.0
            uadd = adding_usd(bids, asks, pos) if ucap > 0 else 0.0
            umax = ucap * (1.0 + USD_TOL_FRAC + band(allo)) + USD_TOL
            uover = ucap > 0 and uadd > umax
            for side, os_, cap, held in (("bid", bids, w["bsize"] * kk, pos),
                                         ("ask", asks, w["asize"] * kk, -pos)):
                if not os_ or side in w["off"]:
                    continue                 # (an OFF side: side_off judged it)
                n = sum(o["n"] for o in os_)
                # CAPS OVER BOTH ACCOUNTS: what the other account holds uses up this side's room
                sib = float(beside.get(t, 0.0)) * (1.0 if side == "bid" else -1.0)
                both_seen += sib > 0
                room = past_both(cap, held, n, sib, band(os_), tol)
                if room is not None and not list_timing_explains(w, os_, now_ts):
                    hit.append(_finding("both_accounts", t, side, os_, pos,
                                        f"{RULE_TEXT['both_accounts']}: {n:g} resting > {room:g} left of its "
                                        f"{cap:g} cap with {held:g} held here and {sib:g} on the other account "
                                        f"({_orders_brief(os_)})", cap=round(cap, 4),
                                        post=round(held + sib + n, 4), beside=round(sib, 4)))
                post = held + n
                b = band(os_)
                allowed = cap + max(0.0, cap - held) * b
                over = post > allowed + tol
                if ucap > 0:
                    # (a side that only closes adds nothing: not the side over the $ cap)
                    adds = adding_usd(bids if side == "bid" else [], asks if side == "ask" else [], pos)
                    if uover and adds > 1e-9:
                        hit.append(_finding("position_cap", t, side, os_, pos,
                                            f"resting past the market's dollar cap: its orders add "
                                            f"${uadd:,.0f} > ${ucap:,.0f}"
                                            + (f" (${umax:,.0f} with the kept-rung band)" if band(allo) else "")
                                            + f", this side ${adds:,.0f}; {n:g} resting "
                                            f"({_orders_brief(os_)}), held {pos:g}; list size "
                                            f"{w['bsize'] if side == 'bid' else w['asize']}",
                                            cap=round(cap, 4), post=round(post, 4), basis="usd",
                                            add_usd=round(uadd, 2), cap_usd=round(ucap, 2),
                                            **bot_size_of(w, os_, w["bsize"] if side == "bid" else w["asize"],
                                                          "bsize" if side == "bid" else "asize")))
                        continue
                    if over and list_timing_explains(w, os_, now_ts):
                        warns.append(_finding("inside_usd_cap", t, side, os_, pos,
                                              f"{'long' if side == 'bid' else 'short'} after fills {post:g} > "
                                              f"the list's {cap:g}, but the market's orders add "
                                              f"${uadd:,.0f} of its ${ucap:,.0f}; {n:g} resting "
                                              f"({_orders_brief(os_)}), held {pos:g}",
                                              cap=round(cap, 4), post=round(post, 4), basis="usd",
                                              add_usd=round(uadd, 2), cap_usd=round(ucap, 2),
                                              **bot_size_of(w, os_, w["bsize"] if side == "bid" else w["asize"],
                                                            "bsize" if side == "bid" else "asize")))
                        continue
                if not over:
                    continue
                hit.append(_finding("position_cap", t, side, os_, pos,
                                    f"{RULE_TEXT['position_cap']}: {'long' if side == 'bid' else 'short'} "
                                    f"after fills {post:g} > cap {cap:g} ({side} size "
                                    f"{w['bsize'] if side == 'bid' else w['asize']} x {kk:g})"
                                    + (f", {allowed:g} with the kept-rung band" if b else "")
                                    + f"; {n:g} resting ({_orders_brief(os_)}), held {pos:g}",
                                    cap=round(cap, 4), post=round(post, 4),
                                    **bot_size_of(w, os_, w["bsize"] if side == "bid" else w["asize"],
                                                  "bsize" if side == "bid" else "asize")))
            for side, cap, held in (("bid", w["bsize"] * kk, pos), ("ask", w["asize"] * kk, -pos)):
                # (an OFF side's cap is the 1-lot floor that keeps it from adding: holding past
                # it is how every side turned off with a position looks)
                if held > cap + tol and side not in w["off"]:
                    warns.append({"key": f"held_over_cap|{t}|{side}", "rule": "held_over_cap",
                                  "ticker": t, "side": side, "pos": round(pos, 4),
                                  "detail": f"held {'long' if side == 'bid' else 'short'} "
                                            f"{held:g} past the entry's cap {cap:g}"})
        if c is not None and not c_live:
            hit += closes_only("past_stop", t, bids, asks, pos, tol, band=band,
                               why=f" (cheap-side book, {c['stop']:%Y-%m-%d %H:%MZ})")
        elif c_live:
            # (cheap_side_quote) the rung on its own side only; the side's position cap is its size
            own = "bid" if c["side"] == "yes" else "ask"
            other = "ask" if own == "bid" else "bid"
            os_ = bids if own == "bid" else asks
            held = max(0.0, pos) if own == "bid" else max(0.0, -pos)
            px = c["px"]

            def cost(o: dict) -> float:     # the cheap side's own cents: YES bid, or NO bid
                return o["yes_c"] if own == "bid" else 100.0 - o["yes_c"]
            if px < 1.0 - 1e-9:
                # a SUB-PENNY px rests at px or under it
                bad_px = [o for o in os_ if cost(o) > px + 1e-6]
                px_rule = f"at most {px:g}c"
            else:
                # a WHOLE-CENT px rests at px or under -- or, on a sub-penny book, up inside its
                # own cent, under px + 1c (A WHOLE-CENT px ON A SUB-PENNY BOOK, Jack 2026-11-15)
                bad_px = [o for o in os_ if cost(o) >= px + 1.0 - 1e-6]
                px_rule = f"under {px + 1:g}c (its {px:g}c, or up inside that cent on a sub-penny book)"
            if bad_px:
                hit.append(_finding("cheap_book", t, own, bad_px, pos,
                                    f"{RULE_TEXT['cheap_book']}: its {c['side'].upper()} rung may "
                                    f"cost {px_rule}; resting {_orders_brief(bad_px)}"))
            n = sum(o["n"] for o in os_)
            sib = float(beside.get(t, 0.0)) * (1.0 if own == "bid" else -1.0)
            both_seen += bool(os_) and sib > 0
            room = past_both(float(c["size"]), held, n, sib, band(os_), tol) if os_ else None
            if room is not None:             # CAPS OVER BOTH ACCOUNTS
                hit.append(_finding("both_accounts", t, own + "_size", os_, pos,
                                    f"{RULE_TEXT['both_accounts']}: {n:g} resting > {room:g} left of its size "
                                    f"{c['size']} with {held:g} held here and {sib:g} on the other account",
                                    cap=float(c["size"]), post=round(held + sib + n, 4), beside=round(sib, 4)))
            if os_:
                # contracts: held + resting <= size; up inside its cent it keeps the entry's
                # dollars too: (held + resting) x price <= size x px
                top = max(cost(o) for o in os_)
                cap_n = float(c["size"]) if top <= px + 1e-6 else min(float(c["size"]), c["size"] * px / top)
                if held + n > cap_n + max(0.0, cap_n - held) * band(os_) + tol:
                    hit.append(_finding("cheap_book", t, own + "_size", os_, pos,
                                        f"{RULE_TEXT['cheap_book']}: held {held:g} + resting {n:g} > "
                                        + (f"its size {c['size']}" if top <= px + 1e-6 else
                                           f"{cap_n:.0f} (its ${c['size'] * px / 100:,.2f} at {top:g}c)"),
                                        cap=round(cap_n, 2), post=round(held + n, 4),
                                        **bot_size_of(c, os_, c["size"], "size")))
            hit += closes_only("cheap_book", t, bids, asks, pos, tol, band=band, sides=(other,),
                               why=" (the other side of a cheap-side book)")
        if w is None and c is None and t not in cfg["skipped"]:
            unchecked += 1
            unchecked_n += sum(o["n"] for o in allo)
            # (still under HALT / hand stops / UNWIND_ONLY above)
        else:
            checked += 1
        breaches += hit
    if write_grace > 0 and breaches:
        breaches, races = write_races(now, cfg, k, by_t, positions, breaches, tol, write_grace)
        warns += races
    cover = {"tickers": len(by_t), "listed": checked, "plain_path": unchecked,
             "plain_path_contracts": round(unchecked_n, 2),
             "orders": len(orders), "person_unwind_long": unwind_longs}
    if beside:
        cover["both_accounts"] = {"held_by_other": len(beside), "sides_checked": both_seen}
    return breaches, warns, cover


# ---------------------------------------------------------------------------------------
# state, confirmation, output
# ---------------------------------------------------------------------------------------

def load_state(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            s = json.load(fh)
        if isinstance(s, dict) and isinstance(s.get("open"), dict):
            return s
    except (OSError, ValueError):
        pass
    return {"version": 1, "open": {}, "fail_streak": 0}


def write_json_atomic(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
    try:
        from replace_retry import replace_retry
        replace_retry(tmp, path)
    except ImportError:
        os.replace(tmp, path)


def advance(state: dict, breaches: List[dict], now_ts: float, confirm_runs: int,
            confirm_secs: float, grace_runs: int = 0) -> Tuple[List[dict], List[dict], List[dict]]:
    """Move the open set to this run's breaches. Returns (confirmed open, newly confirmed,
    cleared records). A record this run does not see stays for `grace_runs` more runs ('missed'
    counts them; its 'runs' count sightings only) and is cleared once it misses more than that;
    'confirmed open' is the confirmed records this run saw."""
    prev = state.get("open") or {}
    cur: Dict[str, dict] = {}
    newly: List[dict] = []
    for b in breaches:
        rec = dict(prev.get(b["key"]) or {"first_seen": now_ts, "runs": 0})
        rec["runs"] = int(rec.get("runs", 0)) + 1
        rec["last_seen"] = now_ts
        rec.pop("missed", None)
        for f in ("rule", "ticker", "side", "detail", "orders", "resting", "pos", "prices",
                  "ids", "oldest"):
            rec[f] = b.get(f)
        if not rec.get("confirmed_at") and rec["runs"] >= confirm_runs \
                and now_ts - float(rec["first_seen"]) >= confirm_secs:
            rec["confirmed_at"] = now_ts
            newly.append(dict(rec, key=b["key"]))
        cur[b["key"]] = rec
    cleared: List[dict] = []
    for key, r in prev.items():
        if key in cur:
            continue
        missed = int(r.get("missed", 0) or 0) + 1
        if missed > max(0, int(grace_runs)):
            cleared.append(dict(r, key=key, cleared_at=now_ts))
        else:
            cur[key] = dict(r, missed=missed)
    state["open"] = cur
    confirmed = [dict(r, key=key) for key, r in cur.items() if r.get("confirmed_at") and not r.get("missed")]
    return confirmed, newly, cleared


def et_day_hm(now_ts: float) -> Tuple[str, str]:
    """(ET day, ET HH:MM) of a timestamp; a fixed UTC-5 where the tz database can't load."""
    try:
        from zoneinfo import ZoneInfo
        t = datetime.fromtimestamp(now_ts, ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001 -- no tzdata: EST, an hour off in summer at worst
        t = datetime.fromtimestamp(now_ts, timezone(timedelta(hours=-5)))
    return t.date().isoformat(), t.strftime("%H:%M")


def count_day_sightings(state: dict, breaches: List[dict], now_ts: float, need: int) -> List[str]:
    """CONFIRM BY DAY: count this run's sighting of each breach key in its ET day (the count
    starts over at ET midnight) and return, in order, the keys that have reached `need`
    sightings today and have not confirmed today. Changes only state["day_sightings"]."""
    day, hm = et_day_hm(now_ts)
    ds = state.get("day_sightings")
    if not isinstance(ds, dict) or ds.get("day") != day or not isinstance(ds.get("keys"), dict):
        ds = {"day": day, "keys": {}}
    due: List[str] = []
    for b in breaches:
        ent = ds["keys"].setdefault(b["key"], {"n": 0, "at": [], "confirmed": False})
        ent["n"] = int(ent.get("n", 0)) + 1
        ent["at"] = (list(ent.get("at") or []) + [hm])[-DAY_SIGHTING_TIMES:]
        if need > 0 and ent["n"] >= need and not ent.get("confirmed"):
            due.append(b["key"])
    state["day_sightings"] = ds
    return due


def mark_day_confirmed(state: dict, keys: Iterable[str]) -> None:
    """A key confirmed (and alerted, where the email went) today, by either path, does not
    confirm by day again until ET midnight."""
    ds = state.get("day_sightings")
    if isinstance(ds, dict) and isinstance(ds.get("keys"), dict):
        for key in keys:
            if key in ds["keys"]:
                ds["keys"][key]["confirmed"] = True


def _count(rows: Iterable[dict]) -> Dict[str, int]:
    c: Dict[str, int] = defaultdict(int)
    for r in rows:
        c[r["rule"]] += 1
    return dict(sorted(c.items()))


def alert_text(newly: List[dict], open_confirmed: List[dict],
               code_notes: Iterable[str] = ()) -> Tuple[str, str, str]:
    """(text <= 900 chars, subject, body) for newly confirmed breaches; `code_notes` =
    bot_code_notes for their rules."""
    tk = sorted({r["ticker"] for r in newly})
    by = _count(newly)
    head = (f"IMM LIMITS: {len(newly)} breach{'es' if len(newly) != 1 else ''} confirmed on "
            f"{len(tk)} market{'s' if len(tk) != 1 else ''} ("
            + ", ".join(f"{r} {n}" for r, n in by.items()) + ")")
    text = head
    for r in sorted(newly, key=lambda r: (-float(r.get("resting") or 0), r["ticker"]))[:10]:
        ln = f"\n{r['ticker']} {r['side']}: {r['rule']}, {float(r.get('resting') or 0):g} resting"
        if r.get("confirm_path") == "day":
            ln += f" (seen {r.get('day_n')}x today)"
        if len(text) + len(ln) > 880:
            break
        text += ln
    subject = head[:150]
    body = [head, "",
            "The independent limits audit (imm_limits_audit.py: read-only, outside the bot) saw "
            "these on two runs within an hour, or on several runs in one ET day however far apart "
            "(CONFIRM BY DAY). Each line: the rule, what rests, the position, since when.", ""]
    for r in sorted(newly, key=lambda r: (r["rule"], r["ticker"], r["side"])):
        body.append(f"- {r['ticker']} [{r['side']}] {r['rule']}: {r['detail']} "
                    f"(first seen {iso_z(float(r['first_seen']))}, oldest order "
                    f"{r.get('oldest') or '?'})"
                    + (f"; confirmed by day: seen {r.get('day_n')} times today, at "
                       + ", ".join(r.get("day_at") or []) + " ET"
                       if r.get("confirm_path") == "day" else ""))
    if code_notes:
        body += [""] + [f"Audit or bot? {n}" for n in code_notes]
    others = [r for r in open_confirmed if r["key"] not in {n['key'] for n in newly}]
    if others:
        body += ["", f"Still open from earlier alerts: {len(others)} ("
                 + ", ".join(sorted({r['ticker'] for r in others})[:15]) + ")"]
    body += ["", "Rules: python imm_limits_audit.py --help. State: "
             "run-logs/incentive-mm/limits_audit/state.json; every run: audit_<day>.jsonl.",
             "Nothing was cancelled or changed: the audit only reads."]
    return text, subject, "\n".join(body)


def send_alert(text: str, subject: str, body: str, do_text: bool) -> int:
    """Email (always) and text (with --text), as wave_alert.send: the inbox is the sending
    Gmail (ALERT_EMAIL_FROM), so no address is in the code."""
    rc = 0
    if do_text:
        p = subprocess.run([sys.executable, os.path.join(HERE, "sms_alert.py"), "--long", text],
                           capture_output=True, text=True)
        print(f"text: {(p.stdout or p.stderr).strip()[:200]} (exit {p.returncode})")
        rc = p.returncode if p.returncode not in (0, 2) else 0      # 2 = capped: fine
    env = dict(os.environ, ALERT_EMAIL_TO=os.environ.get("ALERT_EMAIL_FROM", ""))
    p = subprocess.run([sys.executable, os.path.join(HERE, "send_alert_email.py"), subject, body],
                       capture_output=True, text=True, env=env)
    print(f"email: {(p.stdout or p.stderr).strip()[:200]} (exit {p.returncode})")
    return rc or p.returncode


def sender_for(instance: str, sender: Callable[[str, str, str, bool], int]
               ) -> Callable[[str, str, str, bool], int]:
    """ACCOUNT B's alerts say so; account A's are as they were."""
    if instance == "a":
        return sender

    def send(text: str, subject: str, body: str, do_text: bool) -> int:
        tag = f"ACCOUNT {instance.upper()}"
        return sender(f"{tag}: {text}", f"{subject[:130]} [{tag}]",
                      f"{tag} (the second account).\n\n"
                      + body.replace("run-logs/incentive-mm/", f"run-logs/incentive-mm-{instance}/"), do_text)
    return send


def run(args: argparse.Namespace, get: Optional[Getter] = None,
        now: Optional[datetime] = None,
        sender: Callable[[str, str, str, bool], int] = send_alert) -> int:
    now = now or utc_now()
    now_ts = now.timestamp()
    sd = args.status_dir
    sender = sender_for(instance_of(sd), sender)
    od = args.out_dir or os.path.join(sd, "limits_audit")
    state_path = os.path.join(od, "state.json")
    state = load_state(state_path)
    meta, record = bot_knob_record(sd)
    k = resolve_knobs(record, sd)
    # WAVE UNWIND AT FULL SIZE's cost line, as the running bot has it
    code = bot_code_knobs(meta)
    k["unwind_full_c"], k["unwind_full_how"] = unwind_full_knob(code, record, read_bot_source())
    k.update(usd_cap_knobs(code, record))        # DOLLAR BASIS
    k["wave_unwind_usd"], _line_how = wave_unwind_usd_knob(code, record)
    row: Dict[str, Any] = {"ts": iso_z(now_ts), "ok": False, "err": None,
                           "bot_config": (meta or {}).get("run_id"),
                           "knobs_set": {n: record[n] for n in sorted(KNOBS) if n in record},
                           "unwind_full": {"c": k["unwind_full_c"], "how": k["unwind_full_how"]},
                           "wave_unwind": {"usd": k["wave_unwind_usd"], "how": _line_how, "cost": None},
                           "person_unwind": [], "bot_exempt": [],
                           "usd_basis": {"on": bool(k["usd_basis"] and k["usd_cap"] > 0),
                                         "cap": k["usd_cap"], "series": len(k["usd_cap_series"])}}
    err = None
    truncated = False
    stage = "read"
    try:
        cfg = read_config(sd, k, now)
        row["person_unwind"] = sorted(cfg["person_unwind"])      # THE CANDIDATE UNWIND
        if k["wave_unwind_usd"] > 0:
            row["wave_unwind"]["cost"] = "unread" if cfg["own_avg"] is None else len(cfg["own_avg"])
        row["bot_exempt"] = [dict(r, ticker=t, rule=rule, side=side)       # THE BOT'S OWN REASON
                             for (t, rule, side), r in sorted(cfg["bot_exempt"].items())][:50]
        get = with_deadline(get or kalshi_getter(instance_of(sd)), args.deadline_secs)
        orders, t1, unparsed = read_orders(get)
        positions, t2 = read_positions(get)
        truncated = t1 or t2
        # EXCHANGE CLOSED: Kalshi's status after the book (never raises)
        paused, paused_note = (read_exchange_paused(get) if args.closure_check
                               else (None, "off (--closure-check 0)"))
        stage = "check"
        beside = beside_book(sd) if record.get("IMM_SIB_POS_CAPS", "on").strip().lower() != "off" else {}
        breaches, warns, cover = evaluate(now, cfg, k, orders, positions, tol=args.tol,
                                          write_grace=args.write_grace_secs, beside=beside)
        breaches, exempt = bot_exempt_split(breaches, cfg["bot_exempt"])
        breaches, closed = closure_split(breaches, paused)
        warns = closed + exempt + warns
    except Exception as e:  # noqa: BLE001 -- a read or the check failed: say so, keep the open set
        err = f"{stage}: {type(e).__name__}: {str(e)[:300]}"
    if err is not None:
        return _fail_run(args, od, state, now, row, err, sender)
    prev_open = dict(state.get("open") or {})
    confirmed, newly, cleared = advance(state, breaches, now_ts, args.confirm_runs, args.confirm_secs,
                                        args.confirm_grace_runs)
    if closed:
        # EXCHANGE CLOSED: an alerted breach stays open as it was; an unconfirmed clock goes --
        # out of its confirm grace too (R-261209-03), so after the reopen it needs two runs again
        ck = {c["closed_key"] for c in closed}
        for key in ck:
            r = prev_open.get(key)
            if r and r.get("confirmed_at"):
                state["open"][key] = r
            elif key in state["open"] and not state["open"][key].get("confirmed_at"):
                state["open"].pop(key)
        cleared = [c for c in cleared if c["key"] not in ck]
        confirmed = [dict(r, key=key) for key, r in state["open"].items()
                     if r.get("confirmed_at") and not r.get("missed")]
    day_new: List[str] = []
    if args.confirm_day_sightings > 0:
        # CONFIRM BY DAY (R-261210-02): a key seen --confirm-day-sightings times in its ET day
        # confirms, however far apart; `breaches` is after the closure split, so a warning never counts
        for key in count_day_sightings(state, breaches, now_ts, args.confirm_day_sightings):
            rec = state["open"].get(key)
            if not rec or rec.get("confirmed_at") or rec.get("missed"):
                continue
            ent = state["day_sightings"]["keys"][key]
            rec.update(confirmed_at=now_ts, confirm_path="day", day_n=ent["n"], day_at=list(ent["at"]))
            newly.append(dict(rec, key=key))
            day_new.append(key)
        if day_new:
            confirmed = [dict(r, key=key) for key, r in state["open"].items()
                         if r.get("confirmed_at") and not r.get("missed")]
    in_grace = sum(1 for r in state["open"].values() if r.get("missed"))
    if truncated:       # checked, but only part of the book: persisting, it alerts as blind
        _count_failure(args, state, row, "read truncated: past the page cap, part of the book "
                       "unchecked", sender)
    else:
        state["fail_streak"] = 0
        state["blind_alerted"] = False
        state["last_ok"] = row["ts"]
    state["last_run"] = row["ts"]
    sw = {n: (iso_z(v) if v else None) for n, v in cfg["switches"].items()}
    row.update(ok=not truncated, truncated=truncated, unparsed=unparsed, cover=cover, switches=sw,
               positions=len(positions), listed={"waves": len(cfg["waves"]), "cheap": len(cfg["cheap"]),
                                                 "skipped": len(cfg["skipped"]),
                                                 "cheap_bad": len(cfg["cheap_bad"])},
               stops={"market": len(cfg["stops"]), "crypto": len(cfg["crypto_stops"])},
               breaches=len(breaches), by_rule=_count(breaches), confirmed=len(confirmed),
               new_confirmed=[r["key"] for r in newly], cleared=[r["key"] for r in cleared][:200],
               confirm_grace=args.confirm_grace_runs, in_grace=in_grace,
               findings=breaches[:args.max_rows], warns=warns[:50], warn_count=len(warns),
               warn_rules=_count(warns), write_grace=args.write_grace_secs,
               exchange={"paused": None if paused is None else sorted(paused),
                         "note": paused_note, "closed": len(closed)},
               day_confirm=args.confirm_day_sightings, day_confirmed=day_new,
               day_repeats=sum(1 for e in ((state.get("day_sightings") or {}).get("keys") or {}).values()
                               if int(e.get("n", 0)) >= 2 and not e.get("confirmed")))
    alerted = 0
    if newly and args.alert:
        text, subject, body = alert_text(newly, confirmed, bot_code_notes(
            (r["rule"] for r in newly), read_bot_source()))
        alerted = sender(text, subject, body, args.text) or 0
        for r in newly:
            if alerted:     # the email failed: not marked sent, so the next run confirms and sends again
                state["open"][r["key"]].pop("confirmed_at", None)
            else:
                state["open"][r["key"]]["alerted_at"] = now_ts
        row["alert_rc"] = alerted
    if not alerted:     # CONFIRM BY DAY fires once a key an ET day; a failed email retries
        mark_day_confirmed(state, [r["key"] for r in newly])
    write_json_atomic(state_path, state)
    _append_row(od, now, row)
    try:            # the console is cosmetic: the row and the state are already written
        if args.json:
            print(json.dumps(row, indent=1, sort_keys=True, default=str))
        else:
            print(f"{row['ts']} orders {cover['orders']} on {cover['tickers']} markets "
                  f"({cover['listed']} listed checked, {cover['plain_path']} plain path); positions "
                  f"{len(positions)}; switches on: "
                  + (", ".join(n for n, v in cfg["switches"].items() if v) or "none")
                  + (" ; READ TRUNCATED" if truncated else "")
                  + (f" ; Kalshi {paused_note}" if paused else ""))
            print(f"  breaches {len(breaches)} {_count(breaches) or ''}; confirmed {len(confirmed)} "
                  f"(new {len(newly)}" + (f", {len(day_new)} by day" if day_new else "")
                  + f"); cleared {len(cleared)}; in grace {in_grace} "
                  f"(of {args.confirm_grace_runs} runs); warnings {len(warns)} "
                  f"{_count(warns) or ''}")
            print("  wave unwind at full size: "
                  + (f"under {k['unwind_full_c']:g}c" if k["unwind_full_c"] > 0 else "off")
                  + f" ({k['unwind_full_how']})")
            for b in breaches[:40]:
                st = state["open"].get(b["key"], {})
                tag = "CONFIRMED" if st.get("confirmed_at") else "flagged"
                print(f"  {tag:9s} {b['ticker']} [{b['side']}] {b['rule']}: {b['detail']}")
            if len(breaches) > 40:
                print(f"  ... {len(breaches) - 40} more (the day's jsonl has {args.max_rows})")
            for w in warns[:10]:
                print(f"  warn      {w['ticker']} [{w['side']}] {w['rule']}: {w['detail']}")
    except Exception as e:  # noqa: BLE001
        print(f"console output failed: {type(e).__name__}: {e}", file=sys.stderr)
    if truncated:
        return 3
    return 1 if confirmed else 0


def _count_failure(args: argparse.Namespace, state: dict, row: dict, err: str,
                   sender: Callable[[str, str, str, bool], int]) -> None:
    """One more run in a row that could not check the whole book. At --blind-runs in a row
    it emails once; an email that failed is sent again on the next such run."""
    state["fail_streak"] = int(state.get("fail_streak", 0)) + 1
    row.update(err=err, fail_streak=state["fail_streak"])
    if args.alert and state["fail_streak"] >= args.blind_runs and not state.get("blind_alerted"):
        rc = sender(f"IMM LIMITS AUDIT BLIND: {state['fail_streak']} runs failed in a row: {err[:200]}",
                    "IMM limits audit blind: runs failing",
                    f"The independent limits audit has failed {state['fail_streak']} runs in a row "
                    f"(every {args.every_min:g} min). Last error:\n{err}\n\nUntil it checks again "
                    "nothing outside the bot checks its limits.", args.text) or 0
        row["blind_alert_rc"] = rc
        state["blind_alerted"] = not rc


def _fail_run(args: argparse.Namespace, od: str, state: dict, now: datetime, row: dict, err: str,
              sender: Callable[[str, str, str, bool], int]) -> int:
    """A run that could not finish its check: counted (_count_failure), recorded, exit 3."""
    _count_failure(args, state, row, err, sender)
    state["last_run"] = row["ts"]
    write_json_atomic(os.path.join(od, "state.json"), state)
    _append_row(od, now, row)
    print(f"{row['ts']} RUN FAILED ({state['fail_streak']} in a row): {err}")
    return 3


def record_crash(args: argparse.Namespace, e: BaseException) -> int:
    """main()'s net: a crash anywhere in run() is a failed run too, so a broken audit still
    reaches the blind alert instead of dying quietly every 5 minutes. 4 if even this fails."""
    try:
        now = utc_now()
        od = args.out_dir or os.path.join(args.status_dir, "limits_audit")
        state = load_state(os.path.join(od, "state.json"))
        row: Dict[str, Any] = {"ts": iso_z(now.timestamp()), "ok": False, "err": None}
        return _fail_run(args, od, state, now, row, f"crash: {type(e).__name__}: {str(e)[:300]}",
                         sender_for(instance_of(args.status_dir), send_alert))
    except Exception:  # noqa: BLE001 -- the task's exit code and its log carry it
        traceback.print_exc()
        return 4


def _append_row(od: str, now: datetime, row: dict) -> None:
    os.makedirs(od, exist_ok=True)
    with open(os.path.join(od, f"audit_{now:%Y-%m-%d}.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")


# ---------------------------------------------------------------------------------------
# retention: the once-a-day prune (RETENTION in the docstring)
# ---------------------------------------------------------------------------------------

def keep_days_default() -> int:
    try:
        return int(os.environ.get("IMM_LIMITS_AUDIT_KEEP_DAYS", KEEP_DAYS))
    except ValueError:
        return KEEP_DAYS


def day_sightings_default() -> int:
    """CONFIRM BY DAY's count: env IMM_LIMITS_AUDIT_DAY_SIGHTINGS, else DAY_SIGHTINGS; 0 is off."""
    try:
        return max(0, int(os.environ.get("IMM_LIMITS_AUDIT_DAY_SIGHTINGS", DAY_SIGHTINGS)))
    except ValueError:
        return DAY_SIGHTINGS


def write_grace_default() -> float:
    """WRITE RACE's grace: env IMM_LIMITS_AUDIT_WRITE_GRACE_SECS, else WRITE_GRACE_S; 0 is off."""
    try:
        v = float(os.environ.get("IMM_LIMITS_AUDIT_WRITE_GRACE_SECS", WRITE_GRACE_S))
    except ValueError:
        return WRITE_GRACE_S
    return max(0.0, v) if math.isfinite(v) else WRITE_GRACE_S


def effective_keep(keep_days: int) -> int:
    """0 (or less) keeps everything; any other value is at least KEEP_DAYS_FLOOR, so the
    review's read of the prior ET day, and a rerun of the last days, always finds its rows."""
    return 0 if keep_days <= 0 else max(int(keep_days), KEEP_DAYS_FLOOR)


def day_summary(path: str) -> Dict[str, Any]:
    """What a day file held, for the line that records its deletion."""
    with open(path, "rb") as fh:
        raw = fh.read()
    data = gzip.decompress(raw) if path.endswith(".gz") else raw
    rows = failed = breach_runs = 0
    first = last = None
    confirmed: List[str] = []
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        rows += 1
        first = first or r.get("ts")
        last = r.get("ts") or last
        failed += 0 if r.get("ok") else 1
        breach_runs += 1 if r.get("breaches") else 0
        confirmed += [k for k in r.get("new_confirmed") or [] if k not in confirmed]
    return {"bytes": len(raw), "sha1": hashlib.sha1(raw).hexdigest(), "rows": rows, "failed": failed,
            "breach_runs": breach_runs, "confirmed": confirmed[:20], "confirmed_n": len(confirmed),
            "first": first, "last": last}


def runs_summary(path: str) -> Dict[str, Any]:
    """What a run record held, for the line that records its deletion."""
    with open(path, "rb") as fh:
        raw = fh.read()
    data = gzip.decompress(raw) if path.endswith(".gz") else raw
    rows = starts = ends = 0
    first = last = None
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        rows += 1
        starts += 1 if r.get("ev") == "start" else 0
        ends += 1 if r.get("ev") == "end" else 0
        first = first or r.get("at")
        last = r.get("at") or last
    return {"bytes": len(raw), "sha1": hashlib.sha1(raw).hexdigest(), "rows": rows,
            "starts": starts, "ends": ends, "first": first, "last": last}


def _append_jsonl(path: str, obj: dict) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, sort_keys=True, default=str) + "\n")


def avail_mb() -> Optional[int]:
    """Free physical memory in MB (Windows' GlobalMemoryStatusEx), None where it can't be
    read. Never raises."""
    try:
        import ctypes

        class _MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        ms = _MemStatus()
        ms.dwLength = ctypes.sizeof(_MemStatus)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            return None
        return int(ms.ullAvailPhys // (1024 * 1024))
    except Exception:  # noqa: BLE001 -- not Windows, or the call failed: unread
        return None


def run_record(od: str, ev: str, **fields: Any) -> None:
    """THE RUN RECORD (module doc): one row in OUT_DIR/runs_<UTC day>.jsonl. Never raises:
    the record must never cost the run its check or change its exit code."""
    try:
        now = utc_now()
        row: Dict[str, Any] = {"ev": ev, "at": iso_z(now.timestamp()), "pid": os.getpid(),
                               "avail_mb": avail_mb()}
        row.update(fields)
        os.makedirs(od, exist_ok=True)
        _append_jsonl(os.path.join(od, f"runs_{now.astimezone(timezone.utc).date().isoformat()}.jsonl"),
                      row)
    except Exception:  # noqa: BLE001
        pass


def prune(od: str, keep_days: int, now: datetime, force: bool = False,
          dry_run: bool = False) -> Dict[str, Any]:
    """Delete the day files dated before today (UTC) - keep_days, once a UTC day (force:
    again). Each file's line goes into pruned.jsonl BEFORE the file goes; a file that can't
    be deleted gets a "delete FAILED" line and stays. dry_run writes and deletes nothing.
    prune_last.json gets the run's record; nothing else in OUT_DIR is ever touched."""
    keep = effective_keep(keep_days)
    today = now.astimezone(timezone.utc).date()
    last_path = os.path.join(od, PRUNE_LAST)
    if not force and not dry_run:
        try:
            with open(last_path, encoding="utf-8") as fh:
                if (json.load(fh) or {}).get("day") == today.isoformat():
                    return {"skipped": True, "day": today.isoformat()}
        except (OSError, ValueError, AttributeError):
            pass
    cutoff = today - timedelta(days=keep) if keep else None
    out: Dict[str, Any] = {"day": today.isoformat(), "at": iso_z(now.timestamp()), "keep_days": keep,
                           "cutoff": cutoff.isoformat() if cutoff else None, "dry_run": dry_run,
                           "deleted": [], "bytes": 0, "errors": []}
    days: List[Tuple[date, str]] = []
    for name in (sorted(os.listdir(od)) if os.path.isdir(od) else []):
        m = DAY_FILE_RE.match(name) or RUNS_FILE_RE.match(name)
        if not m:
            continue
        try:
            days.append((date.fromisoformat(m.group(1)), name))
        except ValueError:
            continue
    log = os.path.join(od, PRUNED_LOG)
    for d, name in days:
        if cutoff is None or d >= cutoff:
            continue
        path = os.path.join(od, name)
        try:
            held = runs_summary(path) if RUNS_FILE_RE.match(name) else day_summary(path)
            line = dict(held, file=name, day=d.isoformat(), at=out["at"],
                        keep_days=keep, cutoff=cutoff.isoformat(), action="delete")
            if not dry_run:
                _append_jsonl(log, line)            # the record first: never a silent delete
                os.remove(path)
            out["deleted"].append(name)
            out["bytes"] += line["bytes"]
        except Exception as e:  # noqa: BLE001 -- recorded; the file stays
            err = f"{name}: {type(e).__name__}: {str(e)[:200]}"
            out["errors"].append(err)
            if not dry_run:
                try:
                    _append_jsonl(log, {"at": out["at"], "file": name, "action": "delete FAILED",
                                        "err": err})
                except Exception:  # noqa: BLE001 -- prune_last.json still carries it
                    pass
    kept = [d for d, n in days if n not in out["deleted"]]
    out["kept"] = len(kept)
    out["oldest_kept"] = min(kept).isoformat() if kept else None
    if not dry_run:
        write_json_atomic(last_path, out)
    return out


def prune_after_run(args: argparse.Namespace) -> None:
    """main() calls it after every run, a failed or crashed one too. It never changes the
    run's exit code; one that fails says so in the task log (stderr), and the review sees
    prune_last.json go stale."""
    try:
        od = args.out_dir or os.path.join(args.status_dir, "limits_audit")
        r = prune(od, args.keep_days, utc_now())
        if r.get("deleted") or r.get("errors"):
            print(f"prune: {len(r['deleted'])} day file(s) past {r['keep_days']} days deleted "
                  f"({r['bytes']:,} bytes)" + (f"; FAILED: {r['errors']}" if r["errors"] else ""))
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def prune_cmd(args: argparse.Namespace) -> int:
    od = args.out_dir or os.path.join(args.status_dir, "limits_audit")
    r = prune(od, args.keep_days, utc_now(), force=True, dry_run=args.dry_run)
    verb = "would delete" if args.dry_run else "deleted"
    print(f"keep {r['keep_days'] or 'everything'} days (cutoff {r['cutoff']}): {verb} {len(r['deleted'])} "
          f"day file(s), {r['bytes']:,} bytes; kept {r['kept']}, oldest {r['oldest_kept']}")
    for n in r["deleted"]:
        print(f"  {verb} {n}")
    for e in r["errors"]:
        print(f"  FAILED {e}")
    return 3 if r["errors"] else 0


def status(args: argparse.Namespace) -> int:
    od = args.out_dir or os.path.join(args.status_dir, "limits_audit")
    s = load_state(os.path.join(od, "state.json"))
    op = s.get("open") or {}
    conf = [dict(r, key=k) for k, r in op.items() if r.get("confirmed_at") and not r.get("missed")]
    grace = sum(1 for r in op.values() if r.get("missed"))
    print(f"last run {s.get('last_run')}, last ok {s.get('last_ok')}, failures in a row "
          f"{s.get('fail_streak', 0)}; open {len(op) - grace} (confirmed {len(conf)}); "
          f"in their grace (not seen on the last run) {grace}")
    for r in sorted(op.values(), key=lambda r: (r.get("rule") or "", r.get("ticker") or "")):
        print(f"  {'CONFIRMED' if r.get('confirmed_at') else 'flagged':9s} {r.get('ticker')} "
              f"[{r.get('side')}] {r.get('rule')} since {iso_z(float(r['first_seen']))}, "
              f"{r.get('runs')} runs"
              + (f", not seen for {r['missed']} run(s)" if r.get("missed") else "")
              + f": {r.get('detail')}")
    return 1 if conf else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "status", "prune"):
        p = sub.add_parser(name)
        p.add_argument("--status-dir", default=os.environ.get("IMM_STATUS_DIR", LIVE_STATUS_DIR))
        p.add_argument("--out-dir", default=None, help="default STATUS_DIR/limits_audit")
        if name in ("run", "prune"):
            p.add_argument("--keep-days", type=int, default=keep_days_default(),
                           help=f"day files kept (default {KEEP_DAYS}, env IMM_LIMITS_AUDIT_KEEP_DAYS); 0 keeps all")
        if name == "prune":
            p.add_argument("--dry-run", action="store_true", help="list what would go; write nothing")
        if name == "run":
            p.add_argument("--alert", action="store_true", help="email newly confirmed breaches")
            p.add_argument("--text", action="store_true", help="text them too (sms_alert.py --long)")
            p.add_argument("--confirm-runs", type=int, default=2)
            p.add_argument("--confirm-secs", type=float, default=120.0)
            p.add_argument("--confirm-grace-runs", type=int, default=12,
                           help="runs a breach not seen stays on file, so an intermittent one "
                                "confirms on its second sighting (R-261209-03); 0 is the old way")
            p.add_argument("--confirm-day-sightings", type=int, default=day_sightings_default(),
                           help=f"CONFIRM BY DAY: sightings of one breach in an ET day that confirm it, "
                                f"however far apart (default {DAY_SIGHTINGS}, env "
                                f"IMM_LIMITS_AUDIT_DAY_SIGHTINGS; R-261210-02); 0 is off")
            p.add_argument("--tol", type=float, default=1.0, help="contracts of slack on every size check")
            p.add_argument("--blind-runs", type=int, default=6, help="failed runs in a row that alert")
            p.add_argument("--every-min", type=float, default=5.0, help="the schedule, for the blind alert's text")
            p.add_argument("--deadline-secs", type=float, default=150.0,
                           help="no Kalshi read starts after this; past it the run fails (and counts)")
            p.add_argument("--max-rows", type=int, default=300, help="findings kept per jsonl row")
            p.add_argument("--write-grace-secs", type=float, default=write_grace_default(),
                           help=f"WRITE RACE: seconds after an entry's size write (default "
                                f"{WRITE_GRACE_S:g}, env IMM_LIMITS_AUDIT_WRITE_GRACE_SECS); 0 is off")
            p.add_argument("--closure-check", type=int,
                           default=0 if os.environ.get("IMM_LIMITS_AUDIT_CLOSURE", "1") == "0" else 1,
                           help="EXCHANGE CLOSED: 1 (default; env IMM_LIMITS_AUDIT_CLOSURE=0 is 0) "
                                "makes a finding on a shard Kalshi is not trading a warning; 0 is off")
            p.add_argument("--json", action="store_true")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "status":
        return status(args)
    if args.cmd == "prune":
        return prune_cmd(args)
    rc = run_one(args)
    # ACCOUNT B (Jack 2027-01-01: "Build both"): the same audit of the second account's bot,
    # on its own folder, config and key, after account A's is written
    b_dir = b_status_dir(args.status_dir) if instance_of(args.status_dir) == "a" else None
    if b_dir:
        print("account B:")
        rc = max(rc, run_one(argparse.Namespace(**{
            **vars(args), "status_dir": b_dir,
            "out_dir": os.path.join(args.out_dir, "b") if args.out_dir else None})))
    return rc


def run_one(args: argparse.Namespace) -> int:
    """One account's audit, its run record and its prune: run()'s exit code."""
    od = args.out_dir or os.path.join(args.status_dir, "limits_audit")
    t0 = time.monotonic()
    run_record(od, "start")        # THE RUN RECORD: the run's first act
    try:
        rc = run(args)
    except Exception as e:  # noqa: BLE001 -- never die silently: a crash is a failed run
        traceback.print_exc()
        rc = record_crash(args, e)
    prune_after_run(args)          # once a UTC day; never changes rc
    run_record(od, "end", secs=round(time.monotonic() - t0, 2), exit=rc)   # ...and its last
    return rc


if __name__ == "__main__":
    sys.exit(main())
