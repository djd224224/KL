"""Re-apply a wave's hand tuning to its post_vote_dead_books.json entries.

pvd_scan.py rebuilds a relit entry from scratch, so anything set by hand on the
previous period (widened limits, a price band) is lost at every relight. This
re-applies it to the wave's LIVE entries (stop in the future, period_start at or
after --since, series in --series), idempotently:

  --room N           widen the no-last-trade limits N c each way (bid_max += N,
                     ask_min -= N, never crossing), once per entry ("widened" note)
  --price-min/-max   the entry's price band (the bot's default is 3-97c)
  --bank-size/--base-size/--bank-usd/--bank-hist
                     BANK EARLY: an entry rests at --bank-size a side until the
                     dashboard (imm_pvd_watch history.json "pcum", banked est THIS
                     program period) shows --bank-usd banked, then at --base-size.
                     A relit entry starts a new period, so it goes back up. A side
                     the scanner sized above --bank-size (a decided side) is kept.
                     If history.json is older than --bank-stale-min, sizes are left
                     as they are. WITHOUT --base-size, a raised entry keeps its own
                     size in "pre_bank" and goes back to it once banked (Jack
                     2026-11-07: "dont go lower than 200 on any market right now
                     until hitting $1.30 threshold" -- the other waves' own sizes).
  --no-drop          once banked, a market KEEPS its size: no drop to --base-size, no
                     return to its pre_bank size (Jack 2026-11-07: "dont drop any size
                     after banking 1.3")
  --series ALL --exclude-series A,B
                     every listed series except those (another wave's own pass).
  --bank-url/--bank-max/--bank-by-hrs
                     ...and where --bank-size won't get there in time, --bank-max: read
                     the dashboard's /data rows (banked this period, live $/day at the
                     size resting, hours to the stop); an unbanked market goes to
                     --bank-max when banked + rate x (bank-size / size now) x
                     (hours left - bank-by-hrs) / 24 < --bank-usd, and stays there
                     until it banks (no flapping). A market with nothing resting keeps
                     its size. /data replaces --bank-hist when given.
  --flip-through     set "flip_through": the bot rests the side that reduces a
                     position at its size PLUS the position (Jack 2026-11-07: "if i
                     bought 200 on one side, i can sell 400 on the other side")
  --no-halts         set "no_halts": the bot exempts the entry's series from the sweep
                     breaker, tape trigger, group breaker and toxic halts (Jack
                     2026-11-07: "remove any sweep breakers / halts on these markets")
  --halts-on         clear "no_halts" from the entries in scope: the sweep breaker, tape
                     trigger and toxic halts apply again (dropping --no-halts alone leaves
                     the flag on entries already listed; a relit entry is rebuilt without
                     it). Jack's word, like --no-halts (2026-11-08 pick-off review).
  --cheap-tiers C:X,C2:X2  (or --cheap-mult X --cheap-px C for one tier)
                     a CHEAP side (a bid at its touch, an ask at 100 - its touch: what a
                     fill ties up a contract) rests X x the size for the first tier it
                     fits (Jack 2026-11-07: "double cheap sides" = <= 5c x2, then "1.5x on
                     size 5 to 15" = <= 15c x1.5); back to the size when it leaves them
  --series-tier SERIES:SIDE:C:X  (repeatable)
                     that series' SIDE costing <= C c rests X x the size, ahead of the
                     general tiers (Jack 2026-11-07, "yes" to 10x on the 2028 Democratic
                     primaries' 1-2c bids: KXDPRESPRIMARY:bid:2:10)
  --cost-mult SERIES:SIDE:C:M  (repeatable)
                     that series' SIDE whose touch costs <= C c rests as if its market's own
                     multiple were M (x M / its multiple on its tier; never lower); back to
                     its own size once the touch leaves C (Jack 2026-11-26, the 2028 R-primary
                     bids at a 1c wall after Kalshi's Thursday pause: "5x only on 1c though"
                     = KXRPRESPRIMARY:bid:1:5). PVD_COST_MULT=0 turns it off
  --follow-book      set "follow_book": the bot keeps the listed limits even with a last
                     trade, and --reanchor re-anchors traded entries too (Jack 2026-11-07:
                     "Yes, fix it" -- a stale last trade held a side out of the book)
  --cushion N        the entry's last-trade cushion (the bot: live 5c, dead 2c). With
                     a last trade the guard holds a bid N c under it and an ask N c over
                     it, ignoring bid_max / ask_min; at 0 a side may rest at the trade.
  --reanchor N       FOLLOW THE BOOK: each run, an entry with no last trade gets
                     bid_max = best bid + N, ask_min = best ask - N from a fresh
                     /markets read (the touch, ours included). Fixed limits went stale
                     within minutes as other makers tightened the spreads. A market
                     the read misses keeps its limits. CAPPED (Jack 2026-11-08: "Cap
                     the reanchor"): toward the taker (bid_max up, ask_min down) a
                     limit moves at most --reanchor-step c (5) a run, and holds in a
                     run where that side's touch jumped --reanchor-jump c (10)+ that
                     way since the last run (entry "anchor_touch"); away from the
                     taker it moves at once. 8 jumped books cost ~$2k 11/07-11/08.
  --size-mult-file PATH
                     PER-MARKET MULTIPLES (Jack 2026-11-14: "size them up and report back",
                     on the FX + metals wave's ~400 markets pacing within 2x of the $1
                     payout floor): PATH = {ticker: X}. A listed market's target multiple
                     is --size-mult x its X (1 when absent), applied once per entry like
                     --size-mult (base, bank and kept sizes; the cheap tiers multiply it),
                     so dropping a ticker from the file scales it back. X = 0 is OFF:
                     pinned at 0 a side (only a position's closing order rests). Unreadable: x1.
  --side-mult-file PATH
                     PER-MARKET SIDE MULTIPLES (Jack 2026-11-27, on the 2028 wave's ~300
                     markets pacing under the $1 payout floor: "raise bids 2x, asks by
                     1.25"): PATH = {ticker: {"bid": X, "ask": Y}} (keys starting "_" are
                     notes). Applied LAST, to what the side rests now: a tiered or cost-
                     multiplied side rests its size x its multiple x X; a --side-cap side
                     rests N x X (the cap rises with it on that market only; a 0 -- off, a
                     twin block -- stays 0); a plain side rests its size x X. A pinned market
                     (a stand-down) is left alone. Dropping a ticker, or PVD_SIDE_MULT=0,
                     takes it back to its usual size on the next run. Unreadable: none.
  --cap-usd X        $ CAP (Jack 2026-12-02: "If any market quoting more than $500 worth of
                     contracts and pacing above early bank payout threshold, move it down to
                     $500"): a market whose wave-dashboard row paces at --bank-usd or more
                     (proj_period, this period's row, from the bot's own estimate) and that
                     RESTS more than $X on Kalshi now (every resting order, all shards: a
                     bid's YES price x its count, an ask's NO price x its count; the
                     contracts that close a held position left out) has its LISTED sizes
                     cut to $X by the touch (a bid: its price x its size; an ask: 100 - its
                     price x its size; a side's limit when its book is empty; a side at 0
                     rests nothing), both sides in proportion. The listing alone is not the
                     test: the bot often rests far less than it lists (12/02: 39,375 listed,
                     750 resting). LAST step, after the bank step,
                     tiers, cost and side multiples. It holds for the rest of the period
                     (no flapping as the pace moves): each run the sizes it had before the
                     cut come back first ("usd_cap": {"pre", "set"}), every step works on
                     them, and the cut is made again at the run's touch. Released (its
                     sizes back) when the pace at the cut falls under --cap-usd-release
                     ($1.10) 30+ min after the cut; judged afresh --cap-usd-recut-min (60)
                     min after a release and cut again when it qualifies as a new cut does,
                     as often as it flips (Jack 12/02: "yes recut, 1 hour after their
                     release, and allow it to flip back and forth"). A position's closing
                     order rides on top (it ties up no new cash). Pace or resting unknown
                     (dashboard down or stale, the order read failed): no new cuts, the
                     ones made stand. Unset, or
                     PVD_CAP_USD=0: every cut is undone on the next run. A pinned market is
                     left alone.
  --cap-usd-file F   PER-MARKET $ CAP (Jack 2026-12-04, "Yes, size up the 32": the 2028 wave's D
                     primaries pacing $0.75-1 sized to their $1 size, "the cap at $1.5k for those
                     markets"): JSON {TICKER or SERIES: $X}, re-read each run -- that market's cut
                     level in place of --cap-usd's (a ticker over its series); --cap-usd still turns
                     the cap on. Unreadable: the wave's cap for every market.
  --cap-usd-file-hard  HARD LISTING CAP for the markets in --cap-usd-file (Jack 2026-12-04, "Yes,
                     list at $1.5k"): each one is cut to its file $ by the touch EVERY run, at any
                     pace and whatever it rests, and is never released. Why: a released giant
                     listed at $7-11k pushed its candidate over the bot's $75k name bid cap, which
                     keeps the best reward per $ and so rested nothing on it -- and the paced cap
                     only cuts what RESTS over its level, so it could never cut it back.
  --cap-usd-step X   STEP UP A HARD MARKET UNDER $1 (Jack 2026-12-04: "can go up to $2.5k if
                     needed"): a market cut by --cap-usd-file-hard that paces (the bot's own
                     estimate, this period) under --cap-usd-step-under ($1.00) while it rests
                     at least half its level on Kalshi, --cap-usd-step-min (30) min after its
                     level was last set, steps its level up $X -- from what it lists now -- to
                     at most --cap-usd-step-max ($2,500). A step holds while the name's resting
                     bids (the series' markets ending in the same name, on Kalshi) plus the
                     step would pass --cap-usd-step-name-room ($145,000: $5k under the bot's
                     $150k name bid cap, which rests nothing on the worst reward per $). A stepped
                     market is listed AT its level: cut down to it, or sized up to it. Its
                     level ("lvl" in usd_cap) carries into the next period, where the clock
                     starts again. Steps only go up. Unset: levels dropped, the file's cap.
                     FLIP -> STEP (Jack 2026-12-04, "Yes, all three"): with the step on, a market
                     the PACED cap cut (not on the file) that paces under --cap-usd-release ($1.10)
                     --cap-usd-step-min (30) min after its cut or its last step steps its level up
                     $X (to --cap-usd-step-max), still cut, instead of being released to its full
                     size: released (the old flip) only at the max. The level ("lvl") holds for
                     the period and through a release, so a re-cut starts at it; the name room
                     holds a step as it does a hard one. Why: 12/04 17:02Z, 29 of the 2028 wave's
                     and all 37 of crypto's under-$1 markets were flipping every ~2 h between full
                     size (pacing $1.30+) and the $1k cut (pacing $0.64-0.98).
                     OWN-SIZE STEP (--cap-usd-step-own X, Jack 2026-12-04 "Yes, extend it"): with the
                     step on, a market neither cap holds (not on the file, not cut this period)
                     quoting to earn (the dashboard's row this period: active, an order resting, not
                     unwinding, not off for the period, paced by the bot's own estimate) and pacing
                     from $X to under --cap-usd-step-under ($1.00) at its OWN size starts a clock
                     ("usd_cap": {"own": true}). --cap-usd-step-min (30) min later, still in that
                     band and resting at least half what it lists, its level steps up $500 from
                     what it lists now, to at most --cap-usd-step-max ($2,500), and it is listed AT
                     its level (sized up, both sides in proportion; cut to it if the touch moves
                     its own size above it); the name room holds a step as it does a hard one.
                     Steps only go up, for the period; a new period starts it at its own size.
                     Paced at --cap-usd-step-under or more before its first step, the clock is
                     dropped and the paced cap judges it as before. Under $X it is the pace-off's
                     (the 2028 wave: X = 0.75, the pace-off line -- 5 of 205 markets under $0.75
                     at hour 19 ever reached $1). Series in --cap-usd-step-own-skip are left alone
                     (the 2028 wave: KXRPRESPRIMARY -- R primaries at $0.75-1 reached $1 on their
                     own 14 of 15). The pace-off judges it as any market, except in the 30 min
                     after a step. Unset, or PVD_CAP_STEP_OWN=0: the steps undone on the next run.
                     ANY PACE UNDER $1 (Jack 2026-12-23: "Change the general rule. Size should
                     step up on any markets. Not just .75 to 1"): every wave runs X = 0.01, one
                     side counted alone (below). The pace-off then waits for the step (STEP BEFORE
                     OFF): a market under its line is not judged while a step is still due -- its
                     level under the most, its clock or last step under two step clocks (60 min)
                     old -- and is judged at the most, or once it could not step. Why: 12/23
                     08:17Z, 85 Republican primaries quoting at $0.01-0.75 rested ~$330 each and
                     never grew. BACK OUT: `setarg NAME cap-usd-step-own 0.75`.
                     Why: 12/04 19:12Z, 6 of the 2028 wave's 30 markets pacing under $1 had never
                     been cut -- listing ~$1k at their own size -- so neither step reached them.
                     TAKEOVER (Jack 2026-12-05: "Yes but also for republican primaries and any
                     presidential election waves too"): a paced cut whose level no longer binds (its
                     own listing by the touch at or under its level, so it sits at its own size)
                     pacing in that band is handed to the own-size step on a fresh clock; its cut
                     record rides along ("paced") and comes back if the clock is dropped (paced to
                     $1 before a step, the step off or the series left out). Why: 12/05 03:35Z, 7 D
                     primaries cut to $1k and stepped to $1.5-2k by the flip -> step sat at their
                     own $1.2-1.5k listing pacing $0.93-0.99: the flip -> step never sizes past a
                     market's own listing, and the own-size step left any market with a cut
                     record alone. --cap-usd-step-own-only SERIES[,...] limits the own-size step to
                     those series (w1111-w28: its presidential ones).
                     A RELEASED market too (Jack 2026-12-19: "fix the 7 stuck"): released at the most,
                     60+ min ago (--cap-usd-recut-min), pacing in that band, with what it rests listed
                     under the most it can step to now. Its release rides along the same way. Why: 7
                     FX strikes released at $2,500 sat at $0.54-0.98 for hours after the most became
                     $5,000: no step looked at a released market again.
                     ONE SIDE (--cap-usd-step-own-one-side, Jack 2026-12-18/19: "allow up to $2.5k to
                     meet the payout floor", then "Yes" to a one-sided strike using the full $2,500 on
                     the side it can quote): a market that rests ONE side -- the other side's wall is
                     past the bot's fair, so nothing rests there -- has its own-size clock, level and
                     half-resting test counted on that side alone. Why: 12/19 01:24Z, 69 FX / Treasury
                     strikes under $1 rested ~$1,250 at a "$2,500" level (the level was the listed cost
                     of both sides), and the step waits for half its level to rest, so they stopped
                     stepping. Counted alone only once that side has been the only one resting on two
                     reads 10+ min apart (a breaker's or a re-place's gap is not a one-sided market),
                     and both sides again by the same rule ("one" in usd_cap); never on a market that
                     holds a position (its other side is its close). A market pacing $1+ when it is first
                     counted alone keeps the size that side lists. The side not resting keeps its own
                     size; if it comes back, the bot's market $ cap ($2,500, both sides) bounds the two.
                     Off by default, on per wave; on the election waves too since 2026-12-23 (their
                     one resting side is a name bet, held by the bot's per-person group caps; Jack:
                     "any markets"); PVD_CAP_STEP_ONE_SIDE=0 = off everywhere.
  --cap-usd-step-aim X
                     STEP BY THE NEED (Jack 2026-12-23: "Don't step up by just 500, step up the
                     amount needed up to 2.5"): every step above (a hard market's, the flip ->
                     step, the own-size step) goes straight to the $ level the market needs to end
                     its period at $X, in place of +--cap-usd-step: its level x ($X - what it has
                     accrued) / (its pace - what it has accrued), the rate taken in proportion to the
                     $ resting, to at most --cap-usd-step-need-max ($2,500) and its own ceiling. Still
                     one step per --cap-usd-step-min, so a market other makers dilute steps again
                     by what it then needs. +--cap-usd-step as before: past $2,500 (the series with
                     a higher ceiling; from under it too, when that reaches further), when it accrues nothing at its size (no need to read), and
                     when the need does not fit the name room. $X is over $1 for the estimate's
                     noise and under --bank-usd. pvd_waves.py gives every wave with --cap-usd-step
                     $1.20 (PVD_STEP_AIM_DEFAULT). Off: `setarg NAME cap-usd-step-aim 0`.
                     THE CANDIDATE UNWIND (Jack 2026-12-23: "Yes", to buying DeSantis back in every
                     state, sized to pace $1.20, until the short is gone): a market
                     of a person the bot marks "unwinding" in corr_groups.json steps while it unwinds
                     (its bid rests at full size, not only its close), and one whose level was set on
                     its asks starts again from what its bid lists. Its step clock starts
                     again when the unwind starts or ends (its pace was at another size). No mark in the file (or one over
                     30 min old) = as before.
  --cap-usd-near-max-series SERIES:USD[,...]
                     CLOSE TO $1 (Jack 2026-12-19: "Any still quoting but close (.8 pacing or more) can
                     go higher up to 8k"): a market of these series pacing from --cap-usd-near (0.80) to
                     under --cap-usd-step-under steps its $ level and limit on, past its series' own
                     ceiling, to this $: the same $ step, 30 min clock and resting test. Under $0.80 its
                     series' own ceiling stands; a market already past it keeps the limit it has for the
                     period and steps no further while it paces outside the band. Set no higher than the
                     bot's IMM_MARKET_USD_CAP_NEAR_SERIES: past it nothing more rests.
                     PVD_CAP_NEAR=0 = off.
  --pace-off X       OFF UNDER $X FOR THE PERIOD (Jack 2026-12-03: "Standing rule", on the 2028
                     wave's markets pacing under $0.75 -- his 11/27 "measure again, if <.75 then
                     turn off", made automatic): a market quoting to earn (the dashboard's row this
                     period: active, an order resting, not unwinding, paced by the bot's own
                     estimate) whose pace (proj_period) is under $X on --pace-off-reads (2) reads
                     --pace-off-gap-min (10) min or more apart, --pace-off-after-h (19) h or more
                     after its period started (or it was listed, if later), goes OFF for the rest
                     of the period: both sides 0 (only a position's closing order rests). Its sizes
                     are kept ("pace_off": {"pre", "set"}) and come back first each run, every step
                     works on them, and the off is made again LAST (after the $ cap); a new period
                     (the relight) drops the record, so the market starts its next period at its
                     own size. Replay (five weekly periods, the bot's hourly estimate): 5 of 205
                     markets under $0.75 at hour 19 finished the period over $1. Pace unknown
                     (dashboard down or stale): no new reads, the offs stand. Unset, or
                     PVD_PACE_OFF=0: every off is undone on the next run. A pinned market is left
                     alone. NOT JUDGED while the $ cap holds it (Jack 2026-12-04, "Yes, all three"):
                     a live paced cut, a hard market with steps left, or a market released in the
                     last 30 min -- its pace is the cut's (12/04: VT-RWAR read $0.73 at its $1k cut
                     while averaging $1.12 for the week) -- nor in the 30 min after the own-size
                     step sized it up, nor while that step is still due (STEP BEFORE OFF, above).
                     Every wave runs it (P4, 2026-12-04: pvd_waves.py adds --pace-off
                     PVD_PACE_OFF_DEFAULT, $0.75, to a wave that names none; `setarg NAME
                     pace-off 0` keeps one wave out).
  --pace-off-log PATH  WHAT IT DID (P4, 2026-12-04: "it reports what it did instead of asking"):
                     each market a written run turns off is appended to PATH as one JSON line --
                     when, the wave, the market, its pace and reads, the period. Default: the wave's
                     pace_off.jsonl beside --bank-hist; "" = none.
  --tier-file PATH   PER-MARKET TIER REACH (Jack 2026-11-19, on the FX walls stepping past
                     the 15c tier: "Up to 25c on cheap tier multiplier if needed"): PATH =
                     {"to": C, "markets": {ticker: ...}}. A side of a market in it that no
                     tier fits but costs <= C c a contract rests the LAST --cheap-tiers
                     multiple (FX: x5) too. pvd_wave_pace's floor check writes it, only
                     for a market its multiple alone can't take to the aim. Missing or
                     unreadable: no reach.
  --fair-file PATH   FAIR LIMITS (Jack 2026-11-13, the after-economic-events FX + metals
                     wave: "Are there Fair value calculated on these markets?" -> "1",
                     stand down the wrong-side quotes and build a fair). PATH =
                     {"fair": {ticker: cents}, "margin": {series: c}, "valid_until": ISO}.
                     After the re-anchor, an in-scope entry's bid limit is at most
                     fair - margin and its ask limit at least fair + margin; margin = the
                     series' base (the file's, else --fair-margin, 3c) + 100 x
                     --fair-vol-err (0.25) x phi(z)|z| -- how far the fair moves under that
                     vol error: 0 at the money and deep in the tails, ~6c at one sd out.
                     Never tighter than --fair-floor (2): a bid at <= 2c and an ask at >= 98c
                     always pass (a fill there costs <= 2c a contract). A side whose touch is
                     past its limit stands out (the bot's "pvd guard ... out (limits ...)").
                     No fair for the ticker, a file past valid_until, or an unreadable file:
                     only the floor sides may rest. Entry note "fair_clamp".
                     The file may also carry (2026-11-14, the after-economic-events
                     weekday fair; Jack: "after-economic events can quote anytime not just
                     when markets are shut, but need a fair value"): "floor": c, which
                     replaces --fair-floor (0 = a ticker with no fair rests NOTHING), and
                     "margin_extra": {ticker: c}, added to that ticker's margin (how far its
                     fair can move before the next refresh). A stale file's floor still holds.

Holds pvd_scan's lock while it reads and writes, so a scan can't overwrite it
(and it waits up to --wait secs for a running scan, then gives up: the next run
catches up). Dry run unless --write.

2028 election wave, Jack 2026-11-06: "i said prioritize quoting" (3c room, after
other makers stepped inside the scan-time limits), "also do 2 and 3" (2-98c
band on the long shots and safe seats, a relight task for the wave) and
"200 a side until $1.30 is banked, then back down" (bank early: Kalshi pays a
period only once it accrues $1, and 816 of 1,722 projected just $1.10-1.50).
2026-11-07 "Yes, follow the book" (cushion 0 + re-anchor 3c every 15 min: at
00:35Z 370 of 1,723 had a side pulled, 362 of them never traded -- the books
had tightened to 1c past the 3c room), and "want to bank $1.30 sooner. go up
to 300 a side where 200 wont bank $1.30 by 6 hours before period end."
"""
import argparse
import json
import math
import os
import re

# A reader (the bot, a wave dashboard) holding the target makes os.replace fail on Windows;
# 40 wave passes lost their list write that way by 11/25 (Jack 2026-11-25: "Yes, add the retry").
from replace_retry import replace_retry  # noqa: E402
import payout_floor  # noqa: E402  (Kalshi's $0.01 minimum: period_line)
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from statistics import NormalDist

HERE = os.path.dirname(os.path.abspath(__file__))
LIST = os.path.join(HERE, "run-logs", "incentive-mm", "post_vote_dead_books.json")
LOCK = os.path.join(HERE, "run-logs", "pvd-scan", "scan.lock")
PUBLIC = "https://api.elections.kalshi.com/trade-api/v2"


def ts(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def period_line(e: dict, now):
    """ONCE KALSHI'S $0.01 MINIMUM COVERS A MARKET'S PERIOD (payout_floor.py's switch, dormant
    until its date is set; Jack 2026-12-30: "Yes", to "stop the steps and top-ups that exist to
    cross $1 and keep sizes where they are. Move the listing bars and pauses to a per-day
    rate"): the $ its period must pace to stay on -- payout_floor.wave_rate's $ a day ($0.10)
    x the period's days -- in place of --pace-off's $ a period, on a wave that runs the pace
    off. And while it is set NO SIZE STEP is taken to reach $1 there: not a hard market's
    (--cap-usd-step), the own-size step, the close-to-$1 step to a series' higher $, nor a $
    limit's. A level a market already holds is kept as the tune keeps any level (only a period
    already running at the date can hold one, with `set --running`). The bank step, the paced
    cut and its release are as they were. None: today's $ a period rules (no date set, an
    earlier period, an entry without a period start, or `payout_floor.py set --no-wave-rules`)."""
    try:
        t0, t1 = ts(e["period_start"]), ts(e["stop"])
    except (KeyError, TypeError, ValueError):
        return None
    rate = payout_floor.wave_rate(t0, now)
    if rate is None:
        return None
    return rate * max(0.0, (t1 - t0).total_seconds()) / 86400.0


def read_dash(url):
    """The wave dashboard's /data payload ("data": now, rows)."""
    req = urllib.request.Request(url, headers={"User-Agent": "pvd_wave_tune"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return (json.load(r) or {}).get("data") or {}


def read_resting_usd():
    """{ticker: {"bid": [contracts, $], "ask": [contracts, $]}} of every resting order (all shards), each by
    its own price: a bid's YES price, an ask's NO price."""
    from kalshi_reads import kalshi_get_all
    out = {}
    for o in kalshi_get_all("/portfolio/orders", {"status": "resting", "limit": 1000}, items_key="orders",
                            max_pages=100) or []:
        bs = o.get("book_side")
        if bs not in ("bid", "ask"):
            sd, ac = o.get("side"), o.get("action")
            if sd not in ("yes", "no") or ac not in ("buy", "sell"):
                continue
            bs = "bid" if (sd == "yes") == (ac == "buy") else "ask"
        try:
            px = float(o.get("yes_price_dollars") if bs == "bid" else o.get("no_price_dollars"))
            n = float(o.get("remaining_count_fp") or o.get("remaining_count") or 0)
        except (TypeError, ValueError):
            continue
        s_ = out.setdefault(o.get("ticker"), {"bid": [0.0, 0.0], "ask": [0.0, 0.0]})[bs]
        s_[0] += n
        s_[1] += px * n
    return out


ONE_SIDE_MIN_S = 600.0


def one_side(prev, seen, now, stamp):
    """ONE SIDE (the docstring): the record {"side": the side counted alone, "since"} and / or
    {"seen": what rests now, "at"} of a state not yet held ONE_SIDE_MIN_S; None = both sides counted.
    `seen` is "bid" / "ask" (that side alone rests), "two", or None (unknown: the record stands)."""
    prev = prev if isinstance(prev, dict) else {}
    conf = prev.get("side") if prev.get("side") in ("bid", "ask") else None
    keep = {k: prev[k] for k in ("side", "since") if k in prev} if conf else {}
    if seen is None:
        return prev or None
    if seen == (conf or "two"):
        return keep or None
    if prev.get("seen") == seen:
        try:
            held = (now - ts(prev["at"])).total_seconds() >= ONE_SIDE_MIN_S
        except (TypeError, ValueError, KeyError):
            held = False
        if not held:
            return prev
        return None if seen == "two" else {"side": seen, "since": prev["at"]}
    return dict(keep, seen=seen, at=stamp)


PERSON_SERIES = frozenset({"KXDPRESPRIMARY", "KXRPRESPRIMARY", "KXDPRESDELEGATE", "KXRPRESDELEGATE", "KXPRESNOMD",
                           "KXPRESNOMR", "KXPRESPERSON", "KXPRESSTATEPERSON"})     # the bot's _CORR_PERSON
CORR_STATUS = os.path.join(HERE, "run-logs", "incentive-mm", "corr_groups.json")
CORR_STATUS_MAX_S = 1800.0          # (the bot writes it every 5 min and on a change)


def person_unwinding(path=None, now=None):
    """{"person:2028:RDES", ...}: the people the bot is buying back (THE CANDIDATE UNWIND, Jack
    2026-12-23), as it marks them in corr_groups.json; empty when that file is missing, unreadable or
    over CORR_STATUS_MAX_S old."""
    now = now or datetime.now(timezone.utc)
    try:
        with open(path or CORR_STATUS, encoding="utf-8") as fh:
            d = json.load(fh)
        if (now - ts(d["generated_at"])).total_seconds() > CORR_STATUS_MAX_S:
            return frozenset()
        return frozenset(k for k, g in (d.get("groups") or {}).items()
                         if k.startswith("person:") and isinstance(g, dict) and g.get("unwinding"))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return frozenset()


def person_unwound(t, keys):
    """Is market `t` one of those people's (`keys`, person_unwinding)?"""
    p = t.split("-")
    if not keys or p[0] not in PERSON_SERIES or len(p) not in (3, 4):
        return False
    return f"person:20{p[len(p) - 2][:2]}:{p[-1]}" in keys


def side_n(e, k):
    """What the bot rests on a side of a list entry: "bid_size"/"ask_size", else "size", else
    its PVD_SIZE 40; a side given as 0 is OFF (0)."""
    v = e.get(k)
    try:
        if v is not None and v != "" and int(v) <= 0:
            return 0
        return max(1, int(v or e.get("size") or 40))
    except (TypeError, ValueError):
        return 0


def read_touches(tickers):
    """{ticker: (best bid c, best ask c, last c)} from /markets reads, 100 a call,
    SIGNED first via kalshi_reads (Kalshi throttles unsigned list reads: the first
    public-only try lost 700 of 1,723 to 429s), 3 tries each; a batch that still
    fails is just missing (counted)."""
    sys.path.insert(0, HERE)
    try:
        import kalshi_reads                     # noqa: E402
    except Exception:  # noqa: BLE001
        kalshi_reads = None
    out, missed = {}, 0
    tickers = sorted(tickers)
    for i in range(0, len(tickers), 100):
        batch = tickers[i:i + 100]
        params = {"tickers": ",".join(batch), "limit": 1000}
        j = None
        for k in range(3):
            try:
                if kalshi_reads is not None:
                    j = kalshi_reads.kalshi_get("/markets", params)
                else:
                    url = PUBLIC + "/markets?" + urllib.parse.urlencode(params)
                    req = urllib.request.Request(url, headers={"User-Agent": "pvd_wave_tune",
                                                               "Accept": "application/json"})
                    with urllib.request.urlopen(req, timeout=20) as r:
                        j = json.load(r)
                if j:
                    break
            except Exception:  # noqa: BLE001 -- 429s and timeouts: back off and retry
                j = None
            time.sleep(2 * (k + 1))
        if j is None:
            missed += len(batch)
            continue
        for m in j.get("markets") or []:
            def c(f):
                try:
                    return float(m.get(f) or 0) * 100
                except (TypeError, ValueError):
                    return 0.0
            out[m["ticker"]] = (c("yes_bid_dollars"), c("yes_ask_dollars"), c("last_price_dollars"))
        time.sleep(0.3)
    return out, missed


_ND = NormalDist()


def fair_margin(base: float, fair_c: float, vol_err: float) -> float:
    """--fair-file's margin (c) at a fair of fair_c: the base + the fair's move under a
    relative vol error of vol_err, 100 x vol_err x phi(z)|z| (z = the fair's normal score)."""
    p = min(max(fair_c / 100.0, 1e-6), 1 - 1e-6)
    z = _ND.inv_cdf(p)
    return base + 100.0 * vol_err * _ND.pdf(z) * abs(z)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--series", required=True, help="comma-separated EXACT series names, or ALL")
    ap.add_argument("--exclude-series", default="", help="comma-separated series left out (with ALL: other waves)")
    ap.add_argument("--exclude-registry", action="store_true",
                    help="also leave out every series of run-logs/pvd-scan/waves.json (pvd_waves.py)")
    ap.add_argument("--since", required=True, help="ISO: only entries whose period_start is at or after this")
    ap.add_argument("--room", type=int, default=0)
    ap.add_argument("--price-min", type=int)
    ap.add_argument("--price-max", type=int)
    ap.add_argument("--bank-size", type=int)
    ap.add_argument("--base-size", type=int)
    ap.add_argument("--bank-usd", type=float, default=1.30)
    ap.add_argument("--bank-hist", help="imm_pvd_watch history.json of the wave's dashboard")
    ap.add_argument("--bank-stale-min", type=float, default=30.0)
    ap.add_argument("--no-drop", action="store_true",
                    help="a market that has banked --bank-usd keeps its size (no drop to --base-size or back to its own)")
    ap.add_argument("--bank-url", help="the wave dashboard's /data, e.g. http://127.0.0.1:8773/data")
    ap.add_argument("--bank-max", type=int)
    ap.add_argument("--bank-by-hrs", type=float, default=6.0)
    ap.add_argument("--cap-usd", type=float, default=0.0,
                    help="$X: a market pacing at --bank-usd or more whose sizes rest more than $X by the touch "
                         "is cut to $X (both sides in proportion) for the rest of its period; 0 = off; "
                         "PVD_CAP_USD=0 turns it off (see the docstring)")
    ap.add_argument("--cap-usd-file",
                    help="{TICKER or SERIES: $X} (JSON, re-read each run): that market's $ cap in place of "
                         "--cap-usd's, which still turns the cap on (Jack 2026-12-04: the 2028 wave's D primaries "
                         "sized to $1 at up to $1.5k -- their $1k cut paced them under $1)")
    ap.add_argument("--cap-usd-file-hard", action="store_true",
                    help="every market in --cap-usd-file is cut to its $ by the touch each run, any pace, "
                         "whatever it rests, never released (Jack 2026-12-04: \"Yes, list at $1.5k\")")
    ap.add_argument("--cap-usd-step", type=float, default=0.0,
                    help="$X: a hard-capped market pacing under --cap-usd-step-under, or a paced cut pacing "
                         "under --cap-usd-release, steps its level up $X (Jack 2026-12-04: \"can go up to "
                         "$2.5k if needed\"; flip -> step: \"Yes, all three\"); 0 = off")
    ap.add_argument("--cap-usd-step-max", type=float, default=2500.0)
    ap.add_argument("--cap-usd-step-aim", type=float, default=0.0,
                    help="$X: a step goes straight to the $ level the market needs to end its period at $X, up to "
                         "--cap-usd-step-need-max, not +--cap-usd-step (Jack 2026-12-23: \"step up the amount needed "
                         "up to 2.5\"); 0 = off")
    ap.add_argument("--cap-usd-step-need-max", type=float, default=2500.0)
    ap.add_argument("--cap-usd-step-max-series", default="",
                    help="SERIES:USD[,...]: the bot's own market $ cap on a series (incentive_mm.MARKET_USD_CAP_SERIES; "
                         "Jack 2026-12-18: $5,000 a strike on the FX and Treasury after-events ladders, $3,000 on crypto "
                         "and the S&P 'if necessary'): its markets' $ limits step to it (LIMIT STEPS), and their $ levels "
                         "step to it too where it is over --cap-usd-step-max")
    ap.add_argument("--cap-usd-near", type=float, default=0.80,
                    help="$X: a market pacing from $X to under --cap-usd-step-under is close to the payout "
                         "floor and may step to --cap-usd-near-max-series")
    ap.add_argument("--cap-usd-near-max-series", default="",
                    help="SERIES:USD[,...]: how far a market close to $1 steps, past its series' own ceiling (Jack "
                         "2026-12-19: \"Any still quoting but close (.8 pacing or more) can go higher up to 8k\"; the "
                         "bot's IMM_MARKET_USD_CAP_NEAR_SERIES); PVD_CAP_NEAR=0 turns it off (see the docstring)")
    ap.add_argument("--limit-base", type=float, default=2500.0,
                    help="the $ the bot rests on a market whose limit has not stepped (its IMM_MARKET_USD_CAP)")
    ap.add_argument("--cap-usd-step-under", type=float, default=1.00)
    ap.add_argument("--cap-usd-step-min", type=float, default=30.0)
    ap.add_argument("--cap-usd-step-name-room", type=float, default=145000.0,
                    help="a step holds while the name's resting bids plus the step would pass this "
                         "($5k under the bot's IMM_NAME_BID_CAP_USD, $150k since 2026-12-22)")
    ap.add_argument("--cap-usd-step-own", type=float, default=0.0,
                    help="$X: with --cap-usd-step on, a market no cap holds that paces from $X to under "
                         "--cap-usd-step-under at its own size steps up too (Jack 2026-12-04: \"Yes, extend "
                         "it\"); 0 = off; PVD_CAP_STEP_OWN=0 turns it off")
    ap.add_argument("--cap-usd-step-own-skip", default="",
                    help="SERIES[,SERIES...]: series the own-size step leaves alone")
    ap.add_argument("--cap-usd-step-own-one-side", action="store_true",
                    help="a market that rests one side only (the other past the fair) has its own-size level counted "
                         "on that side alone; PVD_CAP_STEP_ONE_SIDE=0 turns it off (see the docstring)")
    ap.add_argument("--cap-usd-step-own-only", default="",
                    help="SERIES[,SERIES...]: the own-size step covers only these series (empty: every one)")
    ap.add_argument("--cap-usd-release", type=float, default=1.10,
                    help="a capped market pacing under this 30+ min after its cut gets its sizes back")
    ap.add_argument("--cap-usd-recut-min", type=float, default=60.0,
                    help="minutes after a release before the market is judged afresh and cut again if it qualifies "
                         "(pacing >= --bank-usd, resting more than $X); < 0 = released for the rest of the period")
    ap.add_argument("--pace-off", type=float, default=0.0,
                    help="$X: a market quoting to earn whose pace this period is under $X on --pace-off-reads "
                         "reads, --pace-off-after-h h or more into its period, rests nothing for the rest of "
                         "the period (back at its relight); 0 = off; PVD_PACE_OFF=0 turns it off")
    ap.add_argument("--pace-off-after-h", type=float, default=19.0,
                    help="hours after the period started (or the market was listed, if later) before a read counts")
    ap.add_argument("--pace-off-reads", type=int, default=2,
                    help="reads in a row under --pace-off before the market goes off")
    ap.add_argument("--pace-off-log", default=None,
                    help="PATH: each market a written run turns off, one JSON line (default: pace_off.jsonl "
                         "beside --bank-hist; \"\" = none)")
    ap.add_argument("--pace-off-gap-min", type=float, default=10.0,
                    help="minutes between two reads that count (a by-hand run right after a pass is not a 2nd read)")
    ap.add_argument("--twin-block", type=float, default=0.0,
                    help="N: in a two-leg D/R event, when one leg holds >= N contracts (Kalshi position), the "
                         "other leg's side that makes the same bet rests 0 -- off: the bot rests only an order that closes a "
                         "position there (long YES on D -> R's ask; short -> R's bid)")
    ap.add_argument("--twin-skip", default="",
                    help="T1,T2 (tickers or series): the twin block leaves these markets alone -- each quotes "
                         "both sides whatever its twin holds (Jack 2026-12-06: \"KXPRESSTATE-NC-28-R should quote "
                         "even though its sibling has fills\")")
    ap.add_argument("--side-cap", action="append", default=[],
                    help="SERIES:C:N -- a side of SERIES whose fill ties up >= C c a contract rests N "
                         "(0 = off: the bot rests only an order that closes a position, 1b58188). "
                         "TICKER:C:N holds that market alone, before any series' or ALL cap, at exactly N: "
                         "no multiple, bank step or $ step moves it (Jack 2026-12-26: \"Do 2\"). "
                         "ALL.ask:C:N (or SERIES.ask, .bid) holds that one side of every such market the "
                         "same way, after a TICKER's own and before any plain cap (Jack 2026-12-27: "
                         "\"Remove 10c ask but quote at 300 size and cap at 300 size\")")
    ap.add_argument("--pause-at", action="append", default=[],
                    help="SERIES:C -- a market of SERIES at C c+ (bid or last) quotes nothing, or only the "
                         "side that unwinds its position; resumes under C - 2")
    ap.add_argument("--pin", action="append", default=[],
                    help="TICKER:N -- that market rests N a side: no --size-mult, bank step or cheap tier")
    ap.add_argument("--pin-series", action="append", default=[],
                    help="SERIES:N[:flat] -- --pin for every market of the series (a --pin of the market wins)")
    ap.add_argument("--hold-max", action="store_true",
                    help="a market raised to --bank-max stays there for its period (no step back down "
                         "to --bank-size before it banks)")
    ap.add_argument("--size-mult", type=float, default=1.0,
                    help="every size is X times what the rules give (bank size, bank max, base size, a banked "
                         "market's kept size; the cheap tiers multiply it); the bank-early test stays on the "
                         "unscaled --bank-size. Applied once per entry (its size_mult key)")
    ap.add_argument("--flip-through", action="store_true",
                    help='set "flip_through" (the bot: the reducing side rests its size + the position)')
    ap.add_argument("--no-halts", action="store_true",
                    help='set "no_halts" (the bot: no sweep breaker, tape trigger, group or toxic halt on the series)')
    ap.add_argument("--halts-on", action="store_true",
                    help="clear no_halts from the entries in scope (the bot's breakers and halts apply again)")
    ap.add_argument("--cheap-mult", type=float, help="the cheap side rests this x the size")
    ap.add_argument("--cheap-px", type=float, default=5.0, help="cheap = a bid touch <= this c / an ask touch >= 100 - this c")
    ap.add_argument("--series-tier", action="append", default=[],
                    help="SERIES:SIDE:C:X -- for that series a SIDE (bid/ask) costing <= C c rests X x the size, ahead of --cheap-tiers")
    ap.add_argument("--cost-mult", action="append", default=[],
                    help="SERIES:SIDE:C:M -- a SIDE (bid/ask) of SERIES whose touch costs <= C c rests as if its "
                         "market's own multiple were M (never below it); back to its own once the touch leaves C "
                         "(Jack 2026-11-26: \"5x only on 1c though\"). PVD_COST_MULT=0 turns every one off")
    ap.add_argument("--cheap-tiers", default="", help="C:X,... -- a side costing <= C c a contract rests X x the size (first tier that fits)")
    ap.add_argument("--follow-book", action="store_true",
                    help='set "follow_book" (the bot keeps the listed limits with a last trade too) and re-anchor traded entries as well')
    ap.add_argument("--cushion", type=int)
    ap.add_argument("--reanchor", type=int)
    ap.add_argument("--reanchor-step", type=int, default=5,
                    help="a re-anchor moves bid_max up / ask_min down at most this c a run (0 = no cap)")
    ap.add_argument("--reanchor-jump", type=int, default=10,
                    help="a side whose touch jumped this c+ toward the taker since the last run keeps its limit (0 = off)")
    ap.add_argument("--size-mult-file",
                    help="{ticker: X}: that market's sizes are --size-mult x X (applied once per entry)")
    ap.add_argument("--side-mult-file",
                    help='{ticker: {"bid": X, "ask": Y}}: that side rests X x what it rests now (tiers, cost '
                         "multiple and a --side-cap's N included); last step, never on a pinned market. "
                         "PVD_SIDE_MULT=0 turns it off")
    ap.add_argument("--tier-file",
                    help='{"to": C, "markets": {ticker: ...}}: a side of a market in it that no tier fits but '
                         "costs <= C c rests the last --cheap-tiers multiple (the floor check's per-market reach)")
    ap.add_argument("--fair-file",
                    help='{"fair": {ticker: cents}, "margin": {series: c}, "valid_until": ISO}: after the '
                         "re-anchor, bid limit <= fair - margin and ask limit >= fair + margin (see the docstring)")
    ap.add_argument("--fair-margin", type=float, default=3.0,
                    help="--fair-file's base margin c (the file's per-series margin wins)")
    ap.add_argument("--fair-vol-err", type=float, default=0.25,
                    help="--fair-file: margin += 100 x this x phi(z)|z|, the fair's move under this relative vol error")
    ap.add_argument("--fair-floor", type=int, default=2,
                    help="--fair-file: a bid at <= this c and an ask at >= 100 - this c always pass")
    ap.add_argument("--note", default="")
    ap.add_argument("--wave-added", default="",
                    help="ISO: the registry wave's creation time, written on every entry in scope (the bot: "
                         "UNWIND_ONLY_WAVES covers only waves added before the switch; Jack 2026-11-08)")
    ap.add_argument("--wait", type=int, default=120)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    payout_floor.load()                     # Kalshi's $0.01 minimum, once its date is set
    series = {s.strip() for s in a.series.split(",") if s.strip()}
    tiers = sorted((float(c), float(m)) for c, m in (x.split(":") for x in a.cheap_tiers.split(",") if x.strip()))
    if not tiers and a.cheap_mult:
        tiers = [(a.cheap_px, a.cheap_mult)]
    stiers = {}                         # {(series, 'bid_size'/'ask_size'): [(C, X), ...]}
    for x in a.series_tier:
        ss, sd, cc, mm = x.split(":")
        stiers.setdefault((ss, sd + "_size"), []).append((float(cc), float(mm)))
    for v in stiers.values():
        v.sort()
    # COST MULTIPLE (--cost-mult SERIES:SIDE:C:M, Jack 2026-11-26 on the 2028 R-primary long
    # shots, their YES bids at a 1c wall after Kalshi's Thursday pause: "5x only on 1c though"):
    # that side, while its touch costs <= C c, rests as if the market's own multiple were M --
    # x M / its multiple on top of its tier, never less than it would rest anyway. Price-bound:
    # a bid back at 3-5c rests its usual size again.
    cmults = {}                         # {(series, 'bid_size'/'ask_size'): (C, M)}
    if os.environ.get("PVD_COST_MULT", "1").strip().lower() not in ("0", "off", "false", "no"):
        for x in a.cost_mult:
            ss, sd, cc, mm = (p.strip() for p in x.split(":"))
            cmults[(ss, sd + "_size")] = (float(cc), float(mm))
    n_cmult_sides, cmult_mk = 0, set()
    exclude ={s.strip() for s in (a.exclude_series or "").split(",") if s.strip()}
    if a.exclude_registry:
        # the registry's waves (pvd_waves.py) tune themselves in pass 7; a catch-all pass
        # (--series ALL) must leave them alone or the two passes fight every run
        try:
            with open(os.path.join(os.path.dirname(LIST), "..", "pvd-scan", "waves.json"), encoding="utf-8") as fh:
                exclude |= {s for w in (json.load(fh).get("waves") or {}).values()
                            for s in (w.get("series") or []) + (w.get("near") or [])}
        except (OSError, ValueError):
            pass
    all_series = series == {"ALL"}
    pause_at = {x.split(":")[0].strip(): float(x.split(":")[1]) for x in a.pause_at if ":" in x}
    side_caps = [(x.split(":")[0].strip(), float(x.split(":")[1]), int(x.split(":")[2]))
                 for x in a.side_cap if x.count(":") == 2]
    # A MARKET'S OWN SIDE CAP (Jack 2026-12-26: "Do 2", to "Sell to them", the $5,000 trial of asks on
    # seven dark presidential primaries): TICKER:C:N goes before every series' / ALL cap, whatever the
    # order, and rests exactly N. The $ steps leave the side out: they size and count the other side as
    # if this one were off, so a level never scales it and its resting $ never steps the other side up
    tcaps: dict = {}
    for cs_, cc_, cn_ in side_caps:
        if "-" in cs_:
            tcaps.setdefault(cs_, []).append((cc_, cn_))
    side_caps = [c for c in side_caps if "-" not in c[0]]
    # ONE SIDE'S OWN CAP ON EVERY MARKET (Jack 2026-12-27: "Remove 10c ask but quote at 300 size and cap at
    # 300 size"): ALL.ask:C:N / SERIES.ask:C:N (.bid alike) holds that side as a market's own cap does, at
    # exactly N. ALL:90.01:300 would also rest the 90c+ bids and take each market's side multiple
    scaps = []
    for cs_, cc_, cn_ in side_caps:
        s_, _dot, sd_ = cs_.rpartition(".")
        if s_ and sd_ in ("bid", "ask"):
            scaps.append((s_, sd_ + "_size", cc_, cn_))
    side_caps = [c for c in side_caps if c[0].rpartition(".")[2] not in ("bid", "ask")]
    pins, pin_flat = {}, set()
    for x in a.pin:                 # TICKER:N or TICKER:N:flat
        pp = [s.strip() for s in x.split(":")]
        if len(pp) >= 2:
            pins[pp[0]] = int(pp[1])
            if len(pp) > 2 and pp[2].lower() == "flat":
                pin_flat.add(pp[0])
    pin_series, pin_series_flat = {}, set()
    for x in a.pin_series:          # SERIES:N or SERIES:N:flat
        pp = [s.strip() for s in x.split(":")]
        if len(pp) >= 2:
            pin_series[pp[0]] = int(pp[1])
            if len(pp) > 2 and pp[2].lower() == "flat":
                pin_series_flat.add(pp[0])

    def in_scope(t: str) -> bool:
        s = t.split("-")[0]
        return (all_series or s in series) and s not in exclude
    since = ts(a.since)
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    tmult, tmult_why, off_by_file = {}, "", set()
    if a.size_mult_file:
        try:
            with open(a.size_mult_file, encoding="utf-8") as fh:
                tmult = {str(k): float(v) for k, v in (json.load(fh) or {}).items() if float(v) >= 0}
            # a 0 is OFF (Jack 2026-11-14: "stop quoting the rest"): that market is pinned
            # at 0 a side -- it rests nothing but the order that closes a position
            for k in [k for k, v in tmult.items() if v == 0]:
                pins.setdefault(k, 0)
                off_by_file.add(k)
                del tmult[k]
        except (OSError, ValueError, TypeError, AttributeError) as ex:
            tmult_why = f"; size-mult file unreadable ({ex}): x1"
            tmult = {}
    # PER-MARKET TIER REACH (--tier-file, Jack 2026-11-19: "Up to 25c on cheap tier multiplier if
    # needed"): {ticker: C} -- that market's sides past every tier but costing <= C c rest the
    # last tier's multiple. No file yet (nothing granted) = none
    tier_ext, tier_why = {}, ""
    if a.tier_file and os.path.exists(a.tier_file):
        try:
            with open(a.tier_file, encoding="utf-8") as fh:
                _td = json.load(fh) or {}
            _to = float(_td.get("to") or 0)
            if _to > 0:
                tier_ext = {str(k): _to for k in (_td.get("markets") or {})}
        except (OSError, ValueError, TypeError, AttributeError) as ex:
            tier_why = f"; tier file unreadable ({ex}): no reach"
            tier_ext = {}
    # PER-MARKET SIDE MULTIPLES (--side-mult-file, Jack 2026-11-27 on the 2028 wave's markets
    # pacing under $1: "raise bids 2x, asks by 1.25"): {ticker: {"bid_size": X, "ask_size": Y}}
    smults, smult_why = {}, ""
    ucap_why = ""
    if a.cap_usd > 0 and os.environ.get("PVD_CAP_USD", "1").strip().lower() in ("0", "off", "false", "no"):
        a.cap_usd, ucap_why = 0.0, "; $ cap: off (PVD_CAP_USD=0)"
    # OWN-SIZE STEP (--cap-usd-step-own, Jack 2026-12-04 "Yes, extend it"): its own kill switch
    own_why = ""
    if a.cap_usd_step_own > 0 and os.environ.get("PVD_CAP_STEP_OWN", "1").strip().lower() in ("0", "off", "false", "no"):
        a.cap_usd_step_own, own_why = 0.0, "; own-size step: off (PVD_CAP_STEP_OWN=0)"
    if a.cap_usd_step_own_one_side and os.environ.get("PVD_CAP_STEP_ONE_SIDE", "1").strip().lower() in ("0", "off", "false", "no"):
        a.cap_usd_step_own_one_side, own_why = False, own_why + "; one side: off (PVD_CAP_STEP_ONE_SIDE=0)"
    own_skip = {x_.strip() for x_ in str(a.cap_usd_step_own_skip or "").split(",") if x_.strip()}
    own_only = {x_.strip() for x_ in str(a.cap_usd_step_own_only or "").split(",") if x_.strip()}
    def series_usd(flag_: str, spec_) -> dict:
        """{series: $} of SERIES:USD[,...]; a bad item stops the run."""
        out_: dict = {}
        for x_ in str(spec_ or "").split(","):
            if x_.strip():
                ser_, usd_ceil = x_.split(":")
                if not ser_.strip() or not 0 < float(usd_ceil) <= 10000:
                    raise SystemExit(f"{flag_}: {x_!r} (SERIES:USD, over 0 and at most 10,000)")
                out_[ser_.strip()] = float(usd_ceil)
        return out_

    smax_by = series_usd("--cap-usd-step-max-series", a.cap_usd_step_max_series)   # {series: its step ceiling $}
    # CLOSE TO $1 (--cap-usd-near-max-series): {series: $}, and {ticker: the $ it may step to this run}
    near_by, near_top = series_usd("--cap-usd-near-max-series", a.cap_usd_near_max_series), {}
    if near_by and os.environ.get("PVD_CAP_NEAR", "1").strip().lower() in ("0", "off", "false", "no"):
        near_by, own_why = {}, own_why + "; close to $1: off (PVD_CAP_NEAR=0)"

    def step_to(t_: str, cur_: float, proj__, row_) -> float:
        """The $ level market `t_` steps to from `cur_`: what it needs to end its period at
        --cap-usd-step-aim (STEP BY THE NEED), else cur_ + --cap-usd-step; never past smax."""
        plain_ = min(smax(t_), cur_ + a.cap_usd_step)
        most_ = min(smax(t_), a.cap_usd_step_need_max)
        if a.cap_usd_step_aim <= 0 or cur_ <= 0 or cur_ >= most_ - 0.5 or proj__ is None or proj__ >= a.cap_usd_step_aim:
            return plain_
        try:
            est_ = max(0.0, float((row_ or {}).get("period_est") or 0))
        except (TypeError, ValueError):
            est_ = 0.0
        ahead_ = proj__ - est_                      # what it still accrues at the size it rests now
        if ahead_ < 0.005:
            return plain_
        to_ = float(math.ceil(cur_ * (a.cap_usd_step_aim - est_) / ahead_))
        if to_ > most_:                             # past what one step may reach: never less than +$X was
            to_ = max(most_, min(to_, plain_))
        if name_rest.get((t_.split("-")[0], t_.split("-")[-1]), 0.0) + (to_ - cur_) > a.cap_usd_step_name_room:
            return min(to_, plain_)
        return to_

    step_txt = (f"by the need (to pace ${a.cap_usd_step_aim:.2f}, at most ${a.cap_usd_step_need_max:,.0f}; "
                f"${a.cap_usd_step:g} past it)" if a.cap_usd_step_aim > 0 else f"${a.cap_usd_step:g}")

    def smax(t_: str) -> float:
        """The most a market's $ level steps to: --cap-usd-step-max, or its series' own cap where that is
        more, or past both what it may step to close to $1 (near_top)."""
        return max(float(a.cap_usd_step_max), smax_by.get(t_.split("-")[0], 0.0), near_top.get(t_, 0.0))

    def ltop(t_: str) -> float:
        """(LIMIT STEPS) the most the bot may rest on it: its series' own cap (past it, near_top), else --limit-base."""
        return max(smax_by.get(t_.split("-")[0], float(a.limit_base)), near_top.get(t_, 0.0))

    def limit_of(t_: str, um_) -> float:
        """(LIMIT STEPS) the $ the bot lets the market's orders add: its "usd_max", at least --limit-base."""
        try:
            return min(ltop(t_), max(float(a.limit_base), float((um_ or {}).get("usd") or 0)))
        except (TypeError, ValueError):
            return float(a.limit_base)
    n_lstep = n_lim = n_near = 0
    smax_txt = "".join(f", ${c_:,.0f} on {'/'.join(sorted(s_ for s_, v_ in smax_by.items() if v_ == c_))}"
                       for c_ in sorted(set(smax_by.values())))
    # PER-MARKET $ CAP (--cap-usd-file, Jack 2026-12-04 "Yes, size up the 32" -- the 2028 wave's D
    # primaries pacing $0.75-1, sized to their $1 size "with the cap at $1.5k for those markets"):
    # {TICKER or SERIES: $X}, that market's cut level in place of --cap-usd's (a ticker over its
    # series). 17 of the 32 were flipping on the wave's $1k cut: pacing $1.30+ at their full size,
    # cut to $1,000 they paced $0.83-0.99 -- under the $1 a period pays nothing under -- and were
    # released, re-cut, released (4 flips by 13:36Z). --cap-usd still turns the cap on and off.
    ucap_at: dict = {}
    if a.cap_usd > 0 and a.cap_usd_file:
        try:
            with open(a.cap_usd_file, encoding="utf-8") as fh:
                ucap_at = {str(k): float(v) for k, v in (json.load(fh) or {}).items() if float(v) > 0}
        except (OSError, ValueError, TypeError, AttributeError) as ex:
            ucap_why += f"; $ cap file unreadable ({ex}): the wave's ${a.cap_usd:g} for every market"
            ucap_at = {}
    poff_why = ""
    poff_new_rows: list = []
    if a.pace_off > 0 and os.environ.get("PVD_PACE_OFF", "1").strip().lower() in ("0", "off", "false", "no"):
        a.pace_off, poff_why = 0.0, "; pace off: off (PVD_PACE_OFF=0)"
    if a.side_mult_file and os.environ.get("PVD_SIDE_MULT", "1").strip().lower() in ("0", "off", "false", "no"):
        smult_why = " off (PVD_SIDE_MULT=0)"
    elif a.side_mult_file:
        try:
            with open(a.side_mult_file, encoding="utf-8") as fh:
                _sd = json.load(fh) or {}
            for k_, v_ in _sd.items():
                if str(k_).startswith("_") or not isinstance(v_, dict):
                    continue
                xs_ = {sd_ + "_size": float(v_[sd_]) for sd_ in ("bid", "ask")
                       if v_.get(sd_) is not None and float(v_[sd_]) > 0 and abs(float(v_[sd_]) - 1.0) > 1e-9}
                if xs_:
                    smults[str(k_)] = xs_
        except (OSError, ValueError, TypeError, AttributeError) as ex:
            smult_why = f" unreadable ({ex}): none"
            smults = {}
    n_smult_sides, smult_mk = 0, set()
    # FAIR LIMITS (--fair-file): None = off; {} = on with no usable fair (floors only)
    fair_map, fair_base, fair_extra, fair_why = None, {}, {}, ""
    fair_floor = a.fair_floor
    if a.fair_file:
        try:
            with open(a.fair_file, encoding="utf-8") as fh:
                _fd = json.load(fh)
            fair_map = {k: float(v) for k, v in (_fd.get("fair") or {}).items()}
            fair_base = {k: float(v) for k, v in (_fd.get("margin") or {}).items()}
            fair_extra = {k: float(v) for k, v in (_fd.get("margin_extra") or {}).items()}
            if _fd.get("floor") is not None:
                fair_floor = max(0, min(49, int(_fd["floor"])))
            if _fd.get("valid_until") and now >= ts(_fd["valid_until"]):
                fair_why = f"fair file stale since {_fd['valid_until']}"
                fair_map = {}
        except (OSError, ValueError, TypeError, AttributeError) as ex:
            fair_why = f"fair file unreadable ({ex})"
            fair_map = {}

    # the touches are read BEFORE the lock (18 calls for ~1,700 markets), so the
    # lock is held only for the read-modify-write of the list
    touch, missed = {}, 0
    if a.reanchor is not None or tiers or stiers or side_caps or tcaps or scaps or a.twin_block or a.cap_usd > 0:
        pre = json.load(open(LIST, encoding="utf-8")).get("markets") or {}
        touch, missed = read_touches([t for t in pre if in_scope(t)])
    rest_usd, rest_why = None, ""
    if a.cap_usd > 0:
        try:
            rest_usd = read_resting_usd()
        except Exception as ex:  # noqa: BLE001
            rest_why = f", resting read failed ({str(ex)[:80]}): no new cuts"
    # (STEP UP) a name's resting bids on Kalshi: {(series, name): $}, the name being the ticker's last part
    name_rest: dict = {}
    for t_, sd_ in (rest_usd or {}).items():
        k_ = (str(t_).split("-")[0], str(t_).split("-")[-1])
        try:
            name_rest[k_] = name_rest.get(k_, 0.0) + float(sd_["bid"][1])
        except (TypeError, ValueError, KeyError, IndexError):
            pass
    # TWIN BLOCK: the account's positions (Kalshi, so fills from before any dashboard's
    # history count) and the two-leg D/R events on the list
    acct_pos, twin_of = {}, {}
    # TWIN SKIP (Jack 2026-12-06: "KXPRESSTATE-NC-28-R should quote even though its sibling has fills"):
    # NC-D short 300 held NC-R's bid at 0; quoting its ask alone NC-R paced $0.35 and the pace-off took it
    # off for the week. A market (or series) named here keeps both sides whatever its twin holds.
    twin_skip = {x_.strip() for x_ in str(a.twin_skip or "").split(",") if x_.strip()}
    twin_skipped: set = set()
    if a.twin_block:
        try:
            from kalshi_reads import kalshi_get_all
            for x in kalshi_get_all("/portfolio/positions", {"limit": 1000, "count_filter": "position"},
                                    items_key="market_positions") or []:
                v = float(x.get("position_fp") or x.get("position") or 0)
                if v:
                    acct_pos[x["ticker"]] = v
        except Exception as ex:  # noqa: BLE001
            print(f"{stamp} ! twin block: position read failed ({ex}); no twin caps this run")
            acct_pos = None
        evs = {}
        for t_ in (json.load(open(LIST, encoding="utf-8")).get("markets") or {}):
            evs.setdefault(t_.rsplit("-", 1)[0], []).append(t_)
        for ev, ts_ in evs.items():
            if len(ts_) == 2 and {x.rsplit("-", 1)[1] for x in ts_} == {"D", "R"}:
                twin_of[ts_[0]], twin_of[ts_[1]] = ts_[1], ts_[0]
    if a.write:
        t0 = time.time()
        while os.path.exists(LOCK) and time.time() - os.path.getmtime(LOCK) < 1500:
            if time.time() - t0 > a.wait:
                print(f"{stamp} scan.lock held for {a.wait}s -- not writing (the next run catches up)")
                return 2
            time.sleep(3)
        open(LOCK, "w").close()
    bank = None                     # {ticker: [period_start, banked $]} or None = sizes untouched
    rows = {}                       # /data rows by ticker (rate, size, hrs_left, rest_ct)
    bank_msg = ""
    if (a.bank_size or a.cap_usd > 0 or a.pace_off > 0) and a.bank_url:
        what_ = "bank sizing" if a.bank_size else "dashboard read ($ cap / pace off)"
        try:
            d = read_dash(a.bank_url)
            age_min = (datetime.now(timezone.utc) - ts(d["now"])).total_seconds() / 60.0
            if age_min > a.bank_stale_min:
                bank_msg = f"; {what_} SKIPPED: {a.bank_url} is {age_min:.0f} min old"
            else:
                rows = {x["ticker"]: x for x in d.get("rows") or []}
                if a.bank_size:
                    bank = {t: [x.get("period"), float(x.get("period_est") or 0)] for t, x in rows.items()}
        except Exception as ex:  # noqa: BLE001
            bank_msg = f"; {what_} SKIPPED: {a.bank_url}: {ex}"
    elif a.bank_size and a.bank_hist:
        try:
            age_min = (time.time() - os.path.getmtime(a.bank_hist)) / 60.0
            if age_min > a.bank_stale_min:
                bank_msg = f"; bank sizing SKIPPED: {a.bank_hist} is {age_min:.0f} min old"
            else:
                bank = json.load(open(a.bank_hist, encoding="utf-8")).get("pcum") or {}
        except (OSError, ValueError) as ex:
            bank_msg = f"; bank sizing SKIPPED: {ex}"
    try:
        cur = json.load(open(LIST, encoding="utf-8"))
        n_room = n_band = n_seen = n_up = n_down = n_banked = n_cush = n_anch = n_traded = n_max = n_flip = n_nohalt = n_cheap = n_cheap_note = n_follow = n_scaled = n_pin = n_capped = n_touch = n_wadd = 0
        n_reach_sides, reach_mk = 0, set()
        n_pause = n_pause_off = n_pause_unw = 0
        n_fair = n_fair_none = 0
        n_ucap = n_ucap_new = n_ucap_rel = n_ucap_lift = n_ucap_recut = n_ucap_hard = 0
        n_step = n_step_room = n_stepped = 0
        p_unw = person_unwinding(now=now)     # (THE CANDIDATE UNWIND) the people the bot is buying back
        n_alone = 0                           # (ONE SIDE) markets whose level is counted on the one side they rest
        n_pstep = n_plvl = n_pstep_room = 0    # (FLIP -> STEP) paced cuts stepped / held above --cap-usd / held by the name room
        n_own = n_ostep = n_ostep_room = 0     # (OWN-SIZE STEP) records held / stepped this run / held by the name room
        n_otake = n_rtake = 0                  # (OWN-SIZE STEP TAKEOVER) paced cuts handed to it this run / of them, released
        usd_cut, ucap_snap = 0.0, {}
        n_poff = n_poff_new = n_poff_pend = n_poff_lift = 0
        n_poff_cap = 0                     # not judged: the $ cap holds them
        n_cent = 0                         # in a period under Kalshi's $0.01 minimum (period_line)
        poff_snap: dict = {}
        # the bank sizes, set here too: a run with no unpinned live entry never reaches
        # the per-entry lines below, and the summary used to crash on M (pass 4, every
        # run from 05:00Z 11/08, once the 2028 programs ended -- nothing was written)
        B = int(round(a.bank_size * a.size_mult)) if a.bank_size else 0
        M = int(round(a.bank_max * a.size_mult)) if a.bank_max else 0

        def tcap_sides(t: str, e: dict) -> dict:
            """{side key: N} for the sides this market's OWN --side-cap (TICKER:C:N) holds, then the
            sides an ALL.ask / SERIES.ask (.bid) one does: by the touch, a side with none by its limit
            on the list (bid_max / ask_min)."""
            mine = [x for x in scaps if x[0] in ("ALL", "*", t.split("-")[0])]
            if t not in tcaps and not mine:
                return {}
            yb, ya = touch[t][:2] if t in touch else (0.0, 0.0)
            try:
                cost = {"bid_size": yb if yb > 0 else float(e.get("bid_max") or 0),
                        "ask_size": 100 - ya if 0 < ya < 100 else 100.0 - float(e.get("ask_min") or 0)}
            except (TypeError, ValueError):
                return {}
            out = {}
            for k, c in cost.items():
                n = next((n_ for c_, n_ in tcaps.get(t, ()) if c >= c_), None)
                if n is None:
                    n = next((n_ for _s, k_, c_, n_ in mine if k_ == k and c >= c_), None)
                if n is not None:
                    out[k] = n
            return out

        def caps_for(t: str, e: dict, side_x: dict | None = None) -> dict:
            """{side key: N} for the sides --side-cap holds, by the touch. SERIES "ALL"
            caps every in-scope market (Jack 2026-11-07: "turn off quoting 90c+"). A
            capped side that reduces our position (the wave dashboard's "pos") still
            clears it: with flip-through the bot adds the position to N; without, the
            side rests the position. N = 0 is OFF (Jack 2026-11-08: "why even have a
            probe?"): 0 is written as is, and the bot sizes the order that closes a
            position from the live position each cycle (1b58188). side_x ({side key: X},
            --side-mult-file) raises an N >= 1 to N x X on this market; a 0 stays 0. A market's
            own cap (TICKER:C:N) goes first, at exactly N."""
            out: dict = {}
            capwhy.clear()
            if t not in touch:
                return out
            # the twin leg holds the same bet: block that side here -- 0, OFF (Jack
            # 2026-11-08: "why even have a probe?"; it was a 1-lot, which the sweeps
            # took; the bot rests only an order that closes a position there, 1b58188)
            if a.twin_block and acct_pos is not None and t in twin_of and (t in twin_skip or t.split("-")[0] in twin_skip):
                if abs(acct_pos.get(twin_of[t], 0.0)) >= a.twin_block:
                    twin_skipped.add(t)             # (TWIN SKIP) it would have blocked a side here
            elif a.twin_block and acct_pos is not None and t in twin_of:
                p_tw = acct_pos.get(twin_of[t], 0.0)
                if p_tw >= a.twin_block:
                    out["ask_size"], capwhy["ask_size"] = 0, f"twin {twin_of[t].rsplit('-', 1)[1]} long {p_tw:.0f}"
                elif p_tw <= -a.twin_block:
                    out["bid_size"], capwhy["bid_size"] = 0, f"twin {twin_of[t].rsplit('-', 1)[1]} short {-p_tw:.0f}"
            own_n = tcap_sides(t, e)
            if not side_caps and not own_n:
                return out
            yb, ya, _lp = touch[t]
            cost = {"bid_size": yb if yb > 0 else None, "ask_size": 100 - ya if 0 < ya < 100 else None}
            pos_c = float((rows.get(t) or {}).get("pos") or 0) if rows else 0.0
            for k, n_ in own_n.items():
                if k not in out:                # (not already blocked by the twin rule)
                    reduces = (k == "bid_size" and pos_c <= -1) or (k == "ask_size" and pos_c >= 1)
                    out[k] = (max(n_, int(abs(pos_c)))
                              if n_ >= 1 and reduces and not e.get("flip_through") else n_)
            for cs_, cc_, cn_ in side_caps:
                if cs_ in ("ALL", "*") or t.split("-")[0] == cs_:
                    for k, c in cost.items():
                        if c is not None and c >= cc_:
                            if k in out:
                                continue        # already blocked by the twin rule
                            reduces = (k == "bid_size" and pos_c <= -1) or (k == "ask_size" and pos_c >= 1)
                            n_ = (max(1, int(round(cn_ * side_x[k])))
                                  if cn_ >= 1 and side_x and k in side_x else cn_)
                            # (N = 0 is OFF: the bot sizes the closing order live, 1b58188)
                            out[k] = (max(n_, int(abs(pos_c)))
                                      if n_ >= 1 and reduces and not e.get("flip_through") else n_)
            return out
        capwhy: dict = {}
        for t, e in (cur.get("markets") or {}).items():
            if not in_scope(t):
                continue
            try:
                if ts(e["stop"]) <= now or (e.get("period_start") and ts(e["period_start"]) < since):
                    continue
            except (KeyError, ValueError):
                continue
            n_seen += 1
            # (THE $0.01 MINIMUM, period_line) its own step line and pace-off line
            line_ = period_line(e, now)
            n_cent += line_ is not None
            step_under_ = a.cap_usd_step_under if line_ is None else 0.0
            pace_off_ = a.pace_off if line_ is None or a.pace_off <= 0 else line_
            # $ CAP (--cap-usd), first: a market the cap cut gets the sizes it had before the cut
            # back, so every step below works on its own sizes; the cut is made again at the end.
            # Sizes changed since the cut (by hand, a resize) stand as they are.
            if "usd_cap" in e or a.cap_usd > 0:
                ucap_snap[t] = json.dumps({k: e.get(k) for k in ("size", "bid_size", "ask_size", "usd_cap", "usd_max")},
                                          sort_keys=True)
            # PACE OFF (--pace-off): an off market gets the sizes it had before the off back first,
            # so every step below works on its own sizes; the off is made again last
            if "pace_off" in e or a.pace_off > 0:
                poff_snap[t] = json.dumps({k: e.get(k) for k in ("size", "bid_size", "ask_size", "pace_off")},
                                          sort_keys=True)
            po_prev = e.pop("pace_off", None)
            po_prev = po_prev if isinstance(po_prev, dict) else None
            if po_prev and isinstance(po_prev.get("pre"), dict):
                if all(e.get(k) == v for k, v in (po_prev.get("set") or {}).items()):
                    for k, v in po_prev["pre"].items():
                        if v is None:
                            e.pop(k, None)
                        else:
                            e[k] = v
                if a.pace_off <= 0:
                    n_poff_lift += 1
            uc_prev = e.pop("usd_cap", None)
            uc_prev = uc_prev if isinstance(uc_prev, dict) else None
            um_prev = e.pop("usd_max", None)            # (LIMIT STEPS) its $ limit, this period's only
            if not (isinstance(um_prev, dict) and um_prev.get("period") == (e.get("period_start") or "wave-1104")
                    and ltop(t) > a.limit_base):
                um_prev = None
            if uc_prev and isinstance(uc_prev.get("pre"), dict):
                if all(e.get(k) == v for k, v in (uc_prev.get("set") or {}).items()):
                    for k, v in uc_prev["pre"].items():
                        if v is None:
                            e.pop(k, None)
                        else:
                            e[k] = v
                if a.cap_usd <= 0:
                    n_ucap_lift += 1
            if a.room > 0 and "widened" not in e:
                b0, a0 = int(e["bid_max"]), int(e["ask_min"])
                r = max(0, min(a.room, (a0 - b0 - 1) // 2))     # never let the bid limit reach the ask limit
                e["bid_max"], e["ask_min"] = b0 + r, a0 - r
                e["widened"] = f"{stamp}: limits {b0}/{a0} -> {b0 + r}/{a0 - r} ({a.room}c room each way) {a.note}".strip()
                n_room += 1
            if a.price_min is not None and a.price_max is not None and not (
                    isinstance(e.get("tpause"), dict) and e["tpause"].get("mode") == "off") and (
                    e.get("price_min") != a.price_min or e.get("price_max") != a.price_max):
                e["price_min"], e["price_max"] = a.price_min, a.price_max
                e["band"] = f"{stamp}: {a.price_min}-{a.price_max}c {a.note}".strip()
                n_band += 1
            if a.flip_through and not e.get("flip_through"):
                e["flip_through"] = True
                n_flip += 1
            if a.no_halts and not e.get("no_halts"):
                e["no_halts"] = True
                n_nohalt += 1
            elif a.halts_on and not a.no_halts and e.get("no_halts"):
                e.pop("no_halts", None)
                n_nohalt += 1
            if a.wave_added and e.get("wave_added") != a.wave_added:
                e["wave_added"] = a.wave_added
                n_wadd += 1
            if a.cushion is not None and e.get("cushion") != a.cushion:
                e["cushion_set"] = f"{stamp}: cushion {e.get('cushion')} -> {a.cushion} {a.note}".strip()
                e["cushion"] = a.cushion
                n_cush += 1
            if a.follow_book and not e.get("follow_book"):
                e["follow_book"] = True
                n_follow += 1
            if a.reanchor is not None and t in touch:
                yb, ya, lp = touch[t]
                if lp > 0 and not e.get("follow_book"):
                    n_traded += 1           # the guard follows the last trade; bid_max / ask_min unused
                else:
                    b0, a0 = int(e["bid_max"]), int(e["ask_min"])
                    b1 = min(99, int(math.floor(yb)) + a.reanchor) if yb > 0 else b0
                    a1 = max(1, int(math.ceil(ya)) - a.reanchor) if 0 < ya < 100 else a0
                    # CAPPED RE-ANCHOR (Jack 2026-11-08: "Cap the reanchor"). 23:19Z 11/07 -
                    # 02:08Z 11/08, 8 thin KXHOUSERACE books jumped far off fair for 5-15 min
                    # (IN04-D, a 3c long shot, to 40x80; IL06-D, a ~95c favorite, to 23x66);
                    # the next run put the limits on the jumped touch, the bot rested full
                    # size there and was hit (~$2k), then the books snapped back. Now a limit
                    # moves toward the taker's side (bid_max up, ask_min down) at most
                    # --reanchor-step c a run, and not at all in a run where that side's touch
                    # jumped --reanchor-jump c+ that way since the last run (it has to stand a
                    # run first). Moves away from the taker (bid_max down, ask_min up) apply at
                    # once. 0 turns either off.
                    prev = e.get("anchor_touch")
                    pb, pa = (prev[0], prev[1]) if isinstance(prev, list) and len(prev) >= 2 else (None, None)
                    why = []
                    # ...and a side that was EMPTY last run (no bid / no ask) holds a run too:
                    # a bait order into an empty side is a jump from nothing (11/08 audit)
                    if b1 > b0:
                        if a.reanchor_jump > 0 and pb is not None and yb > 0 and (
                                pb <= 0 or yb - pb >= a.reanchor_jump):
                            b1 = b0
                            why.append(f"bid touch jumped {pb:g}->{yb:g}, held")
                        elif a.reanchor_step > 0 and b1 - b0 > a.reanchor_step:
                            b1 = b0 + a.reanchor_step
                            why.append(f"bid up {a.reanchor_step}c")
                    if a1 < a0:
                        if a.reanchor_jump > 0 and pa is not None and 0 < ya < 100 and (
                                not 0 < pa < 100 or pa - ya >= a.reanchor_jump):
                            a1 = a0
                            why.append(f"ask touch jumped {pa:g}->{ya:g}, held")
                        elif a.reanchor_step > 0 and a0 - a1 > a.reanchor_step:
                            a1 = a0 - a.reanchor_step
                            why.append(f"ask down {a.reanchor_step}c")
                    if why:
                        n_capped += 1
                        e["anchor_capped"] = f"{stamp}: touch {yb:g}x{ya:g}: {'; '.join(why)}"
                    now_touch = [round(yb, 2), round(ya, 2)]
                    if prev != now_touch:
                        e["anchor_touch"] = now_touch
                        n_touch += 1
                    if (b1, a1) != (b0, a0):
                        e["bid_max"], e["ask_min"] = b1, a1
                        e["anchored"] = f"{stamp}: touch {yb:g}x{ya:g} -> limits {b1}/{a1} (were {b0}/{a0})"
                        n_anch += 1
            # FAIR LIMITS (--fair-file, Jack 2026-11-13: see the docstring): after the
            # re-anchor, so a limit it walks toward the touch comes back to the fair each run
            if fair_map is not None:
                b0, a0 = int(e["bid_max"]), int(e["ask_min"])
                f_ = fair_map.get(t)
                if f_ is None:
                    fb, fa = fair_floor, 100 - fair_floor
                    why_f = (f"no fair ({fair_why or 'not in the file'}): "
                             + ("floors only" if fair_floor else "nothing rests"))
                    n_fair_none += 1
                else:
                    m_ = fair_margin(fair_base.get(t.split("-")[0], a.fair_margin), f_, a.fair_vol_err)                         + fair_extra.get(t, 0.0)
                    fb = max(fair_floor, int(math.floor(f_ - m_)))
                    fa = min(100 - fair_floor, int(math.ceil(f_ + m_)))
                    why_f = f"fair {f_:g} +-{m_:.1f}c"
                b1, a1 = min(b0, fb), max(a0, fa)
                if (b1, a1) != (b0, a0):
                    e["bid_max"], e["ask_min"] = b1, a1
                    e["fair_clamp"] = f"{stamp}: {why_f} -> limits {b1}/{a1} (were {b0}/{a0})"
                    n_fair += 1
            # PINNED (--pin TICKER:N, Jack 2026-11-07 on KXJEFFRIESFIRST-27FEB01: "too active,
            # scale it down to base contract sizes"): N a side, no --size-mult, bank step or
            # cheap tier. Band, limits, flip-through etc. above still apply. In the task's
            # args, so a relit entry (rebuilt by the scanner) is pinned again.
            # ...or every market of a series (--pin-series SERIES:N[:flat], Jack 2026-11-07 on
            # the 14 markets settling before July 2028: "all 14 to 300, keep position unwinds")
            s_t = t.split("-")[0]
            pin = pins.get(t) if t in pins else pin_series.get(s_t)
            # OFF BY THE MULTIPLES FILE (a 0 there): the sizes are kept in "pre_off" so lifting
            # the 0 brings them back (a pin at 0 alone would leave the market at size 0)
            if t in off_by_file and pin == 0 and "pre_off" not in e and int(e.get("size") or 0) > 0:
                e["pre_off"] = {k: e[k] for k in ("size", "bid_size", "ask_size", "size_mult") if k in e}
            elif pin is None and isinstance(e.get("pre_off"), dict):
                for k in ("bid_size", "ask_size", "cheap_sides", "pre_bank", "pinned", "size_mult"):
                    e.pop(k, None)
                e.update(e.pop("pre_off"))
                e["unpinned"] = f"{stamp}: back on from the multiples file's 0 {a.note}".strip()
                n_pin += 1
            if pin is not None:
                is_flat = t in pin_flat or (t not in pins and s_t in pin_series_flat)
                # the --side-cap still holds on a pinned market ("turn off quoting 90c+")
                want_sides = caps_for(t, e)
                # ...and a pin at 0 is OFF on both sides: the bot reads "size": 0 as its default
                # size (PVD_SIZE, 40 a side), so only "bid_size"/"ask_size" 0 rest nothing but a
                # closing order (PVD_ZERO_OFF). 11/14: 335 of the 341 markets the w1113 multiples
                # file turned off still rested 40-80 a side
                if pin == 0:
                    want_sides = {"bid_size": 0, "ask_size": 0}
                have_sides = {k: int(e[k]) for k in ("bid_size", "ask_size") if k in e}
                if int(e.get("size") or 0) != pin or have_sides != want_sides \
                        or set(e.get("cheap_sides") or []) != set(want_sides):
                    for k in ("bid_size", "ask_size", "cheap_sides", "pre_bank"):
                        e.pop(k, None)
                    e["size"] = pin
                    e.update(want_sides)
                    if want_sides:
                        e["cheap_sides"] = sorted(want_sides)
                    e["pinned"] = (f"{stamp}: {pin} a side (no size mult, bank step or cheap tiers"
                                   + (f"; capped {', '.join(f'{k.split(chr(95))[0]} {v}' for k, v in sorted(want_sides.items()))}"
                                      if want_sides else "") + f") {a.note}").strip()
                    n_pin += 1
                # ...":flat" (Jack 2026-11-07 on Jeffries long 450: "try to fully offset the
                # exposure, so quote 450"): the reducing side rests max(N, position), not
                # N + position -- one fill flattens it and none goes past flat (the bot's
                # "flip_to_flat")
                if is_flat != bool(e.get("flip_to_flat")):
                    if is_flat:
                        e["flip_to_flat"] = True
                    else:
                        e.pop("flip_to_flat", None)
                    n_pin += 1
                continue
            # SIZE MULTIPLIER (--size-mult, Jack 2026-11-07: "increase everything by 1.5x"):
            # an entry's sizes are scaled once to the new multiple (its size_mult key says
            # which it carries); the scanner writes a relit entry unscaled, so it is scaled
            # again here. The bank step below works in the scaled sizes.
            m_cur = float(e.get("size_mult") or 1.0)
            sm_t = a.size_mult * tmult.get(t, 1.0)      # the wave's multiple x this market's own
            if abs(m_cur - sm_t) > 1e-9:
                f = sm_t / m_cur
                for k in ("size", "bid_size", "ask_size"):
                    if e.get(k):
                        e[k] = max(1, int(round(int(e[k]) * f)))
                if isinstance(e.get("pre_bank"), dict):
                    for k in ("size", "bid_size", "ask_size"):
                        if e["pre_bank"].get(k):
                            e["pre_bank"][k] = max(1, int(round(int(e["pre_bank"][k]) * f)))
                if abs(sm_t - 1.0) > 1e-9:
                    e["size_mult"] = sm_t
                else:
                    e.pop("size_mult", None)
                e["scaled"] = f"{stamp}: sizes x{f:g} (now x{sm_t:g}) -> {e.get('size')} a side {a.note}".strip()
                e["scaled_at"] = stamp
                n_scaled += 1
            sm = sm_t
            B = int(round(a.bank_size * sm)) if a.bank_size else 0
            M = int(round(a.bank_max * sm)) if a.bank_max else 0
            BASE = int(round(a.base_size * sm)) if a.base_size else 0
            for _once in (0,):         # the bank step; break (not continue) keeps the tier step below
                if bank is not None:
                    try:
                        sa_age = (now - ts(e["scaled_at"])).total_seconds() if e.get("scaled_at") else 1e9
                    except (TypeError, ValueError):
                        sa_age = 1e9
                    if sa_age < 1500:
                        # re-scaled < 25 min ago: the dashboard's rate is still the bot's share at
                        # the OLD size over the NEW listed size, so it reads every market short
                        # (12:31:57Z 11/07: 153 markets 300 -> 450 two minutes after the x1.5)
                        break
                    pk, pv = bank.get(t) or [None, 0.0]
                    banked = float(pv) if pk == (e.get("period_start") or "wave-1104") else 0.0   # the dashboard's key
                    done = banked >= a.bank_usd
                    n_banked += done
                    old = int(e.get("size") or 0)
                    pre = e.get("pre_bank") if isinstance(e.get("pre_bank"), dict) else None
                    if done and a.no_drop:
                        break               # banked: keep the size it has (Jack 2026-11-07: "dont drop any size after banking 1.3")
                    if done and not a.base_size:
                        # no --base-size: back to the entry's OWN size from before the raise
                        if pre is not None:
                            e.pop("pre_bank", None)
                            for k in ("bid_size", "ask_size"):
                                e.pop(k, None)
                            e.update({k: v for k, v in pre.items() if v is not None})
                            e["bank"] = (f"{stamp}: banked ${banked:.2f} this period -> back to its own "
                                         f"{pre.get('size')} a side {a.note}").strip()
                            n_down += 1
                        break
                    want = BASE if done else B
                    if not done and old < B and pre is None and not a.base_size:
                        e["pre_bank"] = {"size": old, "bid_size": e.get("bid_size"), "ask_size": e.get("ask_size")}
                    why = ""
                    if not done and a.hold_max and M and old >= M:
                        # --hold-max: a market at the bank max stays there for its period (Jack
                        # 2026-11-07, "increase by 1.5x again everything 1c - 70c": the bigger
                        # cheap sides earn more, and the 25%-spare step down to the bank size
                        # would cut every side of the market by a third, undoing the raise)
                        want, why = old, "at the bank max: held (--hold-max)"
                    elif not done and a.bank_max and rows:
                        x = rows.get(t)
                        rate = float((x or {}).get("rate") or 0)
                        if x and float(x.get("rest_ct") or 0) > 0 and rate > 0:
                            sz = float(x.get("size") or old or B)
                            r_bank = rate * a.bank_size / max(sz, 1.0)
                            hrs = max(0.0, float(x.get("hrs_left") or 0) - a.bank_by_hrs)
                            p_by = banked + r_bank * hrs / 24.0
                            # up when the bank size misses; back down only with 25% to spare
                            # (so a market doesn't flap between the two sizes poll to poll)
                            if p_by < a.bank_usd or (old >= M and p_by < 1.25 * a.bank_usd):
                                want = M
                                why = (f"${p_by:.2f} by {a.bank_by_hrs:g}h before the stop at {a.bank_size} "
                                       f"(${r_bank:.2f}/day)")
                        elif old > B:
                            # nothing resting, or earning $0 (outside the scoring window: size
                            # won't help) -- an already-raised market keeps its size
                            want, why = old, "nothing earning now: kept"
                    n_max += (want == M and not done and bool(a.bank_max))
                    # a side the scanner sized above the bank size (a decided side at 300) keeps its own
                    # size, as does a cheap side (--cheap-mult re-sizes it below)
                    cs = set(e.get("cheap_sides") or [])
                    sides = {k: e[k] for k in ("bid_size", "ask_size")
                             if k in e and (int(e[k]) > B or k in cs)}
                    if old != want or any(k in e and k not in sides for k in ("bid_size", "ask_size")):
                        for k in ("bid_size", "ask_size"):
                            e.pop(k, None)
                        e.update(sides)
                        e["size"] = want
                        e["bank"] = (f"{stamp}: banked ${banked:.2f} this period -> {want} a side "
                                     f"({'past' if done else 'under'} ${a.bank_usd:.2f}"
                                     f"{'; ' + why if why else ''}) {a.note}").strip()
                        if want > old:
                            n_up += 1
                        else:
                            n_down += 1
            tcap_ = tcap_sides(t, e)
            if tcap_ and t not in touch:
                # (A MARKET'S OWN SIDE CAP) no touch read for it this run: the scale and the bank step
                # above may have raised the side, and nothing below would cap it
                for k, n_ in tcap_.items():
                    if side_n(e, k) > n_:
                        e[k] = n_
                        e["cheap_sides"] = sorted(set(e.get("cheap_sides") or []) | {k})
            if (tiers or stiers or side_caps or tcaps or scaps or a.twin_block or cmults or smults) and t in touch:
                # CHEAP SIDES by tier (--cheap-tiers C:X,...): a side whose fill ties up c
                # a contract -- a bid at its touch, an ask at 100 - its touch -- rests X x
                # the market's size for the first tier with c <= C (Jack 2026-11-07:
                # "double cheap sides" <= 5c, then "1.5x on size 5 to 15"); back to the
                # size once the touch leaves every tier
                yb, ya, _lp = touch[t]
                sz = int(e.get("size") or 0)
                cost = {"bid_size": yb if yb > 0 else None, "ask_size": 100 - ya if 0 < ya < 100 else None}
                mult, reach = {}, set()
                for k, c in cost.items():
                    if c is not None:
                        # a series' own tier first (--series-tier), then the general ones
                        for cpx, cm in stiers.get((t.split("-")[0], k), []) + tiers:
                            if c <= cpx:
                                mult[k] = cm
                                break
                        else:
                            # ...then this market's own reach (--tier-file): the last general
                            # tier's multiple out to its C (Jack 2026-11-19: "Up to 25c on
                            # cheap tier multiplier if needed")
                            if tiers and c <= tier_ext.get(t, 0.0):
                                mult[k] = tiers[-1][1]
                                reach.add(k)
                if reach:
                    reach_mk.add(t)
                    n_reach_sides += len(reach)
                # ...then the cost multiple (--cost-mult): as if this market's own multiple were M
                cm_by = {}
                for k, c in cost.items():
                    cm = cmults.get((t.split("-")[0], k))
                    if c is not None and cm and c <= cm[0] and sm > 0 and cm[1] > sm:
                        mult[k] = mult.get(k, 1.0) * cm[1] / sm
                        cm_by[k] = cm
                if cm_by:
                    cmult_mk.add(t)
                    n_cmult_sides += len(cm_by)
                # ...then this market's own side multiple (--side-mult-file, Jack 2026-11-27:
                # "raise bids 2x, asks by 1.25"), last: x X on what the side rests now
                sx_ = {k: x_ for k, x_ in (smults.get(t) or {}).items() if cost.get(k) is not None}
                # SIDE CAP (--side-cap SERIES:C:N, Jack 2026-11-07 on the House sweep: "its ok to
                # quote if it's 5c of cash held but not if its 95c of cash held"): a side of SERIES
                # whose fill ties up >= C c a contract rests N (0 = off since 1b58188). With
                # flip-through, the side that reduces a position still rests N + the position.
                capk = caps_for(t, e, sx_)
                for k, x_ in sx_.items():
                    if k not in capk:
                        mult[k] = mult.get(k, 1.0) * x_
                if sx_:
                    smult_mk.add(t)
                    n_smult_sides += len(sx_)
                now_c = set(mult) | set(capk)
                prev_c = set(e.get("cheap_sides") or [])
                ch = now_c != prev_c
                for k in ("bid_size", "ask_size"):
                    if k in capk:
                        want_k = int(capk[k])
                        if k not in e or int(e.get(k) or 0) != want_k:      # (a 0 is written too)
                            e[k] = want_k
                            ch = True
                    elif k in now_c:
                        want_k = int(round(sz * mult[k]))
                        if int(e.get(k) or 0) != want_k:
                            e[k] = want_k
                            ch = True
                    elif k in prev_c:
                        e.pop(k, None)          # no longer cheap: the side rests the size again
                if now_c:
                    e["cheap_sides"] = sorted(now_c)
                else:
                    e.pop("cheap_sides", None)
                # STALE NOTE (Jack 2026-12-06: "fix the stale twin note too"): a side held at the same size for a
                # NEW reason changes no size, so the note kept the old one -- at the 500 twin block AL-D's ask stayed
                # 0 under the 90c+ side cap while its note still said "cap: twin R long 200". Re-state the note when
                # a held side's reason differs from the note's: the twin text, or a side cap (its c a contract
                # moves with the touch every run, so only that it is one counts).
                restate = False
                if not ch and (capk or "(cap: " in str(e.get("cheap") or "")):
                    want_ = {k: (capwhy[k] if k in capwhy else "side cap") for k in capk}
                    have_ = {f"{m_.group(1)}_size": (m_.group(2) or "side cap") for m_ in
                             re.finditer(r"\b(bid|ask) \S+ \(cap: (twin [^)]*)?", str(e.get("cheap") or ""))}
                    restate = want_ != have_
                if ch or restate:
                    if ch:
                        n_cheap += 1
                    else:
                        n_cheap_note += 1
                    e["cheap"] = (f"{stamp}: touch {yb:g}x{ya:g} -> "
                                  + (", ".join(f"{k.split('_')[0]} {e.get(k, e.get('size'))} "
                                               + ((f"(cap: {capwhy[k]})" if k in capwhy else
                                                   "(cap: " + (f"{cost[k]:g}c a contract" if cost[k] is not None
                                                               else "no touch on that side")
                                                   + ((", this market's own" if t in tcaps else
                                                       f", every such {k.split('_')[0]}'s own") if k in tcap_ else
                                                      f", side x{sx_[k]:g}" if k in sx_ and int(capk[k]) >= 1 else "") + ")")
                                                  if k in capk else
                                                  f"(x{mult[k]:g}" + (f", tier to {tier_ext[t]:g}c" if k in reach else "")
                                                  + (f", <= {cm_by[k][0]:g}c as x{cm_by[k][1]:g}" if k in cm_by else "")
                                                  + (f", side x{sx_[k]:g}" if k in sx_ else "")
                                                  + ")")
                                               for k in sorted(now_c)) or "none cheap")
                                  + f" {a.note}").strip()
            # PAUSE AT (--pause-at SERIES:C, Jack 2026-11-07 on the House sweep: "fine to quote
            # everything besides the 90c+ markets", "dont pause the legs that would unwind the
            # positions"): a market of SERIES whose bid or last trade is >= C (back under C - 2
            # to resume) quotes nothing -- price band 99..1 -- or, holding a position (the wave
            # dashboard's "pos"), only the side that unwinds it: "max_position" 1 +
            # "flip_to_flat", so the bot rests max(size, position) there and has no room on the
            # other side. Its own fields come back when it resumes.
            pc = pause_at.get(t.split("-")[0])
            if pc is None and isinstance(e.get("tpause"), dict):
                # its series left --pause-at: its own fields come back
                for k, v in e["tpause"]["orig"].items():
                    if v is None:
                        e.pop(k, None)
                    else:
                        e[k] = v
                e.pop("tpause", None)
                n_pause += 1
            if pc is not None:
                tp = e.get("tpause") if isinstance(e.get("tpause"), dict) else None
                mode = tp.get("mode") if tp else None
                if t in touch:
                    yb, ya, lp = touch[t]
                    # the 2c hysteresis holds only under the threshold it was paused at (Jack
                    # 2026-11-07 raised 90 -> 93: "reopen 90-92" -- a 91c market resumes at once)
                    same = bool(mode) and tp.get("pc") is not None and float(tp["pc"]) == pc
                    hot = max(yb, lp) >= (pc - 2 if same else pc)
                else:
                    yb = ya = lp = 0.0
                    hot = mode is not None          # no read: leave it as it is
                if rows:
                    pos = float((rows.get(t) or {}).get("pos") or 0)
                else:
                    pos = float((tp or {}).get("pos") or 0)
                want = None if not hot else ("unwind" if abs(pos) >= 1 else "off")
                if want and want == mode and tp.get("pc") != pc:
                    tp["pc"] = pc
                    n_pause += 1
                if want != mode:
                    if tp:
                        for k, v in tp["orig"].items():
                            if v is None:
                                e.pop(k, None)
                            else:
                                e[k] = v
                        e.pop("tpause", None)
                    if want:
                        orig = {k: e.get(k) for k in ("price_min", "price_max", "max_position", "flip_to_flat")}
                        if want == "off":
                            e["price_min"], e["price_max"] = 99, 1
                        else:
                            e["max_position"], e["flip_to_flat"] = 1, True
                        e["tpause"] = {"mode": want, "since": stamp, "pos": pos, "orig": orig, "pc": pc,
                                       "touch": f"{yb:g}x{ya:g} last {lp:g}"}
                    n_pause += 1
                    if want == "off":
                        n_pause_off += 1
                    elif want == "unwind":
                        n_pause_unw += 1
            # $ CAP (--cap-usd, Jack 2026-12-02: "If any market quoting more than $500 worth of
            # contracts and pacing above early bank payout threshold, move it down to $500"): last.
            def sn(k):
                """side_n, a side its market's own side cap holds counted as off (the $ steps' view)."""
                return 0 if k in tcap_ else side_n(e, k)
            if tcap_ and rest_usd and t in rest_usd:
                rest_usd[t] = dict(rest_usd[t], **{k.split("_")[0]: [0.0, 0.0] for k in tcap_})
            if a.cap_usd > 0:
                cap_t = ucap_at.get(t, ucap_at.get(t.split("-")[0], a.cap_usd))   # (PER-MARKET $ CAP)
                # (HARD LISTING CAP, --cap-usd-file-hard: a market in the file is cut by its listing
                # every run -- no pace or resting test, never released)
                hard_t = bool(a.cap_usd_file_hard) and (t in ucap_at or t.split("-")[0] in ucap_at)
                pk_ = e.get("period_start") or "wave-1104"
                x_ = rows.get(t) if rows else None
                if x_ is not None and x_.get("period") != pk_:
                    x_ = None                       # the dashboard's row is another period's
                try:
                    proj_ = float(x_["proj_period"]) if x_ is not None and x_.get("proj_period") is not None else None
                except (TypeError, ValueError):
                    proj_ = None
                # CLOSE TO $1 (--cap-usd-near-max-series, Jack 2026-12-19: "close (.8 pacing or more) can go
                # higher up to 8k"): in the band it may step to that $; a market already past its series' own
                # ceiling keeps the limit it has for the period, and steps on only in the band
                nt_, t_ser_ = near_by.get(t.split("-")[0], 0.0), t.split("-")[0]
                if t_ser_ in smax_by and nt_ > ltop(t):
                    try:
                        was_ = min(nt_, float((um_prev or {}).get("usd") or 0))
                    except (TypeError, ValueError):
                        was_ = 0.0
                    if proj_ is not None and a.cap_usd_near <= proj_ < step_under_:
                        near_top[t] = nt_
                    elif was_ > ltop(t) + 0.5:
                        near_top[t] = was_
                    n_near += was_ > smax_by[t_ser_] + 0.5
                held_ = bool(uc_prev) and uc_prev.get("period") == pk_
                rel_ = held_ and bool(uc_prev.get("released"))
                # OWN-SIZE STEP (--cap-usd-step-own, Jack 2026-12-04 "Yes, extend it"): a market no cap
                # holds that paces under $1 at its own size; quoting to earn as the pace-off reads it
                own_on_ = (a.cap_usd_step_own > 0 and a.cap_usd_step > 0 and not hard_t
                           and t.split("-")[0] not in own_skip
                           and (not own_only or t.split("-")[0] in own_only))
                own_prev_ = held_ and not rel_ and bool(uc_prev.get("own"))
                # (ONE SIDE) the side that rests alone, held 10+ min: the level is counted on it
                one_on_ = own_on_ and a.cap_usd_step_own_one_side
                one_ = seen_ = None
                if one_on_:
                    if rest_usd is not None and x_ is not None:
                        r_ = rest_usd.get(t) or {"bid": [0.0, 0.0], "ask": [0.0, 0.0]}
                        rb_, ra_ = float(r_["bid"][1]) > 0, float(r_["ask"][1]) > 0
                        if rb_ or ra_:
                            seen_ = ("two" if rb_ == ra_ or not (sn("bid_size") and sn("ask_size"))
                                     else "bid" if rb_ else "ask")
                    one_ = one_side(uc_prev.get("one") if held_ else None, seen_, now, stamp)
                    if x_ is not None and abs(float(x_.get("pos") or 0)) >= 1:
                        one_ = seen_ = None         # it holds a position: its other side is its close
                alone_ = one_.get("side") if one_ else None
                po_off_ = bool(po_prev) and po_prev.get("period") == pk_ and isinstance(po_prev.get("pre"), dict)
                earn_ = (x_ is not None and x_.get("est_src") == "bot" and bool(x_.get("active"))
                         and float(x_.get("rest_ct") or 0) > 0
                         and (x_.get("ustate") not in ("unwinding", "unwinding, nothing resting")
                              or (person_unwound(t, p_unw) and x_.get("ustate") == "unwinding")))
                if own_prev_ and (not own_on_ or (uc_prev.get("lvl") is None and proj_ is not None
                                                  and proj_ >= step_under_)):
                    # the step off (or the series skipped), or paced to $1 before a first step: the clock
                    # is dropped and the market judged as any other (its sizes came back first); a clock
                    # that took over a paced cut (TAKEOVER) gives that cut's record back, level and all
                    pr_ = uc_prev.get("paced") if isinstance(uc_prev.get("paced"), dict) else None
                    if pr_ is not None:
                        uc_prev = dict(pr_, period=pk_)
                        own_prev_ = False
                        rel_ = bool(uc_prev.get("released"))    # a released strike's record: released again
                    else:
                        held_ = own_prev_ = False
                        uc_prev = None
                rel_rec_ = ({k: uc_prev[k] for k in ("period", "since", "released", "why", "flips", "lvl", "steps",
                                                     "lvl_why") if k in uc_prev}
                            if rel_ else None)
                recut_ok_ = False
                if rel_ and a.cap_usd_recut_min >= 0:
                    try:
                        recut_ok_ = (now - ts(uc_prev["released"])).total_seconds() >= 60.0 * a.cap_usd_recut_min
                    except (TypeError, ValueError, KeyError):
                        recut_ok_ = False
                if rel_ and not recut_ok_ and not hard_t:
                    e["usd_cap"] = rel_rec_
                elif held_ and not rel_ and t not in touch:
                    # no touch read for it this run: the cut stands as it was
                    if isinstance(uc_prev.get("set"), dict):
                        e.update(uc_prev["set"])
                    e["usd_cap"] = uc_prev
                    if own_prev_:
                        n_own += 1
                    else:
                        n_ucap += 1
                else:
                    if rel_:
                        # released 1 h+ ago: judged afresh, as a new cut (Jack 12/02: "allow it to flip back and forth")
                        held_ = False
                    since_ = uc_prev.get("since") if held_ else stamp
                    try:
                        age_ = (now - ts(since_)).total_seconds() if held_ else 0.0
                    except (TypeError, ValueError):
                        age_ = 1e9
                    # a NEW cut: paced by the bot's own estimate at the bank line or more, and RESTING more
                    # than $X on Kalshi now (the listing alone is not the test: the bot often rests far
                    # less than it lists); the contracts that close a held position left out
                    act_ = None
                    if rest_usd is not None and not held_:
                        sd_ = rest_usd.get(t) or {"bid": [0.0, 0.0], "ask": [0.0, 0.0]}
                        pos_ = float((x_ or {}).get("pos") or 0)
                        k_ = "ask" if pos_ > 0 else "bid" if pos_ < 0 else None
                        cl_ = sd_[k_][1] * min(1.0, abs(pos_) / sd_[k_][0]) if k_ and sd_[k_][0] > 0 else 0.0
                        act_ = sd_["bid"][1] + sd_["ask"][1] - cl_
                    new_ok = hard_t or (not held_ and proj_ is not None and proj_ >= a.bank_usd
                                        and (x_ or {}).get("est_src") == "bot" and act_ is not None and act_ > cap_t)
                    n_ucap_hard += hard_t
                    # (OWN-SIZE STEP) a new clock: no record this period, not a new cut, pacing in the band
                    own_new_ = (own_on_ and not held_ and not rel_ and not new_ok and not po_off_ and earn_
                                and proj_ is not None and a.cap_usd_step_own <= proj_ < step_under_)
                    # (FLIP -> STEP, Jack 2026-12-04 "Yes, all three") a paced cut's level: its own, held
                    # for the period and through a release (a re-cut starts at it); under the max a cut
                    # pacing under --cap-usd-release steps up (below) instead of being released
                    pstep_on_ = (not hard_t) and a.cap_usd_step > 0 and (held_ or rel_) and not own_prev_
                    plv_ = cap_t
                    if pstep_on_ and uc_prev.get("lvl") is not None:
                        try:
                            plv_ = max(cap_t, float(uc_prev["lvl"]))
                        except (TypeError, ValueError):
                            plv_ = cap_t
                    try:
                        plage_ = (now - ts(uc_prev.get("lvl_at") or since_)).total_seconds() if held_ else 0.0
                    except (TypeError, ValueError):
                        plage_ = 0.0
                    p_hold_ = pstep_on_ and held_ and (plv_ < smax(t) - 0.5
                                                       or plage_ < 60.0 * a.cap_usd_step_min)
                    # (OWN-SIZE STEP TAKEOVER, Jack 2026-12-05: "Yes but also for republican primaries and
                    # any presidential election waves too") a paced cut whose level no longer binds -- its
                    # own listing by the touch at or under its level, so it sits at its own size -- pacing
                    # in the own-size band is the own-size step's, on a fresh clock; its cut record rides
                    # along ("paced") and comes back if that clock is dropped
                    # (RELEASED TOO, Jack 2026-12-19: "fix the 7 stuck") a strike released at the most its
                    # level could reach kept that release for the period and no step ever looked at it again:
                    # 7 FX strikes released at $2,500 sat at $0.54-0.98 after the most became $5,000. Judged
                    # afresh, under $1 with what it rests listed under the most: the own-size step's too
                    take_ = False
                    if (own_on_ and pstep_on_ and (held_ or rel_) and t in touch and earn_ and not po_off_
                            and proj_ is not None and a.cap_usd_step_own <= proj_ < step_under_):
                        yb0_, ya0_ = touch[t][0], touch[t][1]
                        try:
                            cb0_ = float(yb0_) if yb0_ > 0 else float(e.get("bid_max") or 0)
                            ca0_ = (100.0 - ya0_) if 0 < ya0_ < 100 else 100.0 - float(e.get("ask_min") or 100)
                        except (TypeError, ValueError):
                            cb0_ = ca0_ = 0.0
                        # (ONE SIDE) its listing is the side that rests (a released record keeps no "one":
                        # what rests now)
                        side0_ = alone_ or (seen_ if rel_ and seen_ in ("bid", "ask") else None)
                        if side0_:
                            cb0_, ca0_ = (cb0_, 0.0) if side0_ == "bid" else (0.0, ca0_)
                        usd0_ = (sn("bid_size") * max(cb0_, 0.0) + sn("ask_size") * max(ca0_, 0.0)) / 100.0
                        if (0 < usd0_ < smax(t) - 0.5) if rel_ else (0 < usd0_ <= plv_ + 0.5):
                            take_ = True
                            paced_ = dict(rel_rec_) if rel_ else {
                                k_: uc_prev[k_] for k_ in ("since", "lvl", "lvl_at", "steps", "lvl_why", "flips",
                                                           "rest_usd") if k_ in uc_prev}
                            take_from_ = (f"the ${smax(t):,.0f} it can step to (taken from its release)" if rel_
                                          else f"its ${plv_:,.0f} cut level (taken from the cut)")
                            n_rtake += rel_
                            held_ = rel_ = pstep_on_ = p_hold_ = False
                            own_new_ = True
                            since_ = stamp
                            n_otake += 1
                    if (held_ and not hard_t and not own_prev_ and proj_ is not None and age_ >= 1800
                            and proj_ < a.cap_usd_release and not p_hold_):
                        e["usd_cap"] = {"period": pk_, "since": since_, "released": stamp,
                                        "why": (f"{stamp}: pacing ${proj_:.2f} at the cut, under "
                                                f"${a.cap_usd_release:.2f}"
                                                + (f" at its ${plv_:,.0f} level, the most" if pstep_on_ else "")
                                                + ": its sizes back"
                                                + (f", judged afresh after {a.cap_usd_recut_min:g} min"
                                                   if a.cap_usd_recut_min >= 0 else " for the period")
                                                + f" {a.note}").strip()}
                        if uc_prev.get("flips"):
                            e["usd_cap"]["flips"] = uc_prev["flips"]
                        if pstep_on_:
                            for k_ in ("lvl", "steps", "lvl_why"):
                                if k_ in uc_prev:
                                    e["usd_cap"][k_] = uc_prev[k_]
                        n_ucap_rel += 1
                    elif t in touch and (held_ or new_ok or own_new_):
                        yb_, ya_ = touch[t][0], touch[t][1]
                        try:
                            c_b = float(yb_) if yb_ > 0 else float(e.get("bid_max") or 0)
                            c_a = (100.0 - ya_) if 0 < ya_ < 100 else 100.0 - float(e.get("ask_min") or 100)
                        except (TypeError, ValueError):
                            c_b = c_a = 0.0
                        n_b, n_a = sn("bid_size"), sn("ask_size")
                        if alone_ and (own_prev_ or own_new_):
                            # (ONE SIDE) the other side rests nothing: no $ of the level is its, its size stays
                            c_b, c_a = (c_b, 0.0) if alone_ == "bid" else (0.0, c_a)
                            n_alone += 1
                        usd_ = (n_b * max(c_b, 0.0) + n_a * max(c_a, 0.0)) / 100.0
                        rec_ = {"period": pk_, "since": since_}
                        if rel_:
                            rec_["flips"] = int(uc_prev.get("flips") or 0) + 1
                        elif held_ and uc_prev.get("flips"):
                            rec_["flips"] = uc_prev["flips"]
                        if held_ and uc_prev.get("rest_usd") is not None:
                            rec_["rest_usd"] = uc_prev["rest_usd"]
                        elif not held_ and act_ is not None:
                            rec_["rest_usd"] = round(act_, 2)
                        # STEP UP (--cap-usd-step, Jack 2026-12-04: "can go up to $2.5k if needed"): the
                        # hard market's level; a stepped one lists AT it (cut down or sized up)
                        step_on_ = hard_t and a.cap_usd_step > 0
                        up_, lvl_ = False, cap_t
                        if step_on_ and uc_prev and uc_prev.get("lvl") is not None:
                            try:
                                lvl_, up_ = max(cap_t, float(uc_prev["lvl"])), True
                            except (TypeError, ValueError):
                                pass
                        tgt_ = max(lvl_, min(usd_, cap_t)) if up_ else min(usd_, cap_t)
                        if up_:
                            for k_ in ("lvl_why", "steps"):
                                if k_ in uc_prev:
                                    rec_[k_] = uc_prev[k_]
                            rec_["lvl"] = lvl_
                        if step_on_:
                            # the clock restarts when the market's file $ changes -- going on the file
                            # included (12/04 sandbox: the 42 flippers held since their $1k cut stepped
                            # $1.5k -> $2k on their first hard run, on a pace measured at $1k)
                            rec_["cap"] = cap_t
                            if uc_prev and uc_prev.get("cap") == cap_t and uc_prev.get("lvl_at"):
                                rec_["lvl_at"] = uc_prev["lvl_at"]
                            else:
                                rec_["lvl_at"] = stamp
                        if step_on_ and held_:
                            # the clock: since its level (or file $) was set, and never before this
                            # period's record began
                            try:
                                lage_ = min((now - ts(since_)).total_seconds(),
                                            (now - ts(rec_["lvl_at"])).total_seconds())
                            except (TypeError, ValueError, KeyError):
                                lage_ = 0.0
                            sd_ = (rest_usd or {}).get(t) or {"bid": [0.0, 0.0], "ask": [0.0, 0.0]}
                            rnow_ = float(sd_["bid"][1]) + float(sd_["ask"][1])
                            new_lvl_ = step_to(t, tgt_, proj_, x_)
                            if (lage_ >= 60.0 * a.cap_usd_step_min and proj_ is not None and proj_ < step_under_
                                    and (x_ or {}).get("est_src") == "bot" and rest_usd is not None
                                    and rnow_ >= 0.5 * tgt_ and new_lvl_ > tgt_ + 0.5):
                                nk_ = (t.split("-")[0], t.split("-")[-1])
                                if name_rest.get(nk_, 0.0) + (new_lvl_ - tgt_) > a.cap_usd_step_name_room:
                                    n_step_room += 1
                                else:
                                    name_rest[nk_] = name_rest.get(nk_, 0.0) + (new_lvl_ - tgt_)
                                    rec_.update({"lvl": new_lvl_, "lvl_at": stamp,
                                                 "steps": int(rec_.get("steps") or 0) + 1,
                                                 "lvl_why": (f"{stamp}: pacing ${proj_:.2f}, under ${a.cap_usd_step_under:.2f}, "
                                                             f"resting ${rnow_:,.0f}: ${tgt_:,.0f} -> ${new_lvl_:,.0f} "
                                                             f"(at most ${smax(t):,.0f}) {a.note}").strip()})
                                    lvl_, up_, tgt_ = new_lvl_, True, new_lvl_
                                    n_step += 1
                        if pstep_on_:
                            # (FLIP -> STEP) cut to its level, never sized past its own listing; stepped
                            # +$X when it paces under the release line 30+ min after its cut or last step
                            if plv_ > cap_t + 0.5:
                                rec_["lvl"] = plv_
                                for k_ in ("steps", "lvl_why"):
                                    if k_ in uc_prev:
                                        rec_[k_] = uc_prev[k_]
                                if held_ and uc_prev.get("lvl_at"):
                                    rec_["lvl_at"] = uc_prev["lvl_at"]
                            tgt_ = min(usd_, plv_)
                            sd_ = (rest_usd or {}).get(t) or {"bid": [0.0, 0.0], "ask": [0.0, 0.0]}
                            rnow_ = float(sd_["bid"][1]) + float(sd_["ask"][1])
                            new_lvl_ = step_to(t, plv_, proj_, x_)
                            if (held_ and plage_ >= 60.0 * a.cap_usd_step_min and proj_ is not None
                                    and proj_ < a.cap_usd_release and (x_ or {}).get("est_src") == "bot"
                                    and rest_usd is not None and rnow_ >= 0.5 * tgt_ and new_lvl_ > plv_ + 0.5
                                    and usd_ > plv_ + 0.5):
                                nk_ = (t.split("-")[0], t.split("-")[-1])
                                add_ = min(usd_, new_lvl_) - tgt_
                                if name_rest.get(nk_, 0.0) + add_ > a.cap_usd_step_name_room:
                                    n_pstep_room += 1
                                else:
                                    name_rest[nk_] = name_rest.get(nk_, 0.0) + add_
                                    rec_.update({"lvl": new_lvl_, "lvl_at": stamp,
                                                 "steps": int(rec_.get("steps") or 0) + 1,
                                                 "lvl_why": (f"{stamp}: pacing ${proj_:.2f} at the cut, under "
                                                             f"${a.cap_usd_release:.2f}, resting ${rnow_:,.0f}: "
                                                             f"${plv_:,.0f} -> ${new_lvl_:,.0f} (at most "
                                                             f"${smax(t):,.0f}) instead of a release "
                                                             f"{a.note}").strip()})
                                    plv_, tgt_ = new_lvl_, min(usd_, new_lvl_)
                                    n_pstep += 1
                            n_plvl += plv_ > cap_t + 0.5
                        own_ = own_prev_ or own_new_
                        if own_:
                            # (OWN-SIZE STEP) its clock and level: listed at its own size until a first
                            # step, AT its level after (sized up to it, or cut to it)
                            rec_["own"] = True
                            if take_:
                                rec_["paced"] = paced_
                            elif own_prev_ and isinstance(uc_prev.get("paced"), dict):
                                rec_["paced"] = uc_prev["paced"]
                            olv_ = None
                            if own_prev_:
                                for k_ in ("lvl", "steps", "lvl_why", "lvl_at"):
                                    if k_ in uc_prev:
                                        rec_[k_] = uc_prev[k_]
                                try:
                                    olv_ = float(uc_prev["lvl"]) if uc_prev.get("lvl") is not None else None
                                except (TypeError, ValueError):
                                    olv_ = None
                            rec_.setdefault("lvl_at", since_)
                            unw_ = person_unwound(t, p_unw)
                            if unw_:
                                rec_["unw"] = True
                            if own_prev_ and unw_ != bool(uc_prev.get("unw")):
                                # (THE CANDIDATE UNWIND) it starts or ends here: the bid goes from its close
                                # to its full size (or the asks come and go), so the pace read so far is of
                                # another size -- no step until --cap-usd-step-min at the new one
                                rec_["lvl_at"] = stamp
                            if one_on_ and olv_ is not None and olv_ > smax(t) and (alone_ or not one_):
                                # (ONE SIDE) a level set over both sides to fill one (by hand, 12/19): the most
                                olv_ = rec_["lvl"] = float(smax(t))
                            if (alone_ and olv_ is not None and not ((uc_prev or {}).get("one") or {}).get("side")
                                    and not (proj_ is not None and proj_ < step_under_)):
                                # (ONE SIDE) newly counted alone while pacing $1+: it needs no more, so its
                                # level is what that side lists now, not the whole two-sided level on it
                                k_ = alone_ + "_size"
                                now_ = int((uc_prev.get("set") or {}).get(k_) or (n_b if alone_ == "bid" else n_a))
                                now_ = now_ * (c_b if alone_ == "bid" else c_a) / 100.0
                                if 0 < now_ < olv_:
                                    olv_ = rec_["lvl"] = round(now_, 2)
                            elif (alone_ and olv_ is not None and person_unwound(t, p_unw)
                                    and ((uc_prev or {}).get("one") or {}).get("side") not in (None, alone_)):
                                # (THE CANDIDATE UNWIND) its asks went and its bid rests alone: the level
                                # was set on the asks, so it starts again from what the bid lists now
                                now_ = (n_b * c_b if alone_ == "bid" else n_a * c_a) / 100.0
                                if 0 < now_ < olv_:
                                    olv_ = rec_["lvl"] = round(now_, 2)
                                    rec_["lvl_at"] = stamp
                            tgt_ = olv_ if olv_ is not None else usd_
                            if alone_:
                                tgt_ = min(tgt_, float(smax(t)))
                            try:
                                oage_ = min((now - ts(since_)).total_seconds(),
                                            (now - ts(rec_["lvl_at"])).total_seconds())
                            except (TypeError, ValueError, KeyError):
                                oage_ = 0.0
                            sd_ = (rest_usd or {}).get(t) or {"bid": [0.0, 0.0], "ask": [0.0, 0.0]}
                            rnow_ = float(sd_["bid"][1]) + float(sd_["ask"][1])
                            new_lvl_ = step_to(t, tgt_, proj_, x_)
                            if olv_ is None and ltop(t) > a.limit_base and usd_ > limit_of(t, um_prev) + 0.5:
                                new_lvl_ = tgt_     # it lists more than it may rest: its limit steps (LIMIT STEPS)
                            if (own_prev_ and earn_ and not po_off_ and oage_ >= 60.0 * a.cap_usd_step_min
                                    and proj_ is not None and a.cap_usd_step_own <= proj_ < step_under_
                                    and rest_usd is not None and usd_ > 0 and rnow_ >= 0.5 * tgt_
                                    and new_lvl_ > tgt_ + 0.5):
                                nk_ = (t.split("-")[0], t.split("-")[-1])
                                if name_rest.get(nk_, 0.0) + (new_lvl_ - tgt_) > a.cap_usd_step_name_room:
                                    n_ostep_room += 1
                                else:
                                    name_rest[nk_] = name_rest.get(nk_, 0.0) + (new_lvl_ - tgt_)
                                    rec_.update({"lvl": new_lvl_, "lvl_at": stamp,
                                                 "steps": int(rec_.get("steps") or 0) + 1,
                                                 "lvl_why": (f"{stamp}: pacing ${proj_:.2f} at its own "
                                                             + ("level" if olv_ is not None else "size")
                                                             + f" (${a.cap_usd_step_own:.2f} to under "
                                                             f"${a.cap_usd_step_under:.2f}), resting ${rnow_:,.0f}: "
                                                             f"${tgt_:,.0f} -> ${new_lvl_:,.0f} (at most "
                                                             f"${smax(t):,.0f}), own-size step "
                                                             f"{a.note}").strip()})
                                    tgt_ = new_lvl_
                                    n_ostep += 1
                        n_stepped += up_
                        if (usd_ > tgt_ + 0.005 or (up_ and 0 < usd_ < tgt_ - 0.5)
                                or (own_ and rec_.get("lvl") is not None and 0 < usd_ < tgt_ - 0.5)):
                            f_ = tgt_ / usd_
                            pre_, set_ = {}, {}
                            for k, n_, c_ in (("bid_size", n_b, c_b), ("ask_size", n_a, c_a)):
                                if n_ >= 1 and c_ > 0:
                                    pre_[k] = e.get(k)
                                    # (never under 2: a stored 1 is the scanner's old "off" 1-lot)
                                    set_[k] = max(min(n_, 2), int(math.floor(n_ * f_)))
                            e.update(set_)
                            new_ = (sn("bid_size") * max(c_b, 0.0) + sn("ask_size") * max(c_a, 0.0)) / 100.0
                            usd_cut += max(0.0, usd_ - new_)    # (a step up's size-up is not a cut)
                            rec_.update({"pre": pre_, "set": set_, "usd": round(usd_, 2),
                                         "why": (f"{stamp}: " + (f"resting ${rec_['rest_usd']:,.0f} on Kalshi; "
                                                                 if rec_.get("rest_usd") is not None else "")
                                                 + f"listed ${usd_:,.0f} by the touch ("
                                                 + (f"bid {n_b} x {c_b:g}c, ask {n_a} x {c_a:g}c"
                                                    if not (alone_ and own_) else f"the {alone_} alone, {n_b} x {c_b:g}c"
                                                    if alone_ == "bid" else f"the {alone_} alone, {n_a} x {c_a:g}c")
                                                 + "), " + (f"pacing ${proj_:.2f}" if proj_ is not None else "pace unknown")
                                                 + f" -> ${new_:,.0f}: " + ", ".join(f"{k.split('_')[0]} {v}" for k, v in
                                                                                    sorted(set_.items()))
                                                 + f" {a.note}").strip()})
                        elif own_:
                            rec_["why"] = (f"{stamp}: " + (f"pacing ${proj_:.2f} " if proj_ is not None else "")
                                           + f"at its own ${usd_:,.0f} by the touch"
                                           + (f", under {take_from_}" if take_ else "")
                                           + f": own-size step clock from {rec_['lvl_at']} {a.note}").strip()
                        else:
                            rec_["why"] = (f"{stamp}: ${usd_:,.0f} by the touch, under ${cap_t:g}: "
                                           f"nothing to cut {a.note}").strip()
                        if held_ and rec_.get("set") == uc_prev.get("set") and rec_.get("pre") == uc_prev.get("pre"):
                            # the same cut (or the same nothing-to-cut) as the run that made it: its record
                            # keeps that run's note, so the list is not rewritten each pass for a new stamp
                            for k_ in ("why", "usd"):
                                if k_ in uc_prev:
                                    rec_[k_] = uc_prev[k_]
                        if hard_t:
                            rec_["hard"] = True
                        if own_:
                            e["usd_cap"] = rec_
                            n_own += 1
                        elif held_ or rec_.get("set"):
                            e["usd_cap"] = rec_
                            n_ucap += 1
                            n_ucap_new += not held_ and not rel_
                            n_ucap_recut += rel_
                        elif step_on_:
                            # (STEP UP) a hard market listing under its cap is held too, so its clock runs
                            # and it can be stepped when it paces under $1 (the 32's sized-up markets)
                            e["usd_cap"] = rec_
                    if rel_ and "usd_cap" not in e:
                        e["usd_cap"] = rel_rec_          # judged afresh, not cut: stays released
                    if (hard_t and a.cap_usd_step > 0 and "usd_cap" not in e and uc_prev
                            and uc_prev.get("lvl") is not None):
                        # (STEP UP) a level stays with the market though nothing was cut this run
                        e["usd_cap"] = {k_: uc_prev[k_] for k_ in ("lvl", "lvl_at", "lvl_why", "steps", "cap") if k_ in uc_prev}
                        e["usd_cap"].update({"period": pk_, "since": stamp})
                    if isinstance(e.get("usd_cap"), dict):      # (ONE SIDE) its record rides on the market's
                        e["usd_cap"].pop("one", None)
                        if one_ and not e["usd_cap"].get("released"):
                            e["usd_cap"]["one"] = one_
            # LIMIT STEPS (Jack 2026-12-18: "Yes", to $5,000 a strike on FX and Treasury, told that a strike steps
            # $500 at a time and stops once it paces $1; "Crypto and s&p can go up to 3000 if necessary"). On a
            # series with its own cap the bot rests a market at most --limit-base until this entry's "usd_max"
            # says more (incentive_mm.market_usd_cap_now). It follows the market's $ level (not a HARD file's:
            # 69 crypto strikes listed $3,000-5,250 at $2,500 resting, every judged one at $1+); a market
            # listing more than it
            # may rest (its contracts, no level) steps here, the same step, clock and pace test: pacing under
            # $1 on the bot's own read, resting 90%+ of the limit, flat. Never lowered inside a period.
            if a.cap_usd > 0 and pin is None and a.cap_usd_step > 0 and ltop(t) > a.limit_base:
                uc_ = e.get("usd_cap") if isinstance(e.get("usd_cap"), dict) else {}
                lim_ = limit_of(t, um_prev)
                um_ = dict(um_prev) if um_prev else None
                try:
                    lv_ = 0.0 if uc_.get("hard") else min(ltop(t), float(uc_.get("lvl") or 0))
                except (TypeError, ValueError):
                    lv_ = 0.0
                if lv_ > lim_ + 0.5:
                    um_ = {"usd": lv_, "at": stamp, "period": pk_, "why": f"{stamp}: its level {a.note}".strip()}
                elif (proj_ is not None and proj_ < step_under_ and x_.get("est_src") == "bot"
                      and x_.get("active") and float(x_.get("rest_ct") or 0) > 0
                      and abs(float(x_.get("pos") or 0)) < 1 and rest_usd is not None and lim_ < ltop(t) - 0.5):
                    sd_ = rest_usd.get(t) or {"bid": [0.0, 0.0], "ask": [0.0, 0.0]}
                    rnow_ = float(sd_["bid"][1]) + float(sd_["ask"][1])
                    if rnow_ >= 0.9 * lim_:
                        at_ = (um_ or {}).get("at") or uc_.get("lvl_at") or uc_.get("since") or stamp
                        try:
                            age_ = (now - ts(at_)).total_seconds()
                        except (TypeError, ValueError):
                            age_ = 0.0
                        if age_ >= 60.0 * a.cap_usd_step_min:
                            new_ = min(ltop(t), lim_ + a.cap_usd_step)
                            um_ = {"usd": new_, "at": stamp, "period": pk_,
                                   "why": (f"{stamp}: pacing ${proj_:.2f}, resting ${rnow_:,.0f} of ${lim_:,.0f}: "
                                           f"-> ${new_:,.0f} (at most ${ltop(t):,.0f}) {a.note}").strip()}
                            n_lstep += 1
                        elif um_ is None:
                            um_ = {"usd": lim_, "at": at_, "period": pk_, "why": f"{stamp}: step clock {a.note}".strip()}
                elif (um_ is not None and lim_ <= a.limit_base + 0.5 and proj_ is not None
                      and proj_ >= step_under_):
                    um_ = None                      # back at $1 before a first step: its clock starts over
                if um_ is not None:
                    e["usd_max"] = um_
                    n_lim += float(um_["usd"]) > a.limit_base + 0.5
            # PACE OFF (--pace-off, Jack 2026-12-03: "Standing rule"): last, after the $ cap
            if a.pace_off > 0 and pin is None:
                pk_ = e.get("period_start") or "wave-1104"
                same_ = bool(po_prev) and po_prev.get("period") == pk_
                if same_ and isinstance(po_prev.get("pre"), dict):
                    # off for the rest of the period: off again, at the sizes this run worked out
                    rec_ = dict(po_prev)
                    rec_["pre"] = {k: e.get(k) for k in ("bid_size", "ask_size")}
                    rec_["set"] = {"bid_size": 0, "ask_size": 0}
                    e.update(rec_["set"])
                    e["pace_off"] = rec_
                    n_poff += 1
                elif not rows:
                    # pace unknown (dashboard down or stale): no new read; a pending count stands
                    if same_:
                        e["pace_off"] = po_prev
                        n_poff_pend += 1
                else:
                    x_ = rows.get(t)
                    if x_ is not None and x_.get("period") != pk_:
                        x_ = None                   # the dashboard's row is another period's
                    try:
                        proj_ = float(x_["proj_period"]) if x_ is not None and x_.get("proj_period") is not None else None
                    except (TypeError, ValueError):
                        proj_ = None
                    # the clock: from the period start, or the listing if later ("added": "scan <ISO> (...)")
                    try:
                        t0_ = ts(pk_)
                    except (TypeError, ValueError):
                        t0_ = None
                    try:
                        add_ = str(e.get("added") or "").split()
                        if len(add_) > 1 and add_[0] == "scan":
                            t0_ = max(t0_, ts(add_[1])) if t0_ is not None else ts(add_[1])
                    except (TypeError, ValueError):
                        pass
                    age_h_ = (now - t0_).total_seconds() / 3600.0 if t0_ is not None else -1.0
                    # NOT WHILE THE $ CAP HOLDS IT (Jack 2026-12-04, "Yes, all three"): a live paced cut, a
                    # hard market with steps left, or one released in the last 30 min -- its pace is the
                    # cut's (12/04: VT-RWAR read $0.73 at its $1k cut while averaging $1.12 for the week)
                    uc_ = e.get("usd_cap") if isinstance(e.get("usd_cap"), dict) else {}
                    capheld_ = False
                    if a.cap_usd > 0 and uc_ and uc_.get("period") == pk_:
                        if uc_.get("released"):
                            try:
                                capheld_ = (now - ts(uc_["released"])).total_seconds() < 1800
                            except (TypeError, ValueError):
                                capheld_ = False
                        elif uc_.get("own"):
                            # (OWN-SIZE STEP) judged as any market, except in the 30 min after a step: the
                            # dashboard's 15-min mean still reads the re-placed orders
                            # STEP BEFORE OFF (Jack 2026-12-23: "Size should step up on any markets. Not
                            # just .75 to 1"): nor while a step is still due -- a level under the most it
                            # steps to, its pace in the step's band, its clock or last step under two step
                            # clocks old. Past that it cannot step (resting under half its level, no name
                            # room): judged. With the band from $0.75 no pace under the line is in it
                            try:
                                lage_ = (now - ts(uc_["lvl_at"])).total_seconds()
                                capheld_ = bool(uc_.get("steps")) and lage_ < 1800
                                if (not capheld_ and proj_ is not None and a.cap_usd_step > 0
                                        and 0 < a.cap_usd_step_own <= proj_ and line_ is None):
                                    capheld_ = (float(uc_.get("lvl") or 0) < smax(t) - 0.5
                                                and lage_ < 120.0 * a.cap_usd_step_min)
                            except (TypeError, ValueError, KeyError):
                                capheld_ = False
                        elif uc_.get("hard"):
                            try:
                                lv_ = float(uc_.get("lvl") or uc_.get("cap") or 0)
                            except (TypeError, ValueError):
                                lv_ = 0.0
                            capheld_ = a.cap_usd_step > 0 and lv_ < smax(t) - 0.5 and line_ is None
                        else:
                            capheld_ = uc_.get("set") is not None
                    under_ = (proj_ is not None and proj_ < pace_off_ and age_h_ >= a.pace_off_after_h
                              and x_.get("est_src") == "bot" and bool(x_.get("active"))
                              and float(x_.get("rest_ct") or 0) > 0
                              and x_.get("ustate") not in ("unwinding", "unwinding, nothing resting"))
                    # counted only when it would have been judged (12/04 19:45Z: counting every market the
                    # cap holds read "509 not judged", nearly all of them pacing over the line)
                    n_poff_cap += under_ and capheld_
                    under_ = under_ and not capheld_
                    if under_:
                        reads_ = int(po_prev.get("reads") or 0) if same_ else 0
                        first_ = po_prev.get("first") if same_ else None
                        last_ = po_prev.get("last") if same_ else None
                        try:
                            gap_ok_ = last_ is None or (now - ts(last_)).total_seconds() >= 60.0 * a.pace_off_gap_min
                        except (TypeError, ValueError):
                            gap_ok_ = True
                        if gap_ok_:
                            reads_, last_ = reads_ + 1, stamp
                            first_ = first_ or stamp
                        if reads_ >= max(1, a.pace_off_reads):
                            rec_ = {"period": pk_, "since": stamp, "first": first_, "reads": reads_,
                                    "pre": {k: e.get(k) for k in ("bid_size", "ask_size")},
                                    "set": {"bid_size": 0, "ask_size": 0}, "proj": round(proj_, 2),
                                    "why": (f"{stamp}: pacing ${proj_:.2f} this period ({age_h_:.0f} h in), under "
                                            f"${pace_off_:.2f} on {reads_} reads since {first_}"
                                            + ("" if line_ is None else
                                               f" (${payout_floor.wave_rate(ts(pk_), now):.2f} a day: "
                                               f"Kalshi pays from $0.01 now)")
                                            + ": off for the rest of "
                                            f"the period, its size back at its next relight {a.note}").strip()}
                            e.update(rec_["set"])
                            e["pace_off"] = rec_
                            n_poff += 1
                            n_poff_new += 1
                            poff_new_rows.append({"at": stamp, "wave": a.note, "ticker": t, "proj": rec_["proj"],
                                                  "reads": reads_, "first": first_, "period": pk_,
                                                  "hours_in": round(age_h_, 1), "under": round(pace_off_, 4),
                                                  "pre": rec_["pre"]})
                        else:
                            e["pace_off"] = {"period": pk_, "first": first_, "last": last_, "reads": reads_}
                            n_poff_pend += 1
        if ucap_snap:
            n_ucap_chg = sum(1 for t_, s_ in ucap_snap.items()
                             if json.dumps({k: (cur.get("markets") or {}).get(t_, {}).get(k)
                                            for k in ("size", "bid_size", "ask_size", "usd_cap", "usd_max")},
                                           sort_keys=True) != s_)
        else:
            n_ucap_chg = 0
        n_poff_chg = sum(1 for t_, s_ in poff_snap.items()
                         if json.dumps({k: (cur.get("markets") or {}).get(t_, {}).get(k)
                                        for k in ("size", "bid_size", "ask_size", "pace_off")},
                                       sort_keys=True) != s_)
        msg = (f"{stamp} {len(series)} series since {a.since}: {n_seen} live entries, "
               f"{n_room} widened {a.room}c, {n_band} banded "
               f"{a.price_min}-{a.price_max}c" if a.price_min is not None else
               f"{stamp} {len(series)} series since {a.since}: {n_seen} live entries, {n_room} widened {a.room}c")
        if bank is not None:
            msg += (f"; bank early: {n_banked} past ${a.bank_usd:.2f} this period, "
                    f"{n_max} at {M or B}, {n_up} sized up, {n_down} sized down")
        if tiers or stiers:
            msg += (f"; cheap sides ({', '.join(f'<= {c:g}c x{m:g}' for c, m in tiers)}"
                    + "".join(f"; {ss} {sd.split('_')[0]} " + ", ".join(f"<= {c:g}c x{m:g}" for c, m in v)
                              for (ss, sd), v in sorted(stiers.items())) + f"): {n_cheap} re-sized")
        if n_cheap_note:
            msg += f"; {n_cheap_note} cheap-side note(s) re-stated (a side held at the same size for a new reason)"
        if a.tier_file:
            msg += (f"; tier reach (--tier-file): {len(tier_ext)} markets"
                    + (f" out to {next(iter(tier_ext.values())):g}c" if tier_ext else "")
                    + f", {n_reach_sides} side(s) of {len(reach_mk)} at x{tiers[-1][1]:g} by it" if tiers else
                    "; tier reach (--tier-file): no --cheap-tiers to reach with") + tier_why
        if a.flip_through:
            msg += f"; flip-through: {n_flip} set"
        if a.wave_added:
            msg += f"; wave added {a.wave_added}: {n_wadd} set"
        if fair_map is not None:
            msg += (f"; fair limits ({os.path.basename(a.fair_file)}, margin {a.fair_margin:g}c + vol err "
                    f"{a.fair_vol_err:g}{' + staleness' if fair_extra else ''}, floor {fair_floor}c"
                    f"{'; ' + fair_why if fair_why else ''}): {n_fair} clamped, {n_fair_none} with no fair "
                    f"({'floors only' if fair_floor else 'nothing rests'})")
        if a.no_halts:
            msg += f"; no halts: {n_nohalt} set"
        elif a.halts_on:
            msg += f"; halts on: no_halts cleared on {n_nohalt}"
        if a.follow_book:
            msg += f"; follow_book: {n_follow} set"
        if a.cushion is not None:
            msg += f"; cushion {a.cushion}: {n_cush} set"
        if a.reanchor is not None:
            msg += (f"; follow the book ({a.reanchor}c off the touch, toward the taker at most "
                    f"{a.reanchor_step}c a run, held on a {a.reanchor_jump}c+ jump): {n_anch} re-anchored, "
                    f"{n_capped} capped or held, "
                    f"{n_traded} traded (guard follows the trade), {missed} missed by the read")
        if twin_skip:
            msg += (f"; twin skip ({','.join(sorted(twin_skip))}): {len(twin_skipped)} market(s) quote both sides "
                    f"though their twin holds {a.twin_block:g}+" + (f" ({', '.join(sorted(twin_skipped))})" if twin_skipped else ""))
        if a.cost_mult:
            msg += ("; cost multiple (--cost-mult "
                    + ", ".join(f"{s_}:{k_.split('_')[0]}:<={c_:g}c:x{m_:g}" for (s_, k_), (c_, m_) in sorted(cmults.items()))
                    + f"): {n_cmult_sides} side(s) of {len(cmult_mk)} markets"
                    if cmults else "; cost multiple: off (PVD_COST_MULT=0)")
        if a.side_mult_file:
            msg += (f"; side multiples (--side-mult-file, {len(smults)} markets): "
                    f"{n_smult_sides} side(s) of {len(smult_mk)} markets" + smult_why)
        if abs(a.size_mult - 1.0) > 1e-9 or n_scaled or tmult:
            msg += f"; sizes x{a.size_mult:g}" + (f" ({len(tmult)} markets with their own multiple)" if tmult else "") \
                + f": {n_scaled} re-scaled" + tmult_why
        if pins:
            msg += f"; pinned ({', '.join(f'{k} {v}' for k, v in sorted(pins.items()))}): {n_pin} set"
        if pause_at:
            n_paused_now = sum(1 for e in (cur.get("markets") or {}).values()
                               if isinstance(e.get("tpause"), dict))
            msg += (f"; paused at ({', '.join(f'{k} {v:g}c' for k, v in sorted(pause_at.items()))}): "
                    f"{n_paused_now} paused now ({n_pause} changed: {n_pause_off} off, {n_pause_unw} unwind-only)")
        if a.cap_usd > 0:
            msg += (f"; $ cap ${a.cap_usd:g} (pacing >= ${a.bank_usd:.2f}, resting more" + ("" if rows else ", pace unknown: no new cuts")
                    + rest_why
                    + f"): {n_ucap} capped ({n_ucap_new} new, {n_ucap_recut} re-cut "
                    + (f"{a.cap_usd_recut_min:g}+ min after a release" if a.cap_usd_recut_min >= 0 else "(off)")
                    + f", ${usd_cut:,.0f} cut by the touch), {n_ucap_rel} released under ${a.cap_usd_release:.2f}"
                    + (f"; {len(ucap_at)} market(s)/series on their own cap" if ucap_at else "")
                    + (f", HARD by the listing ({n_ucap_hard} judged)" if ucap_at and a.cap_usd_file_hard else "")
                    + (f"; step up {step_txt} under ${a.cap_usd_step_under:.2f} to ${a.cap_usd_step_max:,.0f}: "
                       f"{n_step} stepped, {n_stepped} above the file, {n_step_room} held by the name room"
                       if ucap_at and a.cap_usd_file_hard and a.cap_usd_step > 0 else "")
                    + (f"; flip -> step {step_txt} under ${a.cap_usd_release:.2f} to "
                       f"${a.cap_usd_step_max:,.0f}: {n_pstep} stepped, {n_plvl} cut(s) above ${a.cap_usd:g}, "
                       f"{n_pstep_room} held by the name room"
                       if a.cap_usd_step > 0 else "")
                    + (f"; own-size step {step_txt} from ${a.cap_usd_step_own:.2f} to under "
                       f"${a.cap_usd_step_under:.2f} (to ${a.cap_usd_step_max:,.0f}{smax_txt}"
                       + (f", not {', '.join(sorted(own_skip))}" if own_skip else "")
                       + (f", only {', '.join(sorted(own_only))}" if own_only else "")
                       + f"): {n_own} on it (clock or level), {n_ostep} stepped, {n_ostep_room} held by the name room, "
                       + f"{n_otake - n_rtake} taken from a cut that no longer binds"
                       + (f", {n_rtake} taken from a release" if n_rtake else "")
                       + (f", {n_alone} counted on the one side they rest" if a.cap_usd_step_own_one_side else "")
                       + (f"; the bot is buying back {', '.join(sorted(k_.split(':')[-1] for k_ in p_unw))}: its "
                          f"unwinding markets step too" if p_unw else "")
                       if a.cap_usd_step_own > 0 and a.cap_usd_step > 0 else "")
                    + (f"; limit steps to the series' own cap{smax_txt}: limit over ${a.limit_base:,.0f} on {n_lim} "
                       f"({n_lstep} stepped)" if smax_by else "")
                    + (f"; close to $1 (${a.cap_usd_near:.2f}+) on to "
                       + ", ".join(f"${c_:,.0f}" for c_ in sorted(set(near_by.values())))
                       + f": {n_near} past the series' own cap" if near_by else "")
                    + own_why
                    + ucap_why)                      # (with the cap on: only a $ cap file it could not read)
        elif n_ucap_lift or ucap_why:
            msg += (ucap_why or "; $ cap: off") + f": {n_ucap_lift} cuts undone"
        if a.pace_off > 0:
            msg += (f"; pace off under ${a.pace_off:.2f} ({a.pace_off_after_h:g}+ h into a period, "
                    f"{a.pace_off_reads} reads {a.pace_off_gap_min:g}+ min apart"
                    + ("" if rows else ", pace unknown: no new reads")
                    + f"): {n_poff} off for the period ({n_poff_new} new), {n_poff_pend} on a first read"
                    + (f", {n_poff_cap} under the line not judged while the $ cap holds them" if a.cap_usd > 0 else ""))
        elif n_poff_lift or poff_why:
            msg += (poff_why or "; pace off: off") + f": {n_poff_lift} offs undone"
        if n_cent:
            msg += (f"; {n_cent} in a period under Kalshi's $0.01 minimum: no size step to reach $1 there"
                    + (", pace off on $ a day x the period's days" if a.pace_off > 0 else ""))
        msg += bank_msg
        if a.write and (n_room or n_band or n_up or n_down or n_cush or n_anch or n_touch or n_flip or n_nohalt or n_cheap or n_cheap_note or n_follow or n_scaled or n_pin or n_pause or n_wadd or n_fair or n_ucap_chg or n_poff_chg):
            cur["tune_last"] = msg          # one key, overwritten (this runs every 15 min)
            tmp = LIST + ".tune.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(cur, fh, indent=1, sort_keys=True)
            replace_retry(tmp, LIST)
            print("WROTE", msg)
            if poff_new_rows:
                pace_off_record(a, poff_new_rows)
        else:
            print(("nothing to change: " if a.write else "dry run: ") + msg)
    finally:
        if a.write and os.path.exists(LOCK):
            os.remove(LOCK)
    return 0


def pace_off_record(a, rows: list) -> None:
    """Append the markets this run turned off to the pace-off log (--pace-off-log, else
    pace_off.jsonl beside --bank-hist): WHAT IT DID. A write that fails is printed, never
    raised -- the offs are already on the list."""
    path = a.pace_off_log
    if path is None:
        path = os.path.join(os.path.dirname(a.bank_hist), "pace_off.jsonl") if a.bank_hist else ""
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, sort_keys=True) + "\n")
        print(f"PACE OFF: {len(rows)} market(s) off for the period, recorded in {path}")
    except OSError as ex:
        print(f"PACE OFF: {len(rows)} market(s) off; the record failed ({ex})")


if __name__ == "__main__":
    sys.exit(main())
