# Launcher for the Kalshi incentive-rewards market maker (incentive_mm.py).
# Mirrors run_crypto_touch_mm.ps1: runs under Windows Task Scheduler (at
# logon), restarts the bot forever if it exits, logs to
# run-logs\incentive-mm\incentive-mm-YYYY-MM-DD.log. The mirror (-Instance b,
# below) logs to its own run-logs\incentive-mm-b\.
#
# NOT REGISTERED AS A TASK YET (deliberate — see INCENTIVE_MM_HANDOFF.md for
# the go-live checklist and the Register-ScheduledTask command).
#
# No secrets live in this file: alert credentials are read from the
# user-level environment (HKCU\Environment).

param(
    # 90 -> 60 -> 30 (Jack 2026-07-21) -> 10 (Jack 2026-08-02 "do A"): the old
    # <15s contention warning predates the Advanced API tier (read 300/s
    # sustained) + the 25ms client throttle; measured cycle WORK is ~22s at
    # the ~360-market universe, so poll 10 = ~32s effective cadence at ~12
    # req/s (~4% of the shared read budget). Watch for 429s in the log after
    # any further cut. The KXTEMP fast-lane (IMM_FAST_LANE_SECS, in-code)
    # additionally re-quotes temp books between full cycles.
    [string]$PollSecs = "10",
    # Micro-probe mode (go-live phase 1): 1/5-size ladders on ~10 markets,
    # ~$200 collateral. Run one full PAID period this way and reconcile
    # Kalshi's actual credits against the estimator before scaling up.
    [switch]$Probe,
    # THE MIRROR (Jack 2026-12-05: "want to mirror IMM bot on a different
    # kalshi account, and run both in parallel before eventually sunsetting
    # the current kalshi account"). "a", the default, is today's bot on
    # today's account, launched exactly as before. "-Instance b" runs the
    # same code and the same launcher env on the second account: its key
    # from HKCU (IMM_B_KALSHI_API_KEY_ID + IMM_B_KALSHI_PRIVATE_KEY_PATH,
    # imm_account.py), its own status dir, log and transcript
    # (run-logs\incentive-mm-b), the cross-account guard on (imm_sibling.py)
    # and "--instance b" on its python's command line, which is how
    # restart_imm.ps1, the watchdog and imm_health_alert.py tell the two
    # bots apart. Task 'KL incentive_mm b' runs it (register_imm_b.ps1,
    # MIRROR_RUNBOOK.md).
    [ValidatePattern('^[a-z]$')]
    [string]$Instance = "a"
)

$Python = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"
$Repo = "C:\Users\jackd\Documents\KL"
$Instance = $Instance.ToLower()
# Each bot's own folder: its log, transcript and status dir (the bot's
# STATUS_DIR). A's is the run-logs\incentive-mm it always was.
$LogDir = Join-Path $Repo ("run-logs\incentive-mm" + $(if ($Instance -eq "a") { "" } else { "-$Instance" }))
# A's folder: the guard's registry, A's HALT, and the inputs B copies from A.
$SharedDir = Join-Path $Repo "run-logs\incentive-mm"

# Transcript: Task Scheduler swallows console errors; this file is the only
# way to see why the launcher died before its first loop iteration.
try { New-Item -ItemType Directory -Force $LogDir | Out-Null } catch {}
try { Start-Transcript -Path (Join-Path $LogDir "launcher-transcript.log") -Append | Out-Null } catch {}

Set-Location $Repo
New-Item -ItemType Directory -Force $LogDir | Out-Null

$env:PYTHONIOENCODING = "utf-8"
# The rich HTML morning digest (send_imm_digest.py) is a section of the 7:00
# portfolio email since 2026-10-02. Suppress the bot's own plain-text
# one-liner email so there's no duplicate; it still STORES the daily summary
# in status_incentive_mm.json (the digest reads activity figures from it).
$env:IMM_SUMMARY_EMAIL = "0"
# Task Scheduler sessions can lack APPDATA (hides pip --user installs).
$UserSite = "C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages"
# The task session may not inherit user env vars — pull alert creds from HKCU.
foreach ($v in "ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD") {
    if (-not (Get-Item "env:$v" -ErrorAction SilentlyContinue)) {
        $val = [Environment]::GetEnvironmentVariable($v, "User")
        if ($val) { Set-Item "env:$v" $val }
    }
}

# Spread startup vs the crypto fleet's at-logon herd (shared account API).
Start-Sleep -Seconds (Get-Random -Maximum 45)

$ProbeEnv = ""
if ($Probe) {
    # TTL/refresh raised vs defaults: with the crypto fleet sharing the
    # account's API throughput, order writes run ~5s each — a 60-order book
    # takes ~5 min to rewrite, so a 420s refresh would full-churn forever
    # (the fleet's hard-learned lesson). 1800/1500 = ~28% rewrite duty cycle;
    # cutoff-capped expirations still bound event risk exactly.
    # KALSHI_RATE_LIMIT_MS 100->25 (40 calls/s, was 10) and placements/cycle
    # 120->250 (Jack 2026-07-23): account is on Advanced (write 600 burst /
    # 300/s sustained), so 40/s is ~13% of budget and the ~30ms warm round-trip
    # (not the throttle) becomes the real floor = quote as fast as the wire
    # allows. Env-scoped: the 16 crypto bots keep 100ms and don't starve the
    # shared write budget.
    # placements/cycle 250 -> 1000 (Jack 2026-10-01, "both"), now PACED in
    # code at IMM_PLACE_RATE_PER_SEC (12 writes/s; amends share the cap and
    # the pace). A capped cycle used to fire its 250 in ~10s, and both
    # account-wide 429 storms of 10/1 -- 13:25Z (a renewal wave) and 15:14Z
    # (the restart rebuild) -- landed in exactly those seconds, with
    # crypto-touch / crypto-annual / updown rejected alongside the IMM; the
    # "~13% of budget" above did not hold in practice. A full 1000-order cycle
    # now spreads over ~85s at half the old peak rate.
    # Quiet-hours ladder boost (Jack 2026-07-25): non-KXTEMP rungs x2 during
    # ET 3-7am — 1/3.3 the traded flow, half the fill turnover, ~breakeven
    # non-temp fill P&L (KXTEMP excluded in code: IMM_HOUR_MULT_EXCLUDE).
    # Ladder 5/5/5 -> 8/0/0 (Jack 2026-07-25, from the shape sim on 198 live
    # books): reward weight halves per tick behind the touch and 55/198 books
    # walk-truncate deeper rungs to ZERO score, while touch fills are the
    # cheapest per contract (-0.9c vs -5.3c at depth 2) — all-at-the-touch
    # dominates; total 15 -> 8 was Jack's exposure trim.
    # 0:30 -> 0:20 global (Jack 2026-08-01 night: "move down everything to 20");
    # IMM_TEMP_LEVELS=0:20 RESTORED 8/2: dropping it fell back to the temp override's 5/2/2 code default (NOT the global), whose multi-rung shape + atref collapse tripped level_cap and killed all temp quoting overnight. Mention
    # x1.5 off (code default 1.0). Caps pinned EXPLICITLY (Jack same night):
    # IMM_MAX_POSITION=150 + IMM_MAX_EVENT=1000 for ALL series -- replaces the
    # old mult-derived mention-only 150/1000; base was 100/500, then /667.
    # IMM_MAX_TOTAL_RESTING 2000 -> 4000 (Jack 2026-08-02): the 2000 cap was
    # sized for the ~263-market universe; post-explosion (~360 quoted, pads
    # included) peak books approached it and the cap silently blocks
    # placements when hit. 610 resting at raise time; alerts still fire.
    # KXTEMP re-allowed + IMM_TEMP_LEVELS=0:20 (Jack 2026-08-01 pm: "reallow the
    # hourly temp markets... contract size 20 instead of 30"). IMM_MAX_EVENT
    # 500 -> 667 => mention-family event cap 750 -> ~1000 (Jack: "increase caps
    # to 150/1000"; per-market mention cap already 150). At-ref rungs are BAND-
    # EXEMPT both sides (Jack: no arbitrary 5c/90c pin when the reference is
    # deeper) — safe: at-ref bids only rest at/below touch, asks at/above.
    # 0:10 -> 0:30 + IMM_LADDER_MODE=atref (Jack 2026-08-01): amended program
    # rules (eff 7/30) score the whole top-of-book band at full weight, so
    # per-contract share is ~size/band (~/200) not touch-multiplied; shape sim
    # v2 (imm_shape_sim_v2.py): at-ref = same est reward as all-at-touch at
    # ~half the fill exposure and ~2/3 collateral. 30/side rebuilds the share
    # the band dilution took. Rain override removed (Jack 2026-08-01 pm): rain runs the global 30/side at-ref.
    # 0:8 -> 0:10 (Jack 2026-07-25 pm). Gas trackers blocklisted same day
    # (Jack: stop quoting KXAAAGASW/M/D + KXUSGASCPI). KXRAIN prefix added
    # 2026-07-26 pm (Jack: "remove all rain markets from the allowlist" —
    # covers the daily KXRAIN + all KXRAIN<CITY>M monthlies). Blocklist =
    # FROZEN: no orders at all, positions ride to settlement.
    # Gas trackers UN-blocklisted (Jack 2026-08-02 "reconsider gas trackers"):
    # re-enter under the code-level re-entry guards ($2/day rate floor +
    # safe-join). No sniper collision: day-dated tickers stop quoting at
    # midnight ET before print day; the 3:20am snipe finds IMM already out.
    # IMM_FORCE_EVENTS: per-event floor/hopeless bypass for Kalshi data-bug
    # events (2026-08-03 TRUMPMENTION: program period stamped to Aug 18 on a
    # same-day event). REMOVE entries once the event settles.
    # IMM_COLLATERAL_BUDGET 20000 -> 50000 (Jack 2026-08-04). At 20k the budget
    # was over-subscribed ($16,325 ladder + $5,866 inventory reserve = $22,191)
    # and, because sticky retention is seeded BEFORE the yield ranking, the
    # incumbent earnings-mention book (450 markets / 36 events) held all of it.
    # Hourly KXTEMP relists every hour and can never be an incumbent, so all 50
    # temp markets were rejected at 11:02Z — 28 extreme_mid, 4 one_sided and 18
    # on budget alone — despite temp being 67% of lifetime credited reward.
    # KXRAIN-26AUG05 (the top-ranked unquoted event, ~$143/day) was blocked the
    # same way. NOTE the budget is a MODELLED reservation (x0.65 realization),
    # not cash: account cash was $9,470 when this was raised, so past ~$10k the
    # real governor is Kalshi rejecting orders for insufficient balance, with
    # the account-value floor (IMM_ACCOUNT_DROP_HALT, $2,000/day in code since
    # 2026-10-03; the cash IMM_BALANCE_DROP_HALT=5000 it replaced is gone)
    # and the daily-loss halt underneath.
    # 50000 -> 100000 (Jack 2026-10-01 "raise budget to $100k"), the same day
    # IMM_MAX_MARKETS went 200 -> 1000: with the event cap out of play the
    # budget is the breadth governor, and ~$45k of the 50k was spoken for
    # ($26.2k ladder + $18.8k inventory reserve at 50c/contract). The same
    # caveat holds: account cash was $8,077 (equity $25.5k) at the change.
    # KXTRUMPMENTION BLOCKED 2026-08-05 (Jack "block KXTRUMPMENTION markets").
    # Blocklist = FROZEN: zero new orders, existing resting quotes cancelled on
    # the next cycle, positions ride to settlement. At the time of blocking the
    # bot held 33 markets / 1,025 contracts (net -618 on KXTRUMPMENTION-26AUG05,
    # which settles 4:30pm ET today) and had 49 resting orders / 848 contracts.
    # PREFIX match, so KXTRUMPMENTIONB is caught too — narrow to an exact
    # series list if only the base family is meant.
    # IMM_FORCE_EVENTS emptied in the same edit: it held KXTRUMPMENTION-26AUG05
    # (the Aug 18 program-period data bug), which the block makes moot — and a
    # force entry for a blocked series reads like a contradiction later.
    # KXMAMDANIMENTION BLOCKED 2026-08-05 pm (Jack: "yes blocklist this").
    # THE POOL IS FINE — the CLOCK is broken. Do not read this as a bad-pool
    # block. MEASURED: 14 programs, one per market, $100.00/market over
    # 2026-08-05T19:00Z -> 2026-08-27T14:00Z (21.79d) = $4.59/day/market,
    # $1,400 event pool; cycle_log_2026-08-05.csv carries pool_per_day=4.59 in
    # all 1,856 MAMDANI rows. That is a healthy pool, mid-pack on yield.
    # THE DEFECT: trade_cutoff_utc()/parse_event_date() (incentive_mm.py:1939,
    # :1685) read the "26AUG06" ticker segment as the EVENT date and cut the bot
    # out at 2026-08-06T04:00Z. MEASURED: Kalshi's own close_time and
    # expiration_time for these strikes are 2026-08-27T14:00:00Z. For these
    # political-mention series the ticker date is a LISTING date, not a
    # resolution date, so the bot plays ~9h of a 22-day program. Note
    # expected_expiration cannot rescue it: it is only consulted inside the
    # event_day_cutoff_et override branch, and min() can only pull the cutoff
    # EARLIER — a series with no override gets the raw ticker date as a ceiling.
    # CONSEQUENCE: est_peak projects $0.37-$0.87/market, all under the $1.00
    # per-market Kalshi floor => expected credit $0.00 x 14 (modelled).
    # So the block is correct WHILE THE CUTOFF BUG EXISTS, and should be
    # revisited the moment it is fixed. This heuristic was right until ~late
    # July: of 276 historical MENTION events the median program is 1.05d and
    # only 11 exceed 5d. Kalshi started issuing 16-24d mention programs.
    # SAME BUG, OPPOSITE SIGN — currently costing us money in the other
    # direction: KXTRUMPMENTIONB-26AUG04 ($2,500 pool, ~20.7d left) and
    # KXTRUMPMENTION-26AUG05 ($3,300, ~14.7d left) are LIVE programs the bot
    # cannot touch because their ticker cutoff already passed. ~$5,800 of pool
    # sitting idle. Fixing the cutoff is worth more than any blocklist entry.
    # IMM_BENCH_COOLDOWN 4h -> 1h (Jack 2026-08-06: "bench only 1hr instead of
    # 4hr going fwd"). The bench fires on 30 consecutive ZERO-reward-share
    # cycles (:4905), which measures OUR resting size — so it cannot tell "this
    # book can't earn" from "we had no orders up". MEASURED that morning:
    # Kalshi went down for maintenance ~07:16-09:00Z (19,949 503s in hour 07Z,
    # 18,737 in 08Z, 13 in 09Z); the failsafe cancelled every order at
    # 07:18:44Z after 4 consecutive cycle errors; with nothing resting, all 307
    # bench events fired 07:45:59-08:13:29Z — exactly 30 cycles later at the
    # degraded ~54s/cycle. That benched 293 of 471 candidates and cut selected
    # 390 -> 31 and est reward ~$404 -> ~$159/day for four hours, none of it a
    # statement about the markets. 1h caps the blast radius of any future
    # outage at ~1/4 the lost quoting time. NOT the root fix: the real bug is
    # that zero-share strikes accrue while the bot has no orders up through no
    # fault of the book. bench_until is in-memory only (:2707/:4190/:4905, not
    # in _save_persist), so a restart also clears the whole bench instantly.
    # KXEARNINGSMENTIONAC blocked 2026-08-06: imm_earnings_overrides.py reports
    # it UNRESOLVED, so the event has no call-time guard and falls back to
    # midnight-ET-of-ticker-date (26AUG12). That fallback is NOT safe -- a call
    # KXEARNINGSMENTIONAC unblocked 2026-08-07 (Jack "yes"): call time found in
    # Air Canada's own media advisory — analyst call 8:00 AM ET Wed Aug 12 —
    # and set as an event_start_override, so the stand-down fires 07:50 ET.
    # The AC scraper gap is structural (TSX listing, Nasdaq-derived calendar):
    # any non-US name will come up UNRESOLVED and needs a manual --set.
    # KXMAMDANIMENTION unblocked same day (Jack "allowlist KXMAMDANIMENTION").
    # Its announcement times are BROADCAST UNRESOLVED, so the call-window
    # freeze cannot protect those events — quoting runs on ticker-date cutoff
    # alone, and the OPEN parse_event_date listing-date bug is unpatched again.
    # FORCE_EVENTS (Jack 2026-08-07 "should also be quoted across markets"):
    # NCLH/FSLR held only reduce-only orphan positions, which do NOT count as
    # sticky membership — so their events ranked as NEW and the $2/day
    # re-entry rate floor excluded every sibling strike (books are 6k-26k deep
    # vs target 1000; our 20-contract share estimates in pennies/day).
    # Forcing bypasses the floors + hopeless exit ONLY — cutoff, bands, caps
    # and budget still apply. DKNG entry is self-limiting (stand-down 08:20
    # ET 8/7 = call 08:30 minus the 10-min override buffer, settles same
    # day); prune it on the next touch.
    # IMM_MAX_MARKETS (the distinct-EVENTS cap) 75 -> 100 (Jack 2026-09-01
    # "also increase event threshold to 100"): the 9/1 family enrollment
    # (FT/APP/state gas) pushed selection to 70/75 events — the cap was about
    # to become the silent breadth governor instead of the collateral budget.
    # 100 -> 150 (Jack 2026-09-10 pm "increase 100 event cap to 150"): the
    # *CC credit-card family (30 events, 3 strikes each after the ROI cap)
    # took the book to 100/100 the moment it was allowed in, with three CC
    # events left out as not_ranked. 150 -> 200 (Jack 2026-09-22, 8707d5e):
    # the *ADS/*POS family events were not_ranked behind a full 150.
    # 200 -> 1000 (Jack 2026-10-01 "increase event cap to 1000"): the October
    # Carbon Arc programs opened 00:00 ET 10/1 into a full 200/200 book; 12
    # of their events (41 strikes: TGTCC, WMTCC, LULUCC, DKSCC, VELOPOS,
    # REDBULLPOS, MOUNTAINDEWPOS, ROGUEPOS, STREAMINGADS, SPORTSBOOKADS,
    # TEENCLOTHADS, NFLXAPP) sat not_ranked -- silently skipped, logged as
    # "gone" in selection_events. 1000 takes the cap out of play; the
    # collateral budget below is the breadth governor again (~$45k of $50k
    # in use at the change, ladder + inventory reserve). Launcher env change
    # => task-level restart (restart_imm.ps1 -Task), a python kill keeps the
    # stale env.
    # KXAAAGASW paused (Jack 2026-08-31 "pause KXAAAGASW": lifetime net
    # -$298, negative in every window; dailies + diesel stay live). The
    # entry was lost once on 9/1 when the pause sat uncommitted through a
    # main sync — it is committed now; prefix-matched, catches state
    # weeklies too. Open weekly positions ride to the 9/7 settlement.
    # KXDIESELW blocked (Jack 2026-10-06 "Block diesel weeklies"): since 9/06
    # -$311 settled/marked fill P&L vs $34 reward credits, every week net
    # negative (SEP07 week -$300 vs $28). Prefix-matched: the weekly only --
    # KXDIESELD dailies and the KXDIESELMAXY/MINY/YE annuals stay live. The
    # open OCT12 position (177 YES on $6.22-6.26) rides to settlement.
    # NQE STRIKE-SUFFIX BLOCK (Jack 2026-09-11 pm "implement the suffix
    # block"): the mention family's "Event does not qualify" leg is frozen
    # IN CODE by market-ticker suffix (incentive_mm.MARKET_BLOCK_SUFFIXES,
    # default NQE; env IMM_BLOCK_MARKET_SUFFIXES overrides, empty disables).
    # Not an IMM_BLOCKLIST entry: that list is series-PREFIX matched and
    # would need one entry per event. Word legs beside it are untouched.
    # Same freeze semantics: no orders, resting NQE quotes cancelled on the
    # next cycle, open NQE positions ride to settlement (SEP12 -10, SEP22
    # +45 at the time). Code-only change, so a python kill reloads it; the
    # env knob needs the task-level restart like every other env change.
    # SATURDAY x1.5 (Jack 2026-09-12 "Saturday multiplier of 1.5x, only on
    # long-dated families"): IMM_SAT_SIZE_MULT=1.5 scales every rung on the
    # ET Saturday calendar day for all series EXCEPT the dailies + temp
    # (code default IMM_SAT_MULT_EXCLUDE=KXAAAGAS,KXDIESEL,KXRAIN,KXTEMP).
    # From the 8/8-9/11 weekday-vs-weekend study: Saturday fills per resting
    # contract 0.20 vs 0.64 weekday at the same rent per contract and the
    # same loss per fill (net +1.17c vs +0.44c per resting contract-day,
    # +5.8c vs +0.7c per FILLED contract); Sunday is the worst day (net
    # -0.61c/ct-day) and gets nothing; the dailies fill at the same rate
    # every day and are excluded. Composes with the 3-7am x2 (Sat 3-7am =
    # x3 on the global ladder; TOTAL_SIZE_MULT_CAP still bounds hour x ref).
    # Env knob => task-level restart (restart_imm.ps1 -Task). Re-measured
    # every Monday 07:40 ET by "KL imm saturday-tracker"
    # (imm_saturday_tracker.py): rent per filled contract, turnover, loss
    # per fill by day type since 9/12 vs the baseline. 4 Saturdays of
    # evidence at deploy — a hypothesis under test.
    # QUIET HOURS 3-7 -> 0-9 ET, LONG-DATED ONLY (Jack 2026-09-12 "extend to
    # midnight to 10am ET for longdated. ensure future daily families are
    # excluded"): the post-temp hour study (8/8-9/11 weekdays, fills scored
    # to settlement) put the turnover cliff at the US open, not at 8am —
    # long-dated fills per resting contract-hour 0.010 (0-2), 0.005 (3-7 at
    # x2), 0.009 (8-9) vs 0.036+ from 10am; net 7.1c / 11.1c / 5.8c per
    # fill. The 8am jump in the overall numbers was the gas dailies (0.093
    # per contract-hour, 3.2c lost per fill at the AAA print) and rain
    # (11.8c), so dailies now take NO global window at all: incentive_mm
    # is_daily_series() = prefix floor (KXAAAGAS,KXDIESEL,KXRAIN,KXTEMP,
    # IMM_DAILY_PREFIXES) + a structural class refreshed from the live
    # program feed every universe refresh (dated tickers, >=2 live event
    # dates, p75 program window <= 30h; persisted to daily_series.json), so
    # future daily families are excluded without a launcher edit. Their own
    # per-series windows (16-1 / 19-1 halvings) still apply. Expected
    # +$30/weekday modelled from doubling 0-2 and 8-9 on the long-dated
    # book. Env knob => task-level restart.
    # IMM_FORCE_EVENTS EMPTIED (Jack 2026-09-27, ROI scan: "fix these"). The
    # 8/14 entries had outlived their reasons: KXEARNINGSMENTIONDKNG-26AUG07
    # settled 8/7 ("prune it on the next touch") and KXNCLH-26OCTPAX has had
    # no live program since at least 9/20 -- both dead text. The force on
    # KXFSLR-26OCTMWSOLD (added so the $2/day re-entry rate bar would not
    # shut out sibling strikes of an event held only as orphaned inventory)
    # also switched off the hopeless exit, so 11 selected strikes projecting
    # under the $1.00 cliff for the period ending 9/28 03:02Z kept quoting
    # for zero payout -- four of them (4800/5000/5100/5200) at $0.02-0.06.
    # Without the force they face the ordinary rules: near-cliff holds 4100/
    # 4200 ($0.92 projected) to completion, 4500/4600 are over $1, the rest
    # leave after the 30-minute clock (positions ride). The rate bar only
    # binds an event with no quoting member left, which is the right answer
    # for strikes earning ~$0.04-0.17/day. Env knob => task-level restart.
    # EVERY monthly rain city OFF the blocklist (Jack 2026-10-01: "quote these
    # monthly rain markets, with an algorithm like how you quote the dailies
    # KXRAINCHIM-26OCT, KXRAINAUSM-26OCT", then "yes add all the cities"):
    # they quote only through the code's RAIN_MONTHLY_* gate (fail closed,
    # out while it rains at the station, cutoff 22:00 ET the day before the
    # month's last day). Takes effect on a task-level restart
    # (restart_imm.ps1 -Task).
    # MONDAY 10/5 STEP, SCHEDULED (Jack 2026-10-02: "make both changes for
    # monday"): from 00:00 ET 2026-10-05 the quiet hours become 0-8 ET x3
    # (hour 9 back to x1) and the earnings family x2 (was x1.5). The _NEXT /
    # _FROM pairs switch on the clock inside the bot, so Monday needs no
    # restart; IMM_HOUR_SIZE_MULT=0-9:2.0 stays in force until then. Weekdays
    # 9/15-10/1, long-dated ex-ladders, rent minus 24h mark-out per 1k
    # resting contract-hours: 0-8 ET at x2 +23c (positive 11 of 13 days),
    # 10-23 ET at x1 +17c, hour 9 at x2 -25c (worst mark-out of the night,
    # mostly KXRT and econ). Composes with Saturday x2: Saturday 0-8 ET runs
    # x6 from 10/10. Earnings: +$81/day net, positive 13 of 14 days, net per
    # contract-hour up since the x1.5. Revert either by deleting its pair +
    # restart_imm.ps1 -Task. imm_saturday_tracker reads the window per day.
    # CAPACITY CAPS DOUBLED SO THEY STOP BINDING (Jack 2026-10-03: "Double collateral
    # budget, slot caps, resting order cap, and candidate book cap. I don't
    # want the caps to trip"). The 7:00 email's new risk-controls table had
    # these binding or close over the 24h to 09:40 ET:
    # - COLLATERAL_BUDGET 100000 -> 300000, not 200000 (Jack picked $300k).
    #   Sticky members alone reserved ~$224k at the Saturday-night x4, so
    #   $200k would still have refused every newcomer (79 markets, ~$209/day
    #   modelled). Still a modelled reservation, not cash (~$7.6k cash,
    #   ~$28k account value). Note the hour/Saturday multipliers inflate
    #   the reservation: from 10/10 Saturday 0-8 ET runs x6, which can push
    #   it past $300k on those nights, so the budget may bind there again.
    #   300000 -> 315000 (Jack 2026-11-07: "Raise to $315k"). At 13:11Z
    #   11/07 the budget was full and 88 markets (~$158/day modelled, ~$14.7k
    #   reservation) waited on it, including the 11 Super Bowl halftime
    #   markets just allowlisted (KXSBSETLISTS / KXFIRSTSUPERBOWLSONG).
    #   Default-shard cash was $14,850. That raise admitted NOTHING: sticky
    #   members are seeded first, and their reservation + the inventory
    #   reserve had been ~$630-650k since 05:21Z 11/07 (~$80-165k before),
    #   ~84% of it the PVD wave markets. 315000 -> 1000000 (Jack 2026-11-07:
    #   "raise to $1M"). The reservation is modelled, not cash ($19.2k cash).
    #   1000000 -> 3000000 (Jack 2026-11-14: "Raise budget from $1M to $3M, make
    #   sure don't lose quoting time"). 13:00Z 11/14 the sticky reservation was
    #   ~$1.11M (FX + metals wave $465k, crypto *EVENT wave $120k, rest $530k)
    #   + $98k inventory reserve, so 150 markets (~$490/day modelled, ~$30k of
    #   reservation) were refused 'budget'. Cash: ~$11k across the shards.
    # - MAX_TOTAL_RESTING 4000 -> 8000: peaked at 3,743 (94%). Untested
    #   above 4,000 resting on Kalshi.
    # - MAX_TOTAL_RESTING 8000 -> 12000 (Jack 2026-11-13: "yes, but make sure
    #   restarts dont cancel everything"): 7,128 of 8,000 after the FX + metals
    #   wave's first 807 markets; at the cap the bot defers EVERY new placement.
    # - MAX_CANDIDATE_BOOKS 5000 -> 10000 (was the code default): peaked at
    #   4,647. More books read per refresh only once the universe grows.
    # - Slot caps were doubled the same afternoon, then REVERTED (Jack
    #   2026-10-03: "revert Open-scan slots, finecon slots, per-event strike
    #   caps"): open scan back to 60 slots / 3 per event, finecon 25 / 3,
    #   per-event strike caps back to the code spec (IMM_EVENT_TOP_N_MULT
    #   unset = 1). Strikes admitted past 3 per event are trimmed back by the
    #   lifetime ledger (earliest 3 keep their slots, positions ride); scan
    #   and finecon members admitted above the cap ride to completion and
    #   nothing new enters until attrition brings the tier under it.
    # - NOT changed: IMM_MAX_PLACEMENTS_PER_CYCLE stays 1000 (Jack: leave
    #   it). Placements are paced at 12/s for the shared API budget, so a
    #   bigger book defers more placements a cycle instead.
    # - IMM_MAX_PLACEMENTS_PER_CYCLE 1000 -> 1500 (Jack 2026-11-14: "Yes, 1,500",
    #   after "any danger to raising the 1k cap then?"): ~7,000 resting renewed
    #   every 25 min need ~1,000 placements a ~3.6-min cycle on their own, so the
    #   cap was full in steady state (3,911 deferred 02:45Z 11/14 after the FX +
    #   metals wave). Writes stay paced at IMM_PLACE_RATE_PER_SEC (24/s, 240 of
    #   the account's 300 tokens/s); a backlogged cycle runs ~20 s longer. The
    #   amend loop takes the same cap (1,500 amends a cycle).
    # Env change => task-level restart (restart_imm.ps1 -Task).
    # DAILY LOSS HALT 7000 -> 8000 (Jack 2026-11-09 ~02:05Z: "raise P&L to -$8k."),
    # with P&L today at -$6,133 of -$7,000 (real -$322; held positions marked from
    # other people's orders and trades since 0393404) while account value stood
    # $6.0k above its anchor.
    # DAILY LOSS HALT 6000 -> 7000 (Jack 2026-11-08 ~23:12Z: "Raise to $7k", answering
    # "Raise the daily-loss halt before marks trip it?"), with P&L today at -$5,944 of
    # -$6,000 (real -$7, marked -$10.6k on the held wave positions' wide books) while
    # account value stood $6.4k above its anchor.
    # DAILY LOSS HALT 5000 -> 6000 (Jack 2026-11-08 ~15:25Z: "increase PnL halt to
    # $6k"), with P&L today at -$3,560 of -$5,000 (real +$0, marked -$10,746 on
    # the held wave positions' wide books) while the held wave markets unwind
    # at breakeven or better (50b052f, e8f18b4). The day's carry counts against it.
    # NET HALT OFF, 2000 -> 0 (Jack 2026-11-08 ~14:50Z: "turn off the net P&L halter, make sure IMM
    # starts quoting again"). Its first trip, 14:34:42Z, came on wide-book marks with
    # no fills (KXHOUSERACE-AR03-28-D alone ~-$700) while Kalshi's account value was
    # up on the day. The $5,000 daily-loss halt stays. 0 = off (the code default too).
    # NET HALT 2000 (Jack 2026-11-08: "What I really care about isn't the loss
    # on the portfolio purely, it's the relative loss vs rewards gained. Can you
    # set a threshold on that?" -> "net below -$2k"): P&L today + est rewards
    # today (the lower of raw and paid basis) <= -$2,000 cancels everything
    # until the 5am-CT roll, like the loss halt, which stays at $5,000 as the
    # backstop. At the change (14:20Z 11/08): P&L today -$1,499, est rewards
    # ~$28 (unwind-only except the waves), net about -$1,470.
    # Env change => task-level restart (restart_imm.ps1 -Task).
    # DAILY LOSS HALT 4000 -> 5000 (Jack 2026-11-08 ~05:20Z: "Raise to 5k$"), with
    # P&L today at -$3,307 of -$4,000 and wide-book marks swinging it by
    # hundreds of dollars in 5 min (AR03-D's mark 29.5 -> 15c: -$677) while the
    # bot runs unwind-only except the waves. The day's carry counts against it.
    # DAILY LOSS HALT 2000 -> 4000 (Jack 2026-11-08: "Increase the 2k$ halt to
    # 4k$"). It tripped at 02:54:59Z 11/08 on P&L today -$2,003 (the 2028
    # wave's follow-the-book pick-offs, ~-$2k) and cancelled 5,573 orders; the
    # restart cleared only halted_until, so the -$2,003 carry counts against
    # the new $4,000 for the rest of the roll-day.
    # DAILY LOSS HALT 1200 -> 2000 (Jack 2026-10-03 "Increase daily halt to
    # $2000"; was the code default since 7/21). Halts everything until the
    # 5am-CT roll at IMM P&L today (realized + marked) <= -$2,000. At the
    # change: -$826 today, 69% of the old limit. imm_dashboard reads this
    # var from here (its fallback is 1200), so set it here, not in code.
    # OPEN SCAN OFF (Jack 2026-10-03: "yes do 1 - 4 but also keep Jobs,
    # travel and energy and any other markets that are near-breakeven"):
    # IMM_SCAN_TOP_N=0. Over 9/06-10/03 the scan-only series netted +$234
    # (rewards at the paid rate + trading marked to market): the 83 that
    # moved to the normal book the same day as open-scan graduates
    # (incentive_mm SCAN_GRADUATE_SERIES) made +$501, the other 46 lost $267.
    # Members leave at the next refresh (quotes cancelled, positions ride).
    # WEBSOCKET BOOKS -- ON (Jack 2026-10-04: "turn on the websocket books
    # now"). The quote loop reads each managed book from the kalshi_ws.py
    # feed whenever the feed trusts it, and from REST otherwise.
    # REST AUDIT: 1 read in 20 is also read from REST and traded on. Too many
    # mismatches trip every read back to REST, reconnect the feed and email
    # ALERT ws_audit; it re-arms after 15 min clean.
    # WHY: on 10/4 a plain cycle spent ~60 of its ~137s on REST book reads.
    # Shadow from 10/4 17:51Z: 99.7-100% of books equal to REST, 0 gaps.
    # Status latency.ws (books_used, rest_fallback, audit) and latency.cycle
    # (reads_s) show it working.
    # STILL OFF: IMM_WS_FAST=1 (fast stale-quote cancels; the check runs dry).
    # BACK OUT: IMM_WS=shadow (or off) here, then restart_imm.ps1 -Task.
    # EVENT SWEEP BREAKER -- ON (Jack 2026-10-04: "do Whole event, both sides,
    # 2 min. but monitor to make sure it's effective and net positive").
    # Trigger: one of our maker orders filled for all that was left of it.
    # Then every quote we have in that event (every market, both sides) is
    # pulled for IMM_SWEEP_HOLD_SECS=600 (120 until 2026-11-01).
    # Backtest 9/6-10/4 for 120: +$21/day at 5m mark-outs and +$30 at
    # 30m, net of ~$4/day of reward.
    # TEN MINUTES (Jack 2026-11-01: "Yes, 10 minutes", on "Move the breaker
    # hold to 10 minutes, with rain kept at 2?"): a replay of the 2,190 live
    # trips 10/18-11/01 put 10 min at +$6.8/day (30m mark-outs) and
    # +$17.7/day (4h) over 2 min, rain kept at 2 min (incentive_mm
    # SWEEP_HOLD_BY_PREFIX, default KXRAIN:120); 15 min and up lose at 30m.
    # Env change: needs restart_imm.ps1 -Task.
    # IMM_SWEEP_HOLDOUT=0 (Jack 2026-10-11: "drop the holdout to 0"): every
    # trip pulls; no dry control trips any more. Until then a random share
    # stayed a DRY CONTROL (20% from 10/4, 5% from 10/10 02:09Z) so
    # ws_stale_score.py could net the live trips against them. Final read
    # 10/4-10/10 (1,361 live / 323 control trips, 51 with fills): net
    # +$66/day (5m) and +$79 (30m), 90% CI +$19..+$128 at 5m; lumpy (top 2
    # trips 60%), +$38/+$47 without the biggest. With no control the scorer
    # can no longer net new trips; set a small holdout again to re-measure.
    # BACK OUT: IMM_SWEEP_BREAKER=dry here, then restart_imm.ps1 -Task.
    # TAPE TRIGGER LIVE A/B -- ON (Jack 2026-11-02: "Switch it on", after
    # "Build it" and "daily email update sharing daily impact and
    # cumulative"). IMM_TAPE_TRIGGER=ab: a taker of 100+ contracts in one
    # burst on Kalshi's public tape opens a window on its event, and a hash
    # of the event and the print sends half the windows to PAUSE (every
    # quote we have there pulled and held 60s through the sweep breaker's
    # hold, so it needs IMM_SWEEP_BREAKER=on) and half to CONTROL (logged
    # only). Pre-registered: run-logs\incentive-mm\tape_replay_long\
    # PREREGISTRATION_LIVE_AB.md (21 days; STOP at -$150 at 4h). Scored by
    # imm_tape_ab_report.py, emailed daily 08:10 ET ("KL imm tape-ab").
    # BACK OUT: drop IMM_TAPE_TRIGGER=ab here (the code default is dry),
    # then restart_imm.ps1 -Task.
    # EVERY WINDOW PAUSES (Jack 2026-11-06: "go fully live", on day 5 of the
    # 21, after "Oct showed these results too right?"): IMM_TAPE_AB_FRAC=1
    # sends every window to PAUSE, so there are no controls and the A/B stops
    # measuring. Through 11/06: +$38/day at 4h if every window paused (90%
    # day-range +$5..+$74), 5m +$10 (-$10..+$33); the October replay +$45
    # (+$18..+$74), September +$5. BACK TO THE A/B: IMM_TAPE_AB_FRAC=0.5
    # (the code default) here, then restart_imm.ps1 -Task.
    # WEBSOCKET CANDIDATE BOOKS -- ON (Jack 2026-10-09: "set
    # IMM_WS_CANDIDATES=on to minimize time that isnt quoting"). The universe
    # refresh reads each candidate's book (~2,600) from the kalshi_ws.py feed
    # when it is trustworthy, REST otherwise; 1 read in 20 is also read from
    # REST and used, feeding the same audit as the managed books (a trip
    # sends every read back to REST). WHY: each refresh read them all over
    # REST, ~150-190s with no order written, every ~10 min (~25% of the day).
    # Shadow 10/9 13:30-20:00Z: 2,593/2,595 exact vs REST, 0 gaps/errors.
    # BACK OUT: IMM_WS_CANDIDATES=shadow (or off) here, then
    # restart_imm.ps1 -Task.
    # NARROW FAST CANCEL -- DRY (same day). IMM_WS_FAST_MIN_GAP_C=10 only
    # logs the episodes a fast cancel gated at 10c would act on (`narrow`
    # lines in ws_stale, scored by ws_stale_score.py); IMM_WS_FAST is still
    # off, so nothing is cancelled. Before any live flip, exempt families
    # that lead thin books by design (Carbon Arc: 2,991 of 4,349 gated
    # episodes on 10/4-10/8, 0 hits).
    # EARNINGS x3 (Jack 2026-10-11: "increase it to 3x"): IMM_EARNINGS_SIZE_MULT_NEXT
    # 2.0 -> 3.0, FROM 2026-10-05 -> 2026-10-11 so the startup line reads true.
    # Env change: needs restart_imm.ps1 -Task.
    # CARBON ARC BREAKEVEN UNWINDS OFF (Jack 2026-11-25: "turn breakeven
    # undwinds off", after "going forward, should i seek to unwind though or
    # not?"). IMM_CA_UNWIND=0 (821aeda: a selected market's reducing side
    # carrying the whole position at breakeven or better, past the late-month
    # cut and the fair gate's cap) and IMM_CA_FAMILY_UNWIND=0 (ac8de9c: the
    # point-of-sale / app families' held markets unwinding at cost or better;
    # those markets go unmanaged, so their resting unwinds are cancelled as
    # strays and the positions ride to the print). Scored against the settled
    # Sep + Oct prints, reducing fills at cost or better lost 13.5c/ct against
    # holding (-$227 on 1,679 ct, 95% range -$382..-$63); closes at a loss
    # were about even (+1c/ct). The normal two-sided quotes still trade both
    # sides as before. Cost: the near-$1-floor credit the unwind side earned.
    # BACK OUT: drop both here, then restart_imm.ps1 -Task.
    # NATIONAL NOMINEE FLOOR SLACK (Jack 2026-11-25: "on the national nominee floor,
    # there should be some wiggle room of 1-2c", then "1.5c + re-judge everything").
    # IMM_NATNOM_FLOOR_ADJ_C=-1.5: our state-primary YES ask rests at least the national
    # nomination YES bid - 1.5c (was the bid itself, 11/16). The bot's rungs on these books
    # are whole cents, and the clamp rounds an ask away from the taker, so a 23c national
    # bid floors the ask at 22c (1c in practice; a 0.1c-grid rung would rest 21.5c). On
    # 11/25's books that frees 10 of the 44 floored asks (6 Rubio, 3 Vance, 1 DeSantis);
    # 23 Rubio states sit 2c under the national bid and stay held. The 11/16 sweep (national
    # DeSantis bid 15c, our state asks taken at 13c) stays shut: the floor is 14c.
    # BACK OUT: drop it here, then restart_imm.ps1 -Task.
    # NIGHT FAMILY ADDS (Jack 2026-11-27: "add the passing ones to tonight", after "be more
    # permissive when evaluating. ok for night makers to still lose as long as rewards are
    # better, books are quiet"). 17 unenrolled series join the MLB next team nights family
    # (IMM_ASTEST_MLB_SERIES): quoted 00:00-07:00 ET only at x3 (150 a market, 450 an event),
    # under its $100/day family loss halt (budget ASTEST:MLB, shared), 15-min event pause,
    # burst breaker and stop file (run-logs\incentive-mm\astest_mlb_stop.txt), to its
    # 12/03 05:00Z end. Each passed a 45-day tape test of the 00-07 ET block: modelled night
    # rewards beat the trading at the bot's measured fill share, quiet night books, a program
    # live tonight (run-logs\incentive-mm\report_tools\night_tape_2026-11-27).
    # BACK OUT: drop the IMM_ASTEST_MLB_SERIES entry here, then restart_imm.ps1 -Task.
    # KXTRUMPADMINLEAVE NIGHTS (Jack 2026-11-28: "do 3,4,5", the review's idea R-261127-09):
    # the administration-departure market joins the same nights family. Its $600/day pool is
    # passed on all day (its makers lose 5.4c/ct over 308.5k contracts), but its 00-07 ET
    # block is quiet on the 45-day tape: worst mark-out +0.28c over 3 events, 15c+ jumps 0.13
    # per 1k market-hours against 1.49 the rest of the day. Same x3, halt, pause, stop file
    # and 12/03 05:00Z end as the family (its program runs to 12/05).
    # BACK OUT: drop KXTRUMPADMINLEAVE from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task.
    # CORE CPI RE-OPENED (Jack 2026-11-28: "do 3,4,5", the review's idea R-261127-08; he had
    # stopped it 2026-11-11, 4a2d4eb): IMM_CPI_PILOT_UNTIL moves the pilot's end from 11/11 to
    # 2099, so KXCPICOREYOY (CPI_PILOT_FAMILIES) quotes again under the pilot's own guards: the
    # weekday 08:25-11:05 ET blackout, out 7 days before each release, normal size. Headline
    # CPI stays blocked by .*CPI.*. The pilot's 52 days netted +$157 measured (about $3/day).
    # A far date rather than the code's "" (= no end): cmd's 'set NAME=' with nothing after
    # it removes the variable, so "" never reaches Python and the 11/11 default would stand.
    # BACK OUT: drop the IMM_CPI_PILOT_UNTIL entry here, then restart_imm.ps1 -Task.
    # KXPNPDIR NIGHTS (Jack 2026-11-29: "do these", the review's idea R-261128-08): P vs NP
    # before 2028, 3 markets, ~$150/day of pool, never quoted (not enrolled). Its 00-07 ET
    # block is the scan's cleanest pass: modelled +$5.50 a window, worst mark-out -0.47c, no
    # 15c+ jumps in the window against 17.9 per 1k market-hours the rest of the day. One
    # event (THIN): a pilot to learn. Family membership alone admits it (astest_new_series),
    # so it is NOT on extra_allow_series.json and never quotes outside the window. Same x3
    # (150 a market, 450 the event), $100/day family halt, fill pause, burst breaker, stop
    # file and 12/03 05:00Z end as the family: 3 nights (11/30, 12/01, 12/02 00-07 ET); its
    # program runs to 12/13. End it on any night worse than -$15.
    # BACK OUT: drop KXPNPDIR from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task.
    # MONTHLY RAIN HELD AT x2 (Jack 2026-11-30: "do 1/2/4", the review's R-261128-03, corrected):
    # x15 since 11/27 bought one paying day and left 12,274 December contracts short, and the
    # rain fair is unconditioned on a strong El Nino. IMM_RAIN_MONTHLY_SIZE_MULT=2 AND
    # IMM_RAIN_MONTHLY_FLOOR_BOOST_MAX=2: the floor boost (x30) lifts every strike under the $1
    # floor back up, and at x2 nearly all of them are, so the size alone would not hold. The
    # 2,000-contract filled-net event cap and the rain group cap stay. Held until the fair
    # accounts for El Nino or December settles (12/31).
    # x4 SINCE 2026-12-27 (Jack: "Rain in X market, or snow in X market should quote at 80 so
    # 4x base size", then "Don't wait until December settles"): both entries are 4, 80 a side at
    # every hour (the code took the monthlies off the KXRAIN 19-01 ET halving the same day,
    # RAIN_MONTHLY_EVENING_HALF). The fair is still not conditioned on El Nino. The boost cap
    # moves with the size, so it still lifts nothing past x4. The 10c rule below, the 2,000
    # event cap and the rain group cap ($1,000 on a 20c move) stay.
    # BACK OUT: both entries to 2 for the hold (dropped, they are x15 and x30), then
    # restart_imm.ps1 -Task.
    # MONTHLY RAIN OUT WHERE THE BID IS 10c OVER OUR FAIR (Jack 2026-12-26: "1,2,3", item 1):
    # IMM_RAIN_MONTHLY_TOL_CENTS=10 and IMM_RAIN_MONTHLY_ONE_SIDE=0 park both sides of a strike
    # whose bid is over fair + 10c, in place of the code's 20c (Jack 11/27) and its sell-only
    # past that (Jack 10/29). An offer under fair - 10c parks both sides too, 20c until now.
    # December's rain settled wet: asks sold at a bid 10c+ over the fair lost 38c a contract,
    # 9c under it (one month, one wet outcome). Before January's programs, 12/27 01:00 ET.
    # BACK OUT: drop both entries here, then restart_imm.ps1 -Task.
    # NIGHTS PILOT TO 12/31 (Jack 2026-11-30: "do 1/2/4", the review's idea R-261129-08):
    # IMM_ASTEST_MLB_UNTIL moves the family's end from the code's 12/03 05:00Z. KXMLBNEXTTEAM's
    # own programs close 12/03 04:59Z, so this keeps the other members quoting their 00-07 ET
    # nights (KXPNPDIR's program runs to 12/13): same x3, $100/day halt, fill pause, burst
    # breaker and stop file; a member still ends on any night worse than -$15.
    # TO 1/31 (Jack 2026-12-26: "Yes to all", review R-261225-02): the end moves to 2/01 05:00Z,
    # last night 1/31. The halt, fill pause, stop file and a member's own bar stay as they are.
    # BACK OUT: set IMM_ASTEST_MLB_UNTIL back to 2026-12-31T05:00:00+00:00 (dropping the entry
    # is the code's 12/03: off at once), then restart_imm.ps1 -Task.
    # NIGHTS PILOT x4 (Jack 2026-12-01: "4x instead of 3x on the overnight bot pilot since it's
    # working"): its first four nights netted +$16.58, +$18.88, +$20.30, +$10.08 (+$78 since
    # 11/27; rewards modelled, trading -$15 together). IMM_ASTEST_MLB_SIZE_MULT=4 scales the
    # family's caps with it: 200 a market, 600 an event, the burst breaker at 400; the $100/night
    # family loss halt, fill pause, stop file and a member's end on any night worse than -$15
    # stay as they were.
    # BACK OUT: drop the IMM_ASTEST_MLB_SIZE_MULT entry here (the code's x3), then restart_imm.ps1 -Task.
    # NIGHTS PILOT x6 (Jack 2026-12-06: "step up to 6"): night window only, 10 nights to 12/06:
    # rewards $192 modelled (Kalshi paid 0.99x of the model on the periods that closed), trading on
    # the 44 night fills +$39.50 settled. The bot held a median 7% of each night pool at x4, so x6
    # models +44% rewards. IMM_ASTEST_MLB_SIZE_MULT=6 scales the caps: 300 a market, 900 an event,
    # the burst breaker at 600; the $100/night family loss halt, fill pause, stop file and a
    # member's end on any night worse than -$15 are unchanged.
    # BACK OUT: set the entry back to 4 (or drop it for the code's x3), then restart_imm.ps1 -Task.
    # KXLUTNICKOUT NIGHTS (Jack 2026-12-01: "do 2,3,4", the review's idea R-261130-08): the
    # Commerce Secretary departure market joins the same nights family. The bot passes on it
    # all day ($257/day pool, never quoted): the answer breaks as news with no public drip, so
    # insiders price it first. Its 00-07 ET block is the quietest the scan tested: no 15c+
    # jumps in the window against 3.41 per 1k market-hours the rest of the day; modelled
    # +$2.56 a window at x1, worst mark-out -1.07c, one event (THIN): a pilot to learn. Family
    # membership alone admits it (astest_new_series), so it is NOT on extra_allow_series.json
    # and never quotes outside the window. Same x4 (200 a market, 600 an event), $100/night
    # family halt, fill pause, burst breaker, stop file and 12/31 end as the family; end it on
    # any night worse than -$15.
    # BACK OUT: drop KXLUTNICKOUT from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task.
    # KXPERFORMROLE007 NIGHTS (Jack 2026-12-06: "do R-261124-18, R-261205-07, R-261205-10 (what
    # is it changing?), R-261205-12", the review's idea R-261205-12): the casting markets for
    # the next James Bond film (6 events). The bot passes on them all day ($1,114/day pool,
    # never quoted): a casting breaks as an announcement, and insiders know first. Its 00-07 ET
    # block is the only quiet one on the tape: no 15c+ jumps in the window against 0.29 per 1k
    # market-hours the rest of the day (17-24 ET is 0.52 against 0.07, so not the evening);
    # modelled +$4.08 a window at x1, worst mark-out -0.88c over 5 events. Family membership
    # alone admits it (astest_new_series), so it is NOT on extra_allow_series.json and never
    # quotes outside the window. Same x4 (200 a market, 600 an event), $100/night family halt,
    # fill pause, burst breaker, stop file and 12/31 end as the family; end it on any night
    # worse than -$15. Its programs end 12/08 05:00Z (32 of 39) and 12/10 05:00Z (7, about
    # $200/day): three nights, 12/07 with all 39, then 12/08 and 12/09 with the 7.
    # BACK OUT: drop KXPERFORMROLE007 from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task.
    # NIGHT FAMILY OPEN + 7 NIGHT ADDS (Jack 2026-12-06: "step up to 6. evaluate markets only
    # based on their night time behaviors, be open to all markets even if they're normally
    # blocked given nighttime is different"). The bot side is NIGHT_OPEN in incentive_mm.py: a
    # live member stands outside every day block (blocklist cuts, company-KPI, Carbon Arc family,
    # name patterns, ended pilots, FREEZE_SERIES); another bot's book, a strike leg that pays
    # nothing and ENS skips stay blocked; a member keeps its own blackout inside the window
    # (NIGHT_INNER_BLACKOUT). Added on the 12/05 ideas scan's 00-07 ET blocks (modelled net a
    # night at x1 on the public tape; our own night fills where we have any):
    #   KXYTVIEWSHIGH       +$34.87 (286 markets, 14 events; out by day on the live-source rule)
    #   KXORCLREV +$5.77, KXADBEEPS +$4.61, KXAVGOEPS +$3.18 (company-KPI block; we never filled)
    #   KXAAAGASMAXM        +$5.11 (cut 10/03 on its all-day record, -19.4c/ct by day; our 4 night
    #                       fills -$3.48). It keeps its AAA print blackout, 03:05-04:00 ET.
    #   KXSURFCOMPETITION +$2.39, KXOAIPERSONALAGENT +$2.39 (never quoted; one or two events, THIN)
    # Not added: the Carbon Arc *POS series. Our own night fills on them lost about -13c/ct.
    # Same x6 caps (300 a market, 900 an event), $100/night family halt, fill pause, burst breaker,
    # stop file, 12/31 end and -$15 member end as the family.
    # BACK OUT: drop a series from IMM_ASTEST_MLB_SERIES, or add "set IMM_NIGHT_OPEN=0&&" to
    # $ProbeEnv to put every day block back on every member; then restart_imm.ps1 -Task.
    # COLLEGE-FOOTBALL COACHING CHANGES AT NIGHT (Jack 2026-12-07: "yes to all of these asks",
    # the review's idea R-261206-15): KXNCAAFCOACHOUT joins, 00-07 ET only. ESPN settles it, so
    # it is out by day on the live-source rule; its night tape moved 15c+ 0 times per 1k
    # market-hours (1.87 by day). One event, 34 markets, a $486/day pool to 12/14 05:00Z: THIN,
    # a pilot to learn. Same caps (300 a market, 900 the event), $100/night family halt and
    # stop file; its own bar: end it on any night worse than -$15.
    # BACK OUT: drop KXNCAAFCOACHOUT from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task.
    # NEXT-COACH AND OPENAI-RELEASE MARKETS AT NIGHT (Jack 2026-12-08: "Smaller asks, with my take
    # ^follw your recommendations", the review's ideas R-261207-12 and R-261207-13), 00-07 ET only:
    #   KXNCAAFNEXTCOACH  the other half of the coaching-change family (KXNCAAFCOACHOUT above). ESPN
    #                     settles it, so it is out by day on the live-source rule. Its info-risk
    #                     verdict is "hold" (a pick for a post); night members stand outside that, as
    #                     KXNCAAFCOACHOUT's first night (12/08, 23 of 34 markets quoted) showed. The
    #                     12/07 ideas scan's 00-07 ET block: q 0.0 on 6 events, mark-outs favourable,
    #                     1.64 jumps per 1k market-hours inside the window against 5.75 outside.
    #   KXGPT             OpenAI model-release dates ("Will OpenAI release ... before ...?"): never
    #                     quoted, no stop in the bot or its history, info-risk verdict open. Its
    #                     00-07 ET block: q 0.0 on 4 events, mark-outs favourable, 0.43 jumps per 1k
    #                     market-hours inside against 2.01 outside (releases land in business hours).
    # Same caps (300 a market, 900 the event), $100/night family halt, stop file and 12/31 end; each
    # one's own bar: end it on any night worse than -$15.
    # BACK OUT: drop the series from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task.
    # KXHORMUZMAX AND KXYTVIEWSHIGH LEAVE THE NIGHTS FAMILY (Jack 2026-12-08: "Yes, take both out",
    # each past its own bar, end it on any night worse than -$15), marks as of 12/08 ~15:00 ET:
    #   KXHORMUZMAX    the 12/07 night -$37.05 at midnight marks: sold 120 KXHORMUZMAX-26DEC13-DEC07
    #                  at 17c at 03:09 ET, 54/55 now. Since 11/28: rewards $8.03 (modelled), trading
    #                  -$13.10, net -$5.07; $0.73 a night of rewards against the go-live model's $9.67.
    #   KXYTVIEWSHIGH  the 12/08 night -$51.29 at the last trade (-$27 at the book's mids): sold 120
    #                  BAD27JAN-32.5M at 74c and 150 -34.5M at 64c to large overnight YES buyers, last
    #                  94c on 4 lots (books 80/97 and 69/96). Its 2 nights: rewards $33.12, trading
    #                  -$73.80. The 10/01 YouTube study's verdict on this series was don't quote: a
    #                  chart day already over is pure information, posted ~30h later.
    # Out of the family their day blocks are back (NIGHT_OPEN only opens a live member): neither was
    # a candidate before it joined. Open positions ride to settlement as before.
    # BACK IN: add the series to IMM_ASTEST_MLB_SERIES again, then restart_imm.ps1 -Task.
    # KXNCAAFNEXTCOACH LEAVES THE NIGHTS FAMILY (Jack 2026-12-10: "do 2 and 3", the review's
    # R-261209-01): past its own bar on its first full night, -$32.03 on 12/09 at the review's marks.
    # Our fills: sold 120 KXNCAAFNEXTCOACH-MICH26-JDIC YES at 34c at 00:48 ET 12/09 and bought them
    # back at 64c at 02:28 ET 12/10, -$36 on the round trip. A coaching hire is a pick, and its news
    # kept no hours. Open positions ride to settlement (12/10 07:00 ET: short 120 JDIC from 66c,
    # short 150 KDEB from 10c). KXNCAAFCOACHOUT stays (+$4.91 over 3 days).
    # BACK IN: add KXNCAAFNEXTCOACH to IMM_ASTEST_MLB_SERIES again, then restart_imm.ps1 -Task.
    # KXCBDECISIONBRAZIL JOINS THE NIGHTS FAMILY (Jack 2026-12-10: "do night ideas", the review's
    # R-261209-10), 00-07 ET only, at the family's x6, for its program's last nights (to 12/13 00:00
    # ET): the January Copom decision, KXCBDECISIONBRAZIL-27JAN27, announced about 16:30 ET 1/27.
    # The 12/09 ideas scan's 00-07 ET block: q 0.0 on 3 events, worst mark-out +3.31c, settled
    # +4.91c, 0 jumps per 1k market-hours inside the window against 1.16 outside; +$7.24 a window
    # modelled. Its 07-12 and 12-17 ET blocks were vetoed for our own all-day pick-off (12/09 15:40
    # ET, bought 15 JAN27-HOLD at 75c before the December decision). It WAS quoted by day at x1
    # (selected every hour 12/08-12/09, +$2.72 over 3 days all day); as a member it quotes only
    # 00-07 ET. Info-risk verdict open. Same caps (300 a market, 900 the event), $100/night family
    # halt, stop file and 12/31 end; its own bar: end it on any night worse than -$15.
    # BACK OUT: drop KXCBDECISIONBRAZIL from IMM_ASTEST_MLB_SERIES (its day quoting at x1 comes
    # back), then restart_imm.ps1 -Task.
    # KXHEADLINE JOINS THE NIGHTS FAMILY (Jack 2026-12-11: "do night ideas", the review's
    # R-261210-15), 00-07 ET only, at the family's x6: "who will headline <festival>" (e.g. the
    # 2027 Minnesota Yacht Club Festival). The 12/10 ideas scan's 00-07 ET block: +$16.05 a window
    # modelled (rewards $13.83 floor-checked, tape trading +$2.22), 4 events, worst mark-out +16.02c
    # (in our favour), 0.06 jumps per 1k market-hours inside the window against 0.07 outside, q 0.0;
    # our one earlier night read +$11.65. It re-lists: 34 programs in 90 days, paid on 100% of days,
    # ~$1,226/day of listed pool over the next 90. Never quoted by day: the scan's all-day call is
    # PASS (someone announces a headliner, insiders know first). Info-risk verdict open (scheduled),
    # so not a one-person hold. CONTRARY EVIDENCE, kept on purpose: the 11/25 overnight tape study
    # (45 days to 11/25) found headliner/venue reveals peak 01-03 ET and KXHEADLINE makers losing
    # at every hour (-15c/ct to date at night, -11c by day). The pilot's own bar decides: end it on
    # any night worse than -$15. Same caps (300 a market, 900 an event), $100/night family halt,
    # burst breaker, tape trigger, safe-join, stop file and 12/31 end.
    # KXAAAGASMINM JOINS THE NIGHTS FAMILY (Jack 2026-12-11: "do night ideas", the review's
    # R-261210-16), 00-07 ET only, at x6, beside its twin KXAAAGASMAXM (a member since 12/06,
    # +$1.50 a night of rewards, 0 fills over 4 nights). This re-opens Jack's 11/16 "turn off gas
    # and diesel markets from IMM" (_CUT_AAA_SERIES) for the night window only, as NIGHT_OPEN did
    # for MAXM. The 12/10 scan's 00-07 ET block: +$6.29 a window modelled (rewards $10.29, tape
    # trading -$4.00), 3 events, worst mark-out -1.72c, q 0.0. Both settle on the 3:20 AM ET AAA
    # print; its own 03:05-04:00 ET print blackout (IMM_AAA_PRINT_SERIES) is kept inside the
    # window (NIGHT_INNER_BLACKOUT). Its own bar: end it on any night worse than -$15.
    # BACK OUT (either): drop it from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task. (The stop
    # file run-logs/incentive-mm/astest_mlb_stop.txt takes the WHOLE night family out, every member,
    # with no restart: it is not a per-series switch.)
    # KXRIVNA JOINS THE NIGHTS FAMILY (Jack 2026-12-15: "yes", to the review's R-261214-07, "Add
    # KXRIVNA to the night family for its last 5 nights?"), 00-07 ET only, at the family's x6:
    # Rivian's annual delivery ladders (the 2028 events). All day it stays out: 2 programs in 90
    # days, paid on 3% of days, about $4/day net at x1, and the company-KPI class block holds it.
    # Its night block was the 12/14 board's best clean pass: +$11.22 a window modelled at x6
    # (rewards floor-checked, tape trading -0.00), worst mark-out 1.87c, no 15c+ jumps inside the
    # window against 0.41 per 1k market-hours outside; ONE event (THIN), so the review discounts
    # it to +$1-2 a night: a pilot to learn. NIGHT_OPEN lets it stand outside the company-KPI
    # block at night; the NIGHT COMPANY RELEASE CUTOFF reads Kalshi's expected expirations
    # (Jan and Apr 2028, not the year-end placeholder), so it is not stood down. Its program ends
    # 12/20; with no program a member is not quoted. Same caps (300 a market, 900 an event),
    # $100/night family halt, burst breaker, stop file and 12/31 end; its own bar: end it on any
    # night worse than -$15.
    # OFF THE LIST 2026-12-27 (Jack: "Do 1-5", R-261225-08): its program ended 12/20 and none has
    # come back. To bring it back: add KXRIVNA to IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task.
    # ROTTEN TOMATOES back to x3 (Jack 2026-12-11: "reduce KXRT size back down from recent hike"):
    # IMM_RT_SIZE_MULT is no longer set, so KXRT runs at the bot's default x3 (2026-10-26). The
    # hike was 7d28a16 (12/10, x4.5, the review's R-261209-02), live 12/10 09:52 ET. To step it up
    # again: add 'set IMM_RT_SIZE_MULT=<mult>&& ' to $ProbeEnv, then restart_imm.ps1 -Task.
    # CARBON ARC LONGSHOTS STOPPED, FT KEPT (Jack 2026-12-15: "stop Carbon Arc longshots except
    # FT"). IMM_LS_TRIAL_CA=off: the longshot trial takes LS_TRIAL_SERIES only again (the
    # departures + headliners, nights), as before b6e87ac. Its Carbon Arc half (credit card, the
    # point-of-sale and app arrays, ad spend; all day since 12/15 morning) leaves: the lister
    # (ca_ft_trial.py --trial ls, which reads this env) drops them at its next 15-min run and the
    # bot deselects them (their rungs cancelled as strays); the loader also refuses any left on
    # the list. At 21:30Z 12/15 that half was 73 of the 130 listed ($2,770 if every rung filled,
    # ~$86/day MODELLED). The 2 it held (KXRIDEARRAY-10JAN27-T128 + KXSTREAMARRAY-10JAN27-T108,
    # 4,000 YES at 1c each, $80) leave the list too and ride to settlement, unmanaged, as a
    # decided market does. The FOOT TRAFFIC trial (IMM_CA_CHEAP_TRIAL, ca_cheap_trial.json, task
    # 'KL ca-ft-trial') is a separate list and runs on to 12/31 unchanged.
    # BACK OUT: drop 'set IMM_LS_TRIAL_CA=off&& ' here, then restart_imm.ps1 -Task.
    # KXLOCALLAW JOINS THE NIGHTS FAMILY (Jack 2026-12-17: "do 1,2, R-261216-17, ...", the review's
    # "Add KXLOCALLAW to the nights family for its last six nights?"), 00-07 ET only, at the
    # family's x6: which state or local laws pass (12 markets, e.g. Alabama's grocery tax; programs
    # end 12/23 05:00Z, so the nights of 12/18-12/22 ET). The only night block of the 12/16 scan
    # with real statistics: +$4.49 a window MODELLED at x6 (rewards $9.57 floor-checked, tape
    # trading -$5.08) over 9 events, q 0.0, worst mark-out -18.45c on one event. All day it stays
    # out: the not-enrolled scan calls it ADD WITH CARE ($8.96/day x1 over 90 days), but its
    # family (Politics and approval) gives back 1.29x its rewards, so the review offered nights
    # only. Nothing else stops it: the info-risk gate has it open (a legislature's public
    # process), no block in the bot, no dated word from Jack, and we have never quoted it.
    # Membership is what admits it (imm_why: "admitted by AS test"). Same caps (300 a market,
    # 900 an event), $100/night family halt, burst breaker, stop file and 12/31 end; its own bar:
    # end it on any night worse than -$15.
    # OFF THE LIST 2026-12-27 (Jack: "Do 1-5", R-261224-05): its programs ended 12/23. To bring it
    # back: add KXLOCALLAW to IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task.
    # FOUR COMPANY-RESULTS SERIES JOIN THE NIGHTS FAMILY (Jack 2026-12-19: "Yes for the company
    # results series", to "add the four company-results series to the nights family"), 00-07 ET
    # only, at the family's x6: KXCOSTREV (Costco revenue, 15 markets), KXCRMREV (Salesforce
    # revenue, 9), KXAVGOREV (Broadcom revenue, 9) and KXDASH (DoorDash orders, 13). The 12/18
    # ideas scan's night blocks, MODELLED at x6, a window: +$11.17 (3 left), +$5.22 (7), +$11.44
    # (6; no tape event, a near miss) and +$4.01 (5): $32 a night, $159 over this program's
    # windows. The same class's members since 12/07 (KXORCLREV, KXADBEEPS, KXAVGOEPS) have
    # measured +$6.07 a night together against +$13.56 modelled at entry (0.45x; about 0.3x of
    # an x6 model), so expect $10-14 a night: a pilot to learn (tape THIN, 1-2 events each).
    # Their events close 2027-04-30 to 2027-09-02, so no results land before the 12/31 end; the
    # NIGHT COMPANY RELEASE CUTOFF takes each out at the earlier of its release on file and
    # Kalshi's expected expiration. By day the company-KPI block keeps them out (Jack 11/08);
    # NIGHT_OPEN lets a member stand outside it at night. Programs end 12/24-12/26 (paid on
    # 32-66% of the last 30 days); with no program a member is not quoted. Same caps (300 a
    # market, 900 an event), $100/night family halt, burst breaker, stop file and 12/31 end;
    # each one's own bar: end it on any night worse than -$15.
    # BACK OUT: drop the series from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task (or a
    # market_stop.json hand stop on its markets, no restart).
    # THE PARDON MARKET JOINS THE NIGHTS FAMILY (Jack 2026-12-20: "do 1, 2, 7, 10", item 2 of the
    # 12/19 review's list, R-261219-07: "Add KXTRUMPPARDON to the nights family (00-07 ET, x6) for
    # its last seven nights, as a learning pilot?"). KXTRUMPPARDON ("who will Trump pardon", one
    # event that closes 2027-12-31), 00-07 ET only, at the family's x6. Its program pays 23
    # markets, $140 each, 2026-12-20 00:01Z to 2026-12-27 00:01Z, so 6 windows are left from
    # the night of 12/21 ET, not the review's 7. The 12/19 ideas scan's night block, MODELLED at x6: +$26.33
    # a window (rewards $28.78 floor-checked, trading -$2.45 on the tape), never quoted, no
    # 15c jump inside or outside the window, but THIN: one event of tape. The headliner nights
    # delivered 21% of their scan figure, so expect about +$5 a night, about $30 over the six: a
    # pilot to learn. A ONE-PERSON MARKET (an executive act; the info-risk gate holds it by day):
    # Jack's 12/10 rule allows those at night and in cheap books only, and NIGHT_OPEN lets a
    # member stand outside the day gate. A pardon can land at any hour, the window included:
    # the stops are the family's $100/night halt, the burst breaker, the caps (300 a market, 900
    # an event) and its own bar, end it on any night worse than -$15. With no program a member
    # is not quoted, so it goes quiet by itself on 12/27 unless Kalshi re-lists it.
    # BACK OUT: drop KXTRUMPPARDON from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task (or a
    # market_stop.json hand stop on its markets, no restart).
    # EIGHT MORE SERIES JOIN THE NIGHTS FAMILY (Jack 2026-12-21: "yes, do all three", to "add the
    # eight night series for tonight"), 00-07 ET only, at the family's x6: every 00-07 ET block that
    # cleared the 12/20 ideas scan's bar and the review had not offered. MODELLED at x6, re-priced
    # under the shared 900-contract event cap (9a65369), a window: KXUSLEI +$8.52 (the Leading
    # Economic Index's monthly change, 9 markets), KXCAHSR +$7.55 (California high-speed rail track
    # by a date, 3), KXMETAEARN +$5.95 (the week Meta reports, 5), KXRGTIEARN +$5.11 (the week
    # Rigetti reports, 5), KXNVDADCREV +$3.93 (Nvidia's data center revenue, 10), KXNFLCOACHOUT
    # +$3.22 (NFL coaches out, 32), KXADBEREV +$3.11 (Adobe's revenue, 9) and KXRKLBEARN +$2.56
    # (the week Rocket Lab reports, 5): $40 a night. Series that joined since 11/28 earned x0.19 of
    # their block's rewards at the median and filled in full (ea8ff68), so expect about $6 a night
    # (rewards $8, trading -$2; KXNFLCOACHOUT about $0), less where the $1 floor drops a market
    # (KXCOSTREV and KXDASH, added 12/19, quoted nothing their first night). THIN tape on all but
    # KXUSLEI (1-2 events each): a pilot to learn. Programs end 2026-12-24 05:00Z (KXNFLCOACHOUT),
    # 12/25 05:00Z (KXCAHSR, KXADBEREV) and 12/27 (the rest); with no program a member is not quoted.
    # By day: the company-KPI block keeps the five company series out, the info-risk gate holds
    # KXNFLCOACHOUT (a one-person decision; Jack's 12/10 rule allows those at night), and KXUSLEI
    # and KXCAHSR are in no allow list. NIGHT_OPEN lets a member stand outside all of it at night.
    # Same caps (300 a market, 900 an event), $100/night family halt, burst breaker, stop file and
    # 12/31 end; each one's own bar: end it on any night worse than -$15.
    # BACK OUT: drop the series from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task (or a
    # market_stop.json hand stop on its markets, no restart).
    # THREE OF THE EIGHT LEAVE (Jack 2026-12-26: "Yes and don't quote this shape again", to "Should
    # I drop all three, with a hand stop on their markets right away?"): KXMETAEARN, KXRGTIEARN and
    # KXRKLBEARN, the week a company reports. The company picks the day and posts it when it likes;
    # one sweep took Meta's Jan 29 week from 75c to 63c at 06:28 ET 12/26, 120 of it bought by us
    # at 75c. Hand-stopped at 06:49 ET 12/26 (market_stop.json); the bot's own rule then blocks the
    # whole shape at every hour (incentive_mm.py, A COMPANY'S EARNINGS DATE), so a name put back on
    # this list would still not quote. Positions ride. BACK OUT, on Jack's word only: the three
    # names here and IMM_EARNINGS_DATE_BLOCK=0, then restart_imm.ps1 -Task.
    # THE DOJ FILES NAMES MOVE TO NIGHTS ONLY (Jack 2026-12-21: "Should move to nights only and fix
    # root issue"). KXDOJEPSTEINLIST ("Who will be named in new DOJ Epstein files?", one event of
    # 22 names that closes 2027-07-01) was auto-enrolled into the Politics auto family at 00:04Z
    # 12/20 and quoted ALL DAY for two days, because the info-risk gate read it "open: no one
    # person or office decides it". It settles on records the Department of Justice makes public
    # when it chooses: the gate's new class "a release of records" (imm_info_risk.py, this commit)
    # holds it by day, with KXDOJEPSTEINFILES, KXEPSTEINLIST and KXUAPFILES. Here it joins the
    # nights family: 00-07 ET only, at the family's x6. Jack's 12/10 rule allows a one-office
    # market at night and in cheap books only, and NIGHT_OPEN lets a member stand outside the day
    # gate. Its two days by day (MEASURED fills, MODELLED rewards): 12/20 rewards $29.19, trading
    # $0, about $508 resting; one 8.8-contract fill on 12/21. The 12/20 ideas scan's night block,
    # MODELLED at x6 before the shared event cap: +$39.82 a window; series that joined since 11/28
    # earned x0.19 of their block's rewards (ea8ff68), so expect about $7 a night, less under the
    # 900-contract event cap its 22 names share. THIN: one event of tape. Its program pays $442 a
    # day until 2026-12-27 00:01Z, so five windows are left from the night of 12/22 ET; with no
    # program a member is not quoted. A release can land at any hour, the window included: the
    # stops are the family's $100/night halt, the burst breaker, the caps (300 a market, 900 an
    # event) and its own bar, end it on any night worse than -$15.
    # BACK OUT: drop KXDOJEPSTEINLIST from IMM_ASTEST_MLB_SERIES, then restart_imm.ps1 -Task (or a
    # market_stop.json hand stop on its markets, no restart). The gate still holds it by day.
    # KXTRUMPVH STOPPED (Jack 2026-12-17: "Stop KXTRUMPVH", after asking "should KXARPOTUS and
    # KXTRUMPVH stop quoting?"). The VoteHub weekly approval read (one market a week, enrolled x3
    # on 10/31) joins IMM_BLOCKLIST: no new orders, resting quotes cancelled next cycle, NOT
    # reduce-only, and the open position (short 185 YES on KXTRUMPVH-26DEC18-T36.9 at 16:43Z
    # 12/17) rides to its 12/18 10:00 ET read. The 8 weekly events it traded (10/02-12/18):
    # rewards $165 (credited to 12/03, MODELLED after), trading -$426 (fills to settlement, DEC18
    # at the 12/17 mid), net -$261; 7 of 8 events down, the fills -8.0c a contract and down in all
    # 8. The public tape agrees: makers lost in 14 of 17 weeks. In the replay no stand-down window
    # kept more than $6-8 a week, a smaller size is unmeasured (modelled +$22 / -$87), and the
    # walk-forward pick was "out nearly all day". Forgone: ~$3.60 a day of rewards.
    # KXAPRPOTUS (the RCP weekly) is NOT stopped: the same study found no clear stop there.
    # Its x3 override, its politics / join-ahead list entries and its read-day cutoff stay in the
    # code, inert while this holds.
    # BACK OUT: drop ',KXTRUMPVH' from IMM_BLOCKLIST here, then restart_imm.ps1 -Task.
    # NHL SEASON STATS LEAD AGAIN (Jack 2027-01-01: "Yes", to opting in just these two). Since
    # 2026-12-16 a series only an enroller's file admits takes no book lead until it is named in
    # IMM_LEAD_NEW_FAMILY_OK. Book leads of KXNHLSEASONPPTS and KXNHLSEASONGOALS to 12/16: 20
    # fills +$50 at marks, $121 of rewards MODELLED while leading (a ceiling), net +$170. A small
    # sample, picked for being the best. Nothing else on the leads email's opt-in line is in.
    # Comes out if their lead fills since 1/01 turn negative in total.
    # BACK OUT: drop 'set IMM_LEAD_NEW_FAMILY_OK=...&& ' here, then restart_imm.ps1 -Task.
    $ProbeEnv ="set IMM_SCAN_TOP_N=0&& set IMM_ASTEST_MLB_SERIES=KXMLBNEXTTEAM,KXUSACOMPANYSTAKE,KXAIMILLENNIUM,KXVOICERANK,KXGTA6UNITS,KXUSHOME,KXNFCI,KXPCEHEAD,KXNVDABOARDTESTIFY,KXMULLINANNOUNCEOUT,KXAGICO,KXHOUSECONTEMPTANY,KXCBDECISIONKOREA,KXDUFFYANNOUNCEOUT,KXNVDACHARGE,KXFAOFPI,KXALBUMSTREAMS,KXTRUMPADMINLEAVE,KXPNPDIR,KXLUTNICKOUT,KXPERFORMROLE007,KXORCLREV,KXADBEEPS,KXAVGOEPS,KXAAAGASMAXM,KXSURFCOMPETITION,KXOAIPERSONALAGENT,KXNCAAFCOACHOUT,KXGPT,KXCBDECISIONBRAZIL,KXHEADLINE,KXAAAGASMINM,KXCOSTREV,KXCRMREV,KXAVGOREV,KXDASH,KXTRUMPPARDON,KXUSLEI,KXCAHSR,KXNVDADCREV,KXNFLCOACHOUT,KXADBEREV,KXDOJEPSTEINLIST&& set IMM_FORCE_EVENTS=&&set IMM_BLOCKLIST=KXCRYPTOSTRUCTURE,KXAAAGASW,KXDIESELW,KXTRUMPVH&& set IMM_LEAD_NEW_FAMILY_OK=KXNHLSEASONPPTS,KXNHLSEASONGOALS&& set IMM_LEVELS=0:20&& set IMM_TEMP_LEVELS=0:20&& set IMM_MAX_POSITION=150&& set IMM_MAX_TOTAL_RESTING=12000&& set IMM_MAX_EVENT=1000&& set IMM_LADDER_MODE=atref&& set IMM_MAX_MARKETS=1000&& set IMM_COLLATERAL_BUDGET=3000000&& set IMM_ORDER_TTL_SECS=1800&& set IMM_ORDER_REFRESH_SECS=1500&& set KALSHI_RATE_LIMIT_MS=25&& set IMM_MAX_PLACEMENTS_PER_CYCLE=1500&& set IMM_HOUR_SIZE_MULT=0-9:2.0&& set IMM_HOUR_SIZE_MULT_NEXT=0-8:3.0&& set IMM_HOUR_SIZE_MULT_FROM=2026-10-05&& set IMM_EARNINGS_SIZE_MULT_NEXT=3.0&& set IMM_EARNINGS_SIZE_MULT_FROM=2026-10-11&& set IMM_SAT_SIZE_MULT=1.5&& set IMM_BENCH_COOLDOWN=3600&& set IMM_MAX_CANDIDATE_BOOKS=10000&& set IMM_DAILY_LOSS_LIMIT=8000&& set IMM_NET_LOSS_LIMIT=0&& set IMM_WS=on&& set IMM_SWEEP_BREAKER=on&& set IMM_BREAKER_KEEP_SWEEP_EVENT=0&& set IMM_SWEEP_HOLD_SECS=600&& set IMM_SWEEP_HOLDOUT=0&& set IMM_TAPE_TRIGGER=ab&& set IMM_TAPE_AB_FRAC=1&& set IMM_WS_CANDIDATES=on&& set IMM_WS_FAST_MIN_GAP_C=10&& set IMM_CA_UNWIND=0&& set IMM_CA_FAMILY_UNWIND=0&& set IMM_LS_TRIAL_CA=off&& set IMM_CPI_PILOT_UNTIL=2099-01-01T00:00:00+00:00&& set IMM_NATNOM_FLOOR_ADJ_C=-1.5&& set IMM_RAIN_MONTHLY_SIZE_MULT=4&& set IMM_RAIN_MONTHLY_FLOOR_BOOST_MAX=4&& set IMM_RAIN_MONTHLY_TOL_CENTS=10&& set IMM_RAIN_MONTHLY_ONE_SIDE=0&& set IMM_ASTEST_MLB_UNTIL=2027-02-01T05:00:00+00:00&& set IMM_ASTEST_MLB_SIZE_MULT=6&&"
}

# SIZE OVERRIDES BY TEXT (Jack 2026-11-08: "allow sizing adjustments too", for
# text replies to Claude: sms_inbox.py -> phone_actions.py size, behind a
# confirmation code). That writes run-logs\incentive-mm\env_overrides.txt
# (untracked), one IMM_<NAME>_SIZE_MULT=<number> a line, and starts
# restart_imm.ps1 -Task. Appended LAST, so each line wins over the same name
# above. Only *_SIZE_MULT names with a plain number are taken; anything else
# in the file is ignored. Read once here, like the rest of $ProbeEnv: a change
# applies at the next -Task restart. No file = no change. The mirror reads
# A's file too, so a size change by text sizes both bots (restart_imm.ps1
# without -Instance restarts both).
$EnvOverrides = Join-Path $Repo "run-logs\incentive-mm\env_overrides.txt"
if (Test-Path $EnvOverrides) {
    foreach ($ln in (Get-Content -Path $EnvOverrides -ErrorAction SilentlyContinue)) {
        if ($ln -match '^\s*(IMM_[A-Z0-9_]+_SIZE_MULT)=([0-9]+(\.[0-9]+)?)\s*$') {
            $ProbeEnv += "set $($Matches[1])=$($Matches[2])&& "
        }
    }
}

# THE MIRROR'S WIRING (imm_sibling.py, MIRROR_RUNBOOK.md), put on the cmd
# line AFTER $ProbeEnv, so nothing in $ProbeEnv or env_overrides.txt can
# rewire it. Returns the cmd's set pairs and python's extra arguments.
#   A: alone, exactly as before (nothing added), until
#      run-logs\incentive-mm\mirror_sibling.txt holds the mirror's letter
#      ("b"): then IMM_SIBLING=b, and A quotes with the guard on (every
#      post registered, every take checked against B's book). Unarmed, A
#      refuses to start while a mirror quotes beside it, and a running
#      mirror idles and pulls its book while A quotes unguarded.
#   B (any other letter): always guarded against A; its own status dir;
#      the registry and A's inputs in A's dir; "--instance b" on python's
#      command line. run-logs\incentive-mm-b\mirror_env.txt then adds B's
#      own knobs LAST, one NAME=value a line, IMM_<NAME> or
#      KALSHI_RATE_LIMIT_MS (the probe-size start; the API tier of B's
#      account). Refused: the four wiring names, any KEY / SECRET / TOKEN /
#      PASSWORD / PRIVATE name, and a value with a cmd metacharacter
#      (& | < > ^ % "): a line that would break the cmd line or point B at
#      another key never reaches it.
# Read once, here: a change applies at the launcher's next start
# (restart_imm.ps1 -Task). test_imm_chain_instance.py runs this function.
function Get-MirrorEnv([string]$Instance, [string]$LogDir, [string]$SharedDir) {
    if ($Instance -eq "a") {
        $sibFile = Join-Path $SharedDir "mirror_sibling.txt"
        if (Test-Path $sibFile) {
            $sib = ([string](Get-Content -Path $sibFile -TotalCount 1 -ErrorAction SilentlyContinue)).Trim().ToLower()
            if ($sib -match '^[b-z]$') { return @("set IMM_SIBLING=$sib&& ", "") }
        }
        return @("", "")
    }
    $envs = "set IMM_INSTANCE=$Instance&& set IMM_SIBLING=a&& set IMM_STATUS_DIR=$LogDir&& set IMM_SHARED_DIR=$SharedDir&& "
    $mirrorFile = Join-Path $LogDir "mirror_env.txt"
    if (Test-Path $mirrorFile) {
        foreach ($ln in @(Get-Content -Path $mirrorFile -ErrorAction SilentlyContinue)) {
            if (-not ($ln -match '^\s*(IMM_[A-Z0-9_]+|KALSHI_RATE_LIMIT_MS)=([^&|<>^%"]*?)\s*$')) { continue }
            $name = $Matches[1].ToUpper()
            $val = $Matches[2]
            if ($name -match 'KEY|SECRET|TOKEN|PASSWORD|PRIVATE' -or
                $name -in @('IMM_INSTANCE', 'IMM_SIBLING', 'IMM_STATUS_DIR', 'IMM_SHARED_DIR')) { continue }
            $envs += "set $name=$val&& "
        }
    }
    return @($envs, " --instance $Instance")
}
$MirrorEnv, $InstanceArg = Get-MirrorEnv $Instance $LogDir $SharedDir

# LOG LINES A READER CANNOT BLOCK (Jack 2026-12-05: "Yes, fix the logs", then
# "fix the other 29 scripts' logs too"). Add-Content's open is refused while
# Git Bash's tail -F follows the log (Claude sessions watch logs with it): the
# line fails "being used by another process" and is lost. This opens the log
# for append only, sharing read, write and delete, so a reader never blocks
# it, and Windows puts each write at the end of the file, so writers sharing
# one log (a crypto fleet's launcher-guard.log) never overwrite each other's
# lines. A busy file gets 5 tries over a second; it never throws. Every
# tracked KL script that writes a log carries this same copy;
# test_ps_log_lines.py keeps the copies identical and fails on Add-Content.
function Add-LogLine([string]$Path, [string]$Line) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Line + "`r`n")
    for ($try = 1; $try -le 5; $try++) {
        try {
            $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
            $rights = [Security.AccessControl.FileSystemRights]::AppendData
            $share = [IO.FileShare]'ReadWrite, Delete'
            if ($PSVersionTable.PSEdition -eq 'Core') {
                # pwsh 7: FileStream has no constructor taking rights
                $fs = [IO.FileSystemAclExtensions]::Create([IO.FileInfo]::new($full),
                    [IO.FileMode]::Append, $rights, $share, 4096, [IO.FileOptions]::None, $null)
            } else {
                $fs = [IO.FileStream]::new($full, [IO.FileMode]::Append, $rights, $share,
                    4096, [IO.FileOptions]::None)
            }
            try { $fs.Write($bytes, 0, $bytes.Length) } finally { $fs.Dispose() }
            return
        } catch {
            [Threading.Thread]::Sleep(200)
        }
    }
}

while ($true) {
    $log = Join-Path $LogDir ("incentive-mm-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
    Add-LogLine $log "$(Get-Date -Format u) launcher: starting incentive_mm live$(if ($Probe) { ' [MICRO-PROBE]' })$(if ($Instance -ne 'a') { " [instance $Instance]" })$(if ($MirrorEnv) { ' [mirror guard on]' })"
    # cmd-level redirection appends raw utf-8 bytes; PowerShell's *>> would
    # write UTF-16 and wrap stderr lines in NativeCommandError noise.
    & cmd.exe /c "set PYTHONPATH=$UserSite&& set IMM_POLL_SECS=$PollSecs&& $ProbeEnv$MirrorEnv`"$Python`" `"$Repo\incentive_mm.py`" --live$InstanceArg >> `"$log`" 2>&1"
    $code = $LASTEXITCODE
    # RESTART GAP (Jack 2026-12-05: "Yes, build both"). A planned restart's
    # clean exit -- code 0 with the restart_handoff.json it has just written --
    # relaunches in 2s, not 30: the handed-over book rests unwatched until the
    # new process adopts it (median 59s handoff -> adoption 11/20-12/05, 30s of
    # it this sleep), and a fill landing then trips no breaker until the
    # relaunch replays it (RESTART GAP REPLAY in incentive_mm.py). A crash, or
    # any exit without a fresh handoff, keeps the 30s backoff. Takes effect
    # when the launcher itself starts (restart_imm.ps1 -Task).
    $wait = 30
    $handoff = Join-Path $LogDir "restart_handoff.json"
    if ($code -eq 0 -and (Test-Path $handoff) -and
        ((Get-Date) - (Get-Item $handoff).LastWriteTime).TotalSeconds -lt 120) {
        $wait = 2
    }
    # ONE LIVE BOT PER INSTANCE (Jack 2026-12-17: "Do this task here", on the
    # single-instance guard; imm_single_instance.py). Code 88: the bot found
    # another live bot holding this instance's lock and placed nothing. Retry
    # in 60s, not 30; after 3 refusals in a row this launcher exits -- it is a
    # second chain, and the bot holding the lock has a launcher of its own.
    # Takes effect when the launcher itself starts (restart_imm.ps1 -Task).
    if ($code -eq 88) {
        $script:Refused = 1 + [int]$script:Refused
        if ($script:Refused -ge 3) {
            Add-LogLine $log "$(Get-Date -Format u) launcher: bot refused $($script:Refused) times in a row (another live IMM bot holds this instance's lock); this launcher exits"
            exit 88
        }
        $wait = 60
    } else {
        $script:Refused = 0
    }
    Add-LogLine $log "$(Get-Date -Format u) launcher: bot exited (code $code); restarting in ${wait}s"
    Start-Sleep -Seconds $wait
}
