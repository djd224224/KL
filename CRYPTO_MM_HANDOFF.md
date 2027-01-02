# Kalshi Crypto One-Touch Market-Maker Fleet — Handoff

*Current as of 2026-08-05. Self-contained context for a new session. Owner: Jack.*
*Repo: `C:\Users\jackd\Documents\KL` (github.com/djd224224/KL). Bot version v2.5.*

## What this is

**16 live market-making bots** on Kalshi's crypto monthly one-touch events — "How high/low will
{ASSET} get in {month}?" — for **SOL, BTC, ETH, XRP, ZEC, HYPE, DOGE, BNB × MAX and MIN**.
Live with real money since **2026-07-03**. Each bot is one Windows Scheduled Task on this
laptop running one Python process; no window is visible anywhere on screen.

Each strike is a one-touch binary (`strike_type=greater` on MAX / `less` on MIN, settled on the
CF Benchmarks trimmed-mean minute price; touched strikes settle early). Event tickers follow
`KX{ASSET}{MAX|MIN}MON-{ASSET}-{YY}{MON}{lastday}` (e.g. `KXSOLMAXMON-SOL-26AUG31`). The bots
**roll to the next month automatically** — verified live on the 8/1 rollover: all 16 moved to
the August events overnight with zero manual action.

## Current state (2026-08-05)

- **Fleet P&L +$176.42** (realized +$22.83, unrealized +$153.60). Balance **$9,519** (from
  ~$8,535 on 7/6). Net +214 contracts, $1,429 exposure, ~870 orders resting.
- Best: BTC-MAX +$97, BTC-MIN +$21, ETH-MAX +$16. Worst: HYPE-MIN −$10, ZEC-MIN −$8.
- 16/16 bots alive, **0 errors** in the last day's summaries.

## Files (all committed)

| File | Role |
|---|---|
| `crypto_touch_mm.py` | The bot (v2.5). One file: pricing, quoting, risk, alerts, status. |
| `test_crypto_touch_mm.py` | 102 unit tests (`python -m unittest test_crypto_touch_mm`). |
| `run_crypto_touch_mm.ps1` | Launcher: `-Market X -PollSecs N`; 0–45s jitter; restarts the bot forever; logs to `run-logs\crypto-touch\{market}-{date}.log`. |
| `run_crypto_touch_mm_hidden.vbs` | Windowless wrapper the tasks actually invoke (see Fleet ops). |
| `run_digest_hidden.vbs`, `run_watchdog_hidden.vbs` | Same for the digest + watchdog tasks. |
| `send_daily_digest.py` | 7:00 AM ET combined P&L email. |
| `KalshiClientsBaseV2ApiKey_FIXED.py` | Shared Kalshi client (all repo bots). This project added HTTP timeouts, `get_orders(status=)`, `self`-param fix. |
| `run-logs\crypto-touch\` | Logs, `status_{MARKET}.json` heartbeats, `cache_*.json` shared data, digest markers. Git-ignored. |

## Pricing model

Fair value = P(touch before month-end) under **driftless GBM** (reflection principle, both
directions, Monte-Carlo validated). Vol = daily log-returns from Kraken daily candles,
**0.6·EWMA(λ=0.94) + 0.4·stdev(90d)**, in-progress candle excluded. Time = now → last day
11:59 PM ET (per-market `expected_expiration_time` when present). Fairs track live books
within a few cents on majors; meme coins diverge (see guards).

## Quoting rules (accumulated user spec — all are hard requirements)

- **5 levels × 12 contracts** per side, first level **5c off fair**, levels **exactly 2c apart**
  (invariant: clamps move the ladder's *anchor*, never squeeze gaps). So bids sit at fair−5,
  −7, −9, −11, −13. Post-only, GTC + TTL.
- **Join, don't lead**: a quote may at most *match* the best **external** level (book net of our
  own orders — `external_best()`); a side with no external quotes gets nothing. Never alone at
  the top of the book.
- **Caps** (all enforced): ≤12 contracts per price level per market (hard invariant, `level_cap`
  alert if hit); ≤60 contracts (5×12) resting per (market, side) — unconditional backstop in
  `place_with_side_cap()`; **net ±320 per market per direction** (`CMM_MAX_POSITION`, position +
  full ladder ≤ cap); **±2000 net per event** (`CMM_MAX_EVENT`, split across strikes
  near-money-first). Caps scale with ladder size; history: 3×8 → 128/800; 5×10 → 267/1667
  (8/1); **5×12 → 320/2000** (8/5).
- **Stand-down guards** (skip market, log, digest-note): month-to-date extreme crossed the
  strike; fair ≥97c (near touch); book bid ≥85c while fair ≤ bid−20c (suspected unseen touch —
  the one urgent alert); |fair − book mid| >30c on a two-sided book (model/market disagreement).

## v2.6 risk rules (2026-09-12, Jack "ship 1, 2, 3, 4")

Live ladder since 8/22 is **3x5, 5c off fair, caps 200/market, 1000/event** (the 5x12 above
is history). v2.6 adds four rules on top, ON for the monthly fleet only: `main()` constructs
`MonthlyTouchMarketMaker`, a subclass whose class attributes switch them on. `TouchMarketMaker`
keeps every rule OFF (`vol_shrink_w=1`, `ask_min_fair_cents=0`, `max_event_risk_dollars=inf`,
`skew_max_cents=0`, `reduce_only_at=inf`) because the annual bot reuses its `refresh_vol` and the
idle weekly touch bot its `run_cycle`; their suites pin the old behaviour. Values are pinned by
`TestLiveRiskRuleConfig` (change a rule -> change the test). Env overrides `CMM_VOL_SHRINK_W`,
`CMM_ASK_MIN_FAIR_CENTS`, `CMM_MAX_EVENT_RISK`, `CMM_SKEW_MAX_CENTS`, `CMM_SKEW_FULL_AT`,
`CMM_REDUCE_ONLY_AT` exist for emergencies; no launcher sets them (code defaults ARE live config).

1. **Vol shrinkage** (`shrunk_daily_vol`): sigma^2 = 0.25*raw^2 + 0.75*median^2, median = the
   long-run median of the same EWMA/90d estimator over the fetched ~720 daily candles
   (`long_run_median_vol`, needs >120 closes else raw is used). The raw estimator was found to
   under-price touches ~11 pts in its low-vol tercile and over-price ~13 pts in its high-vol
   tercile (2y Kraken, 30d windows, barriers 10-30%); w=0.25 cut the calibration error 6.4 -> 4.3
   pts. On 8/1/2026 every asset sat in its low tercile (XRP 2.1%/d vs median 3.6) and the fleet
   sold August's upside tails at 1-7c. Vol-refresh log line now carries `raw`, `long-run median`.
2. **Ask floor**: no asks on a strike whose model fair is `< 15c` (bids still quote). Every dollar
   of the Jul-Sep 2026 loss (-$888 on 3,597 maker fills) was sells under 25c; 93% of those had
   fair < 15c. Cycle line shows `[ask floor (fair<15c)]`.
3. **Dollars-at-risk cap, $300 per event AND direction**, valued at fair: shorts risk (100-fair)/ct
   if the strike touches, longs risk fair/ct if it never does (`event_risk_dollars`,
   `risk_room_contracts`; unpriced strikes count at 50c). Ladder sizes are shaved to the remaining
   risk room near-money-first, so a later strike sees earlier ladders' risk. The 28 tickers that
   reached |net| >= 250 made ALL of the loss (-$1,651) while the other 162 made +$905. Cycle line:
   `[risk cap sell room N]`; header: `risk short/long $x/$y`.
4. **Inventory skew + reduce-only** (`skewed_fairs`): fair shifts against the event net,
   +-4c at |net| >= 300; the discouraged side gets the full shift, the encouraged side keeps >= 3c
   of edge vs the unskewed fair (the daily updown bot's floor). Beyond |net| >= 600 the losing
   direction stops adding (reduce-only) — well before the 1000 event cap. Cycle line:
   `[skew bid/ask fair a/b c; reduce-only (long|short)]`.

Backtest (tape replay of Jul-Sep 2026, today's ladder): baseline -$448, rule 2 alone +$285
(smooth: Jul +409 / Aug -105), rule 1 alone +$458 but Jul -703 / Aug +1,149 (it makes the bot a
net BUYER of touches in low-vol regimes — long vol, lumpy), both +$357. Rule 1's case rests on the
2y calibration, not the 3-month sample. Watch the by-token MONTHLY column for a quiet month.

Verify after any restart: banner line `risk rules v2.6 ON: vol shrink w=0.25 ...` on all 16 bots;
status json carries `sigma_raw`, `sigma_median`, `risk_short_dollars`, `risk_long_dollars`.

## v2.7 rule 5: momentum stand-down (2026-12-05, Jack "build a momentum stand down")

The 9/11 study's rule 5, which never shipped with 1-4. After the 12/04 crash (BTC -26% from 12/02;
the MIN bots added -$430 of touch sales into it), in `MonthlyTouchMarketMaker` only:
- z = ln(live price / the daily close >= 10 days back) / (raw daily sigma x sqrt(days since that
  close)) -- `momentum_z()`; the reference is the latest Kraken daily candle CLOSED >= 10 days ago.
- Stand-down (`momentum_standdown()`): on when the move TOWARD the strikes (down for MIN, up for
  MAX) reaches 1.0 sigma, off once it eases under 0.75 (hysteresis). While on: **no asks on any
  strike** (closes of longs included); bids keep quoting.
- Each turn on/off is an ALERT [momentum] line (urgent=False: logged and counted, not emailed);
  every cycle's first line carries `mom10d z=-2.30` and, while on, `MOMENTUM STAND-DOWN: no asks`;
  status json carries `momentum_days`, `momentum_z`, `momentum_standdown`.
- Knobs: `CMM_MOMENTUM_STANDDOWN=0` off; `CMM_MOMENTUM_DAYS` (10), `CMM_MOMENTUM_Z` (1.0),
  `CMM_MOMENTUM_Z_OFF` (0.75). The base class (updown, annual, bare bots) has it off; the idle weekly
  touch bot inherits it from the monthly class.
- Backtest (fill-drop replay, MODELLED; every touch fill 7/3-12/5 scored at settlement or the open
  DEC31 mid; the baseline reconciles to Kalshi's settlement records to the cent on 283 markets):
  as traded -$523; with the rule +$3,004 (+$3,527, event bootstrap 95% +$528..+$7,592). It costs
  $0-115 in calm months (Jul -114, Sep -99, Oct -91, Nov +74) and pays in trends (Aug +2,025,
  Dec +1,732). Ask fills with the move >1 sigma toward the strikes lost -23c/ct (15.7k ct); under
  1 sigma +4c/ct. Every 5/10/20-day x 0.5/1.0 cut lands at +$3.3-3.7k; a full stand-down (bids
  too) only +$1,809 -- momentum-side bids made money. Scripts: scratchpad `mom/` (not kept).
- Banner: `=== crypto_touch_mm_v2.7 ...` and `momentum stand-down ON (rule 5): ...` on all 16.

Reward-program x2.5 OFF since 2026-12-05 10:37Z (Jack "Yes"): `$ProgramMult = "1"` in
run_crypto_touch_mm.ps1 sets CMM_PROGRAM_SIZE_MULT=1 (3x8 ladder and 1x caps during programs).

## 200 a side while a market's reward program is live (2027-01-01, Jack "200 on crypto")

Monthly and yearly bots. A market whose LIQUIDITY program is live rests **one 200-contract order a
side at its ladder's top price** (the 12/02 top-rung rule) instead of 3x8 / 3x3; with no program,
nothing changes. `$ProgramSide = "200"` in run_crypto_touch_mm.ps1 and run_crypto_annual_mm.ps1
(CMM_ / CAY_PROGRAM_SIDE_CONTRACTS; the code default is 0 = off). Weekly and above/below bots: off.
- **$ at risk an event and direction: $1,500 while a reward program on the event is live, the
  normal $450 (monthly) / $180 (yearly) otherwise** (Jack, later the same day: "raise monthly and
  yearly to 1.5k each. there should be different limits when there are incentive rewards vs
  normal"). `$ProgramRisk = "1500"` in both launchers (CMM_ / CAY_PROGRAM_EVENT_RISK; code default
  0 = off). It follows the event's own programs each cycle (`event_risk_limit`); a strike with no
  program in such an event shares it at its normal size. When the program ends the normal limit is
  back at once: nothing is sold to get under it, the adding side just rests nothing until it is.
  A program list that was never read = the normal limit. The head line says `reward-time risk
  limit $1500, normal $450` (monthly) / `cap $1500 (reward time; normal $180)` (yearly).
- **Yearly reduce-only: 900 contracts net while a reward program on the event is live, 360
  otherwise** (Jack, later again: "Raise to 900 each"; the monthly's line is 900 at all times). At
  360 a side stopped after about two 200s had filled on it. `$ProgramReduceOnly = "900"` in
  run_crypto_annual_mm.ps1 (CAY_PROGRAM_REDUCE_ONLY; code default 0 = off).
- **Nothing else moved:** skew, the momentum stand-down and the fleet risk gate ($500 / $1,200 /
  $2,000) cut the 200 wherever they bind. This is NOT the old x2.5
  (`$ProgramMult`, still "1"), which scaled those limits too and is what hurt on 12/04.
- **Contract caps rise only to carry it:** yearly 120 -> 200 a market; an event to 200 x its program
  markets where that is more than 1,500 / 600.
- **The $ room is shared over the strikes** (`fair_share_contracts`): equal dollars each, what a
  cheap strike does not need going to the rest, cut sizes rounded down to 10. Spent nearest the
  money first, as the small ladder spends it, one or two 200s would have left the rest dark.
- **What rests, one dry cycle of this code on the 1/01 20:15Z books, every listed program treated as
  live (MODELLED):** monthly 134 sides, 108 at 200 (23 of the rest are ZEC, no program); yearly 105
  sides, 90 at 200, the rest 100+. At the normal limits it was 68 and 19. If every coin moved 10% at
  once and everything on the losing side filled: about $3,800, against $2,800 at the normal limits
  and $440 at the old sizes. The gate counts what has FILLED, so one fast sweep can pass its $1,200.
- Every cycle's lines carry `program size 200`; the status file `program_side_contracts`; the caps
  email lets a market hold the program size.
- Off: `$ProgramSide = "0"` (the size), `$ProgramRisk = "0"` (the $1,500) or, yearly,
  `$ProgramReduceOnly = "0"` (the 900) in that launcher, then
  `restart_crypto_fleets.ps1 -Fleet touch|annual`.
- Tests: TestFixedProgramSize, TestFairShareContracts, TestFixedProgramSizeAnnual.

## Monthly size 1.5x (2026-11-01, Jack "1.5x now")

Ladder **3x8** (was 3x5; 7.5 is not a whole contract, so the ladder rounds up while every cap is
exactly 1.5x): **300/market, 1,500/event, $450 at risk per event and direction, skew full at
450, reduce-only at 900** (the v2.6 30%/60% ratios to the event cap kept).
- Evidence, fills since the 9/12 rules: our fills are ~0.1% of the volume traded in the same
  markets, and 86% of filled monthly orders filled completely. A replay of the public tape (±2s
  around all 1,345 fill clusters) had 1.5x size filling 1.2-1.4x the contracts, at about today's
  edge per contract. Nearly all of that measured gain came from October's crash month.
- Shard 2 needs about 1.5x October's peak position cost ($1,050 -> ~$1,600 for the monthly).
- Stop rule: back to 3x5 and 200/1000/$300 if NOV30 settles below -$450, or the digest's
  monthly section marks below -$750.

## v1.1 risk rules on the weekly and annual fleets (2026-09-12, Jack "add to weekly and annual bots too")

The same four rules, applied through the above/below cycle's per-cadence tables (the annual bot
runs that cycle with cadence "annual"), sized to each fleet's own event cap with the monthly
ratios (risk cap 30%, skew full at 30%, reduce-only at 60% of the event cap):

| fleet | vol shrink w | ask floor | risk cap / event / direction | skew | reduce-only |
|---|---|---|---|---|---|
| weekly above/below (`crypto_updown_mm` v1.1, caps 80/400/800) | 0.5 on the daily EWMA sigma | fair < 15c | $120 | +-4c full at 120 net, back-off | +-240 net |
| annual (`crypto_annual_mm` v1.1, caps 40/200/400) | 0.25 on the monthly estimator it reuses | fair < 15c | $60 | +-4c full at 60 net, back-off | +-120 net |
| weekly one-touch (`crypto_touch_mm_weekly`, idle) | inherits `MonthlyTouchMarketMaker` | 15c | 30% of its event cap | full at 30% | 60% |

- **Weekly w=0.5, not 0.25**: at a 7-day horizon the vol-regime bias is only +-2 pts (vs +-11-13 at
  30 days) and w=0.5 minimises the 2y calibration error (MAE 3.96 -> 3.53); it is mostly a guard
  against the estimator sitting at a cyclical low. `shrunk_scaled_daily_vol` shrinks only the
  DAILY (1440m) estimate; the intraday blends used by the (off) hourly/daily tenors are untouched.
- **Skew back-off** (`SKEW_BACKOFF_CADENCES`): the side the inventory skew DISCOURAGES backs off by
  the full unclamped skew (more edge can never violate the 3c floor); the encouraged side keeps
  the floor-clamped shift exactly as the daily tenor had it. On the annual fleet the 3c offset
  equals the 3c floor, so its skew is purely the back-off. The daily tenor keeps its 8/17 defenses
  unchanged (`test_config_is_pinned`, `test_skew_thinned_edge_never_drops_below_the_floor`).
- The 10-90c band still drops BOTH sides below 10c; the ask floor lifts only the ask side to 15c.
- **Weekly pre-print stand-down is 6h** (`MIN_SECS_LEFT["weekly"]` 3600 -> 21600, Jack 2026-09-12
  "stop quoting 6 hours before the Friday print"): the last six hours were 29% of weekly volume
  and lost in 4 of the 5 settled weeks that had them (-$147 vs +$139 outside them). Deselection
  cancels the resting book, so from Friday ~11:00 ET the weekly event is clear; the bot idles (or
  quotes the next listed week) until then. Banner shows `stand-down 6h before the print`.
- **Same rule on every tenor** (Jack 2026-09-12 "do the same for daily/hourly/annual gates"):
  daily `MIN_SECS_LEFT` 1800 -> 21600 (dormant while dailies are off; live only if they are
  re-enabled — the 8/17 note about the profitable end-of-day window is superseded); hourly gets
  `"*:hourly"` in `DISABLED_ASSET_CADENCES` because a 6h gate is longer than its window; annual
  keeps its 24h gate, which already exceeds 6h. No running bot changed behaviour (all seven run
  cadence=weekly); the values load on the next restart.
- Risk dollars are summed per event from account-level positions (strikes outside the quoted band
  count at 50c) and shown on the event summary line (`risk short/long $x/$y cap $z`); the cycle
  header now shows `sigma_d=... (raw r, median m)`. Banner: `risk rules v1.1 ON: ...` per tenor.
- Pins: `TestWeeklyRiskRules`, `TestAnnualRiskRules`, and the weekly-touch suite's
  `test_ask_floor_inherited_from_the_monthly_rules`. 341 tests across the four suites.

## Order management & safety

- **TTL 600s stamped per-send / refreshed at 420s age** — quotes die ≤10 min if anything dies.
  Refresh MUST exceed worst-case cycle time or the fleet full-churns (learned the hard way).
- **Local order ledger merged with exchange reads** (`_merge_ledger`): Kalshi portfolio reads
  are eventually consistent; without the ledger a lagging read double-places ladders.
- **Fail-safe**: 4 *consecutive* errored cycles → cancel every resting order, exponential
  backoff, keep retrying. After suspend/resume (loop gap >10 min) errors are fail-safe-exempt
  for 120s (`wake grace`).
- Cancel-confirm before place; blind-orderbook markets keep quotes ≤3 cycles then pull;
  SIGINT/SIGTERM/atexit/finally all cancel; startup sweeps orphans by `client_order_id` prefix
  `cmm-` (current + previous month events).
- **One bot per market, enforced** (`acquire_singleton`): a live bot writes `lock_{MARKET}.pid`
  in STATUS_DIR; a second instance exits rather than double-quoting (duplicates keep separate
  ledgers, so per-side/level caps would silently double). A lock is honored only when the PID is
  alive **and** the market's heartbeat is fresh — a stale lock after PID reuse would otherwise
  park that market forever. `--once` and `--cancel-all` are exempt.
- `python crypto_touch_mm.py --market SOL-MAX --cancel-all` = emergency flatten (always real).
- Dry-run is the default everywhere; `--live` is explicit.

## Fleet operations

- **18 tasks**: `KL crypto_touch_mm {MARKET}` ×16 (at-logon) + `DIGEST` (daily 7:00 AM ET) +
  `WATCHDOG` (every 15 min: starts any bot task sitting in `Ready` = died/was killed).
  SOL-MAX polls 15s, others 30s.
- **Everything runs windowless.** Tasks invoke `wscript.exe //B <shim>.vbs`, which launches the
  PowerShell launcher with `windowstyle 0`. The shim **waits** (`sh.Run cmd, 0, True`) so the
  task stays `Running` — a fire-and-forget shim would make the watchdog treat it as dead and
  spawn duplicate fleets. Process chain: `wscript ← powershell ← cmd ← python`.
- **One launcher per market** (2026-10-11, `crypto_launcher_guard.ps1`, all 4 launchers). Ending
  a task kills only its wscript shim. The launcher + bot ran on, the watchdog started the Ready
  task again, and the new launcher's python bounced off the singleton lock every ~30s, forever.
  The annual/updown tasks had Task Scheduler's default **72h time limit**, so this repeated every
  3 days: by 10/11 there were 45 idle launchers (~60MB each) starting ~85k pythons a day. Now a
  launcher exits within 15s of its own shim dying (a running bot is left alone), stands by
  behind an older launcher for the same market, and adopts (waits on) a bot that is already
  running. It never kills anything. Its lines go to `run-logs\<fleet>\launcher-guard.log` (UTC).
  `fix_crypto_task_time_limit.bat` (elevated) sets the 15 annual/updown tasks to no time limit,
  like the touch fleet, and the register scripts now do the same.
- **Deliberate pause** = `Disable-ScheduledTask` (the watchdog skips Disabled). Killing
  processes or plain `Stop-ScheduledTask` gets auto-revived within 15 min.
- **Restart procedure** (do it exactly this way): stop tasks → kill the **whole chain**
  (`wscript` shims, the PowerShell launchers, `cmd`, `python` — skipping anything with a
  `claude.exe` ancestor), looping a few passes → delete stale `lock_*.pid` and `__pycache__` →
  start tasks → **verify ~16 bot pythons, 16 locks, and banners showing the new version**.
  Two traps, both hit for real: (1) command-line matching does NOT work from the agent shell
  (`Win32_Process.CommandLine` returns null), so cmdline-based kills silently match nothing and
  leave the old fleet trading — two stale-code incidents; (2) killing only `python` leaves the
  launcher's `while` loop alive and it **respawns a duplicate** ~30s later — 24 processes for 16
  markets on 8/5, which the singleton lock now prevents. A count of 15 right after start is
  usually a launcher mid-respawn; confirm with heartbeats, not the raw count.
- A task stuck `Ready` with LastResult `0xC000013A` = queued-stop race → Unregister + Register
  + Start.
- **Shared data cache** (`cache_*.json`): price 10s, hourly candles 240s, daily 3600s. Kraken
  rate-limits per IP — 16 independent fetchers got the IP throttled by Kraken *and* Coinbase
  (fallback herd) and triggered a fail-safe storm. MAX/MIN pairs share identical data. Keep it.
- **Machine constraints**: consumer laptop. Sleep/hibernate disabled (AC+DC), lid-close on AC =
  do nothing (battery lid-close still sleeps, deliberate). **Modern Standby still freezes
  everything when idle/on battery** — quotes TTL-expire safely, bots resume on wake; cost ~8h
  uptime on 7/3 and a missed 7 AM digest on 7/12. VPS is the only real fix (~$5/mo, no code
  changes).
- Python: `AppData\Local\Programs\Python\Python312\python.exe`. Deps live in the interpreter's
  own `Lib\site-packages` — the Task Scheduler context **cannot see** the Roaming user-site, so
  don't "clean up" that duplication. Kalshi creds: key-id fallback in code, PEM
  `C:\Users\jackd\Downloads\Lisa_Kalshi.txt`. Gmail app password in HKCU env
  `ALERT_EMAIL_FROM`/`ALERT_EMAIL_PASSWORD` (launcher reads the registry directly).

## INCIDENT 2026-08-25→09-01: exchange sharding benched touch + updown (fixed 9/1)

Kalshi sharded its exchange 2026-08-24 12:00 ET: new **crypto** events are created on
exchange instance `exchange_index: 2` (everything else stays 0). The legacy
`api.elections` host's `POST /portfolio/events/orders` only knows shard 0 — despite
docs claiming omitted `exchange_index` auto-routes — so every create on a post-cutoff
crypto market returned **404 Not Found** while reads (events/books) worked cross-shard.
Updown went fully dark ~8/29 (all its dailies are post-cutoff; first 404s 8/25 20:02Z);
touch went dark at the September rollover (zero SEP30 placements, ~30k rejects/task/day).
Annual was untouched (July-created markets, shard 0) — but NEW annual events will land
on shard 2 too. IMM (non-crypto) unaffected. `KXSOLD-26AUG2817` landed back on shard 0
mid-rollout and worked 100% — don't let it fool a future timeline scan.

**Fix (all in `KalshiClientsBaseV2ApiKey_FIXED.py` + `crypto_touch_mm.py`, additive —
`exchange_index=None` keeps every other bot byte-identical on the wire):**
- `KALSHI_API_BASE` default → `https://external-api.kalshi.com/trade-api/v2`
  (env-overridable); all fleets inherit via `mm.build_client()`.
- `place_order` sends `exchange_index=-1` (auto-route by ticker) through
  `create_order` → `_build_v2_order_body`.
- **Cancels needed the same routing** (found on the first restart: creates worked,
  cancels of shard-2 orders 404'd — which `cancel_order` treats as "already gone":
  phantom success, the quote rests until its 600s TTL, the next read re-surfaces it,
  infinite `already gone (404)` spam). Client `cancel_order` now takes
  `exchange_index`/`market_ticker` QUERY params; the bot wrapper passes `-1` + the
  order's ticker (explicit arg at every touch/updown/weekly cancel site, ledger
  fallback, legacy no-params only when no ticker is known). Amend/decrease untouched
  (IMM-only, shard 0) — thread the same params if a shard-2 bot ever amends.
- Tests: `test_place_routes_across_shards` + `test_cancel_routes_by_market_ticker`.

**Balances are per-shard**: $3,000 moved 0→2 on 9/1 via
`POST /portfolio/intra_exchange_instance_transfer` (amount in CENTICENTS; transfer_id
`d5a202e0-2c92-445f-8d70-ce5eaeb7f3fc`). Top-level `/portfolio/balance` stays the
cross-shard total (balance floors unaffected); `balance_breakdown` has the split.

**Restart with `restart_crypto_fleets.ps1`** (script gotchas now baked in: kill lists
from `lock_*.pid` + ParentProcessId ancestry, launchers killed BEFORE pythons so the
while-loop can't respawn mid-pass, only STALE locks deleted — an unconditional delete
raced a respawn generation on 9/1 and left 7 live bots lockless/singleton-unprotected
until an audit rewrote lock=status pid; the script now self-repairs locks at the end).
Post-restart verify: `placed` lines on current events; real `cancelled <id>` lines and
no `already gone (404)` spam after the first TTL-refresh wave (~7 min in); stable
`orders: N resting` (no cancel/re-place churn).

## THE FLEETS' OWN KEY SETTING (2027-01-01)

`CRYPTO_KALSHI_PRIVATE_KEY_PATH` (User), read from the registry at each start by
`crypto_touch_mm.build_bot_client` (all three fleets and the crypto email). Unset = the old login.
Set = the only key tried; a missing file, one without a `Kalshi-Key-Id:` line, or a key Kalshi
refuses stops the start (`start REFUSED` in the log). It moves the fleets to the second account:
MIRROR_RUNBOOK.md, Phase 2. Remove it + `restart_crypto_fleets.ps1` = the way back.

## INCIDENT 2026-09-30→10-01: shard 2 ran out of cash (all crypto fleets) + the guard

**What happened.** The $3,000 moved to shard 2 on 9/1 was all in positions by
9/30 ~18Z (shard 2 cash $0.0001; $1,565 of cost sat in SEP30 monthlies that
Kalshi still had not settled 9h after their 10/1 04:00Z close). From then on
every crypto order that needed fresh collateral came back **HTTP 400**, while
position-REDUCING orders kept going through (no collateral needed). The updown
fleet bounced ~15k orders an hour from 18Z; the touch fleet barely quoted in
the last days of September, so it only showed at the OCT31 rollover: 0 of
~26k BTC-MAX orders accepted between 04:16Z and the top-up. Nothing looked wrong:
the bots logged only "400 Bad Request" (never Kalshi's reason), `placed_today`
counted attempts, and the status line read "8/8 mkts quoted (40 quotes)". The
futile writes (~14/s fleet-wide) also coincided with IMM 429s rising from 0/day
to 133 in four hours. Jack moved $2,000 0→2 at ~13:26Z on 10/1; 330 touch
orders were resting on the next cycle.

**Hardening (`claude/crypto-hardening`, every fleet via the base class):**
- `place_order` returns accepted/refused, logs Kalshi's reason with the status
  (`http_error_detail`: `HttpError(400 Bad Request): {...}`), and counts refusals
  in `rejected_today`; `placed_today` now counts ACCEPTED orders only.
- The book line (`last_markets_line`, status `markets_line`) counts what is ON
  the book after the cycle — kept resting orders plus accepted placements —
  e.g. `0/8 mkts quoted (0 resting, 1 rejected, 39 held by cash guard)`.
- **Shard-cash guard** in `place_with_side_cap`: quotes that would ADD exposure
  (`new_risk_flags`: anything but a bid against a short / an ask against a long,
  up to the position less resting reducers) are held (a) while their shard's
  cash (`/portfolio/balance` breakdown, cached fleet-wide 30s as
  `cache_balance_shards.json`) can't cover this cycle's new-risk collateral, and
  (b) for 300s after Kalshi refuses a new-risk order for balance, or refuses 3
  with a 400/422 and accepts none (post-only crosses excluded). Reducing orders
  always go. Kalshi's balance does NOT net out resting orders (it read $2,000.00
  with 330 orders resting), so (a) only catches a dry shard and (b) the rest.
  Fails OPEN on unknown shards or a failed balance read. Logs `CASH GUARD ON/OFF`
  on transitions, a digest-only `shard_cash` alert on the way in, and status
  fields `cash_guard` / `rejected_today` / `held_today` / `last_reject`.
  Banner: `cash guard ON: ...`. Kill switch `CMM_CASH_GUARD=0`; tunables
  `CMM_CASH_GUARD_PAUSE_SECS` (300), `CMM_CASH_GUARD_REJECT_TRIP` (3).
- Digest: the balance shows the shard split, `!!` lines up top when crypto
  shard 2 is under `CMM_DIGEST_CASH_WARN` ($500) or any bot's guard is holding,
  and each fleet's health line names guarded bots and bots that had more
  refused than accepted orders yesterday (>= 20).
- The exact REST code of the 9/30 refusals was never captured (no body logged);
  `INSUFFICIENT_BALANCE_MARKERS` covers the documented spellings, the generic
  400 trip covers anything else. The next refusal's reason is in the logs.

**Top-up recipe (Jack runs it — a funds transfer):** `POST
/portfolio/intra_exchange_instance_transfer` with body
`{"source":"event_contract","destination":"event_contract","amount":<CENTICENTS>,
"source_exchange_shard":0,"destination_exchange_shard":2}`. `ExchangeClient.post`
sends `data=body` verbatim, so pass `json.dumps(body)`: a dict goes out
form-encoded and Kalshi answers 400 "invalid character 's' looking for beginning
of value" (nothing moves).

## INCIDENT 2026-08-09: concurrent bot GENERATIONS (all crypto fleets)

Standby wakes had been MINTING fleets: three generations of the monthly bots (spawned by
wake-respawns on 8/5, 8/6, 8/7) and two of the updown fleet ran CONCURRENTLY - stacked ladders
on the same markets for days. Root cause: **the v2.5 singleton stops a newcomer but never
evicts an incumbent.** When standby makes the incumbent's heartbeat look stale, the newcomer
takes over the lock and the incumbent keeps trading forever (it checks the lock only at
startup). TODO: incumbent should re-verify it still holds its lock each cycle and exit if not.

Detection recipe (how it was caught): status_*.json failing json.load with "Extra data"
(two writers interleaving the SAME .tmp file - atomic replace still lands a complete-JSON-
plus-garbage hybrid), status pid ALTERNATING between two live pids across reads, python count
~2x expected, python StartTimes clustering in generations. NB: fleet_health() silently drops
unparseable status files, so the digest UNDER-COUNTS bots during exactly this failure.

Cleanup pattern (cleanup_duplicate_bots.ps1): kill every bot chain INCLUDING task-owned ones
(python + cmd + powershell ancestors; spare IMM + shell ancestry), then let the watchdog
revive one clean chain per market (<=15 min) and TTL flush the stacked book. Killing only
pythons is NOT enough - orphan launchers respawn in 30s. Three orphan chains survived the
first sweep (their pythons were mid-respawn during the survey; pid-reuse also forges PPID
links, e.g. an orphan launcher appeared to be a child of the IMM bot) - verify afterward by
checking lock/status pids against task-owned chains and re-sweep.

Same day, unrelated: a brief AC unplug stopped ONLY the 7 updown tasks - they'd been
registered with Task Scheduler defaults (start-only-on-AC + stop-on-battery) while every
other KL task is battery-safe. Fixed via fix_updown_battery.bat (Set-ScheduledTask, safe on
running tasks); register_updown_tasks.ps1 now sets battery-safe flags AND refuses to run
while updown tasks are Running (re-registering live tasks orphans their chains - that is how
updown gen 2 was minted).

## Alerts & digest

- **Email only, to the sending Gmail (ALERT_EMAIL_FROM)** (Gmail push on phone). T-Mobile's email-to-SMS gateway
  is dead since 2026-06-29 — all repo bots were rerouted (`bcc4bee`). App passwords expire
  periodically; symptom is SMTP 535 in `digest-task.log`.
- **Only `divergence` emails immediately.** Everything else is digest-only. Removed by request
  over time: fill, breach, near-touch (7/5), then failsafe + shutdown (7/13 — fleet restarts and
  standby wakes were firing 16 emails at once).
- **Digest has TWO sections since 8/12** (same columns/format): "Monthly one-touch" and
  "Weekly above/below (KX*D)" — the weekly rows come from the updown bots' heartbeats
  (their events are discovered, not computed), the headline Fleet P&L is the grand total,
  and each fleet gets its own health line.
- **Daily digest, 7:00 AM ET** (bots roll counters 6 AM ET): HTML table sorted best→worst —
  **P&L$ (realized+unrealized), REAL$, UNREAL$, NET contracts, EXPO$** — plus fleet totals,
  balance, and a health line flagging any bot whose heartbeat is >30 min stale. Retries ~40 min
  if the machine is asleep at 7. Idempotent via marker files.
  `python send_daily_digest.py --test` sends immediately.

## Known gaps / candidate next steps

1. **VPS migration** — the only real reliability gap (laptop sleep, accidental closes).
2. **Incentive rewards**: `GET /trade-api/v2/incentive_programs` (public; `market_ticker`,
   `period_reward` in centi-cents, `target_size_fp`, `discount_factor_bps`, status filters).
   Kalshi samples the book at a **random instant every second**; score = size × distance
   multiplier (1.0× at BBO, discounted deeper, capped at target size); payout = your share of
   the pool. The fleet is nearly ideal for this. Currently **no programs on our 16 events**
   (they cluster on MENTION markets) — a digest line flagging new crypto programs would catch
   free yield.
3. Fees are not modeled (post-only maker flow; spreads dominate).
4. Meme-coin model risk is handled by standing down (>30c divergence) — those books are often
   one-sided or unquoted. Deliberate, not a bug.
5. ZEC-MAX periodically logs "no active markets" when every upside strike has touched. Healthy
   idle, not a failure.
6. Log filenames stamp the python **start** date; a bot running for days keeps appending to its
   start-date log. Check mtimes, not names.

## Weekly variant (`crypto_touch_mm_weekly.py`, v1.0 — built 2026-08-05, NOT deployed)

A weekly sibling of this bot exists. It **subclasses** `TouchMarketMaker` rather than forking
it: pricing, the order ledger, the caps, the fail-safe loop, alerting and the daily summary are
all this file's code. Only the measurement window differs, and that lives behind horizon hooks
added to `TouchMarketMaker` for the purpose (`window_start_utc` / `window_end_utc` /
`window_label` / `min_hours_left` / `skip_reason_for_fair` / `active_markets` /
`maybe_rollover` / `poll_interval` / `startup_event_and_sweep` / `status_dir` / `status_extra`,
plus the per-fleet class attributes `model_version` / `client_order_prefix` / `poll_secs` /
`max_position` / `max_event`). **The monthly fleet's behaviour is unchanged** — all 96 existing
tests pass untouched — but the extraction means a future fix to `run_cycle` benefits both.

- **There is nothing to trade yet.** Exchange-wide, exactly two series match this family —
  `KXBTCMAXW` and `KXDOGEMAXW` — and both have been dormant since **November 2024** (last
  events `KXBTCMAXW-24-NOV22`, `KXDOGEMAXW-24`). No weekly MIN series exists for any asset. The
  bot's normal state today is **idle**: it polls slowly, logs `no open weekly event`, places
  nothing, and starts quoting on its own the day Kalshi relists. `--discover` reports live ones.
- **Event tickers are DISCOVERED, not computed.** The two historical weeklies used two
  different, non-monthly conventions, so a formula would be a guess. Each cycle asks
  `get_markets(series_ticker=…, status=open)`, groups by event, and trades the **front week**
  (soonest window end still in the future). The window comes from those markets' own
  `open_time` / `expected_expiration_time`, so stub weeks and odd close hours just work.
- **Calibration differences** (all `CTW_*`-tunable): `min_hours_left` 2.0 (vs 1.0); a NEW
  deep-OTM stand-down at `fair <= 3c` (`CTW_SKIP_FAIR_BELOW_CENTS`) because driftless GBM
  *understates* fat-tailed touch probability over 7 days and the ask side of a 2c market risks
  ~98c to win 2c; caps 100/500 (vs 267/1667) as an unproven-market starting point — **raise
  only against a ledger**. Ladder spec is unchanged (5×10, 5c off fair, 2c apart, post-only,
  join-don't-lead).
- **Isolation is enforced and tested**: own env namespace (`CTW_*`, never written back onto
  `CMM_*` unless the operator sets one), own `client_order_id` prefix (`cmw-`, disjoint from
  `cmm-`), own heartbeat dir (`run-logs\crypto-touch-weekly\` — keeping weekly bots out of
  `send_daily_digest.py`'s `status_*.json` glob, which would otherwise price them with monthly
  tickers). The Kraken/Coinbase **cache stays shared** with this fleet on purpose (per-IP rate
  limits). `test_crypto_touch_mm_weekly.py` has 71 tests, including a `TestFleetIsolation` class
  that fails if the weekly bot can retune or impersonate the monthly one.
- Files: `crypto_touch_mm_weekly.py`, `test_crypto_touch_mm_weekly.py`,
  `run_crypto_touch_mm_weekly.ps1`, `run_crypto_touch_mm_weekly_hidden.vbs`.
  No scheduled tasks registered — deploy only once a weekly event actually lists.
- Also added: `ExchangeClient.get_events()` (additive; the weekly orphan sweep needs to list a
  series' recent events).

## Above/below variant (`crypto_updown_mm.py`, v1.0 — built 2026-08-05)

**BTC WEEKLY OFF since 2026-11-01** (Jack "take off btc weekly"): `NUM_LEVELS_BY_ASSET_CADENCE`
has `("BTC", "weekly"): 0`. The case: +$7 on 12,053 contracts lifetime, the tape replay of a
bigger ladder at ~$0, and most of the weekly's week-to-week swing. The BTC bot stays up: at zero
rungs it reads no books for the event and cancels anything still resting there. A
`DISABLED_ASSET_CADENCES` entry would instead leave BTC with no enabled tenor, so main() would
exit on `ap.error` and the launcher would respawn it every ~30s. Re-enable by removing the
entry (or `CUD_NUM_LEVELS_WEEKLY_BTC=3` for an emergency). Banner: `BTC weekly OFF (0 rungs)`.
The six alts are unchanged (3x1 @5c).

**WEEKLY 2x ON THE SMALL COINS since 2026-11-24** (Jack 2026-11-23: "do 1"):
- `CONTRACTS_PER_LEVEL_BY_ASSET_CADENCE` gives SOL, XRP, HYPE, BNB and DOGE weekly 2 contracts per rung (3x2 @5c).
- ETH weekly stays 3x1, and BTC weekly stays off.
- The case (fills 9/16-11/20, valued at settlement):
  - These five: 9 of 10 weeks up, +$28.9/week, sd $22.6, t 4.0, at 1-lot rungs with no cap hits.
  - ETH: +$2.1/week, sd $20.8.
  - The 11/01 tape replay put alts 2x at +$2-3/day.
- Caps are unchanged (80/400/800, $120 per event-direction, reduce-only 240, skew full 120). The five coins' worst week since 10/01 peaked at |net| 69 and $50 of risk (XRP 26NOV20).
- The place backstops (`place_with_side_cap`'s side and level caps) read `self.contracts_per_level`. `UpDownMarketMaker.__init__` raises that to the asset's largest rung across its tenors, and the ladder's own default is `base_contracts_per_level`.
- Banner: `SOL weekly 2 contracts/rung`.
- To revert one coin: `CUD_CONTRACTS_PER_LEVEL_WEEKLY_<ASSET>=1`, or drop it from `WEEKLY_2X_ASSETS`, then restart that bot.

**DAILY TENOR OFF fleet-wide since 2026-09-03** (Jack "turn off daily crypto markets.
keep weekly/monthly"): `DISABLED_ASSET_CADENCES` default is now `"*:daily"` — the `*`
wildcard disables a cadence for every asset (BTC's 8/23 solo off-switch subsumed;
env `CUD_DISABLED_ASSET_CADENCES` still overrides outright). Weeklies unchanged;
monthlies are the touch fleet. NB the 9/1 sync history-loss (see the sharding incident)
had silently DROPPED the 8/23 BTC off-switch and the 8/23 30-min pre-determination
stand-down floor from the branch — both cherry-picked back 9/3 before this change.
`restart_crypto_fleets.ps1 -Fleet updown` restarts just this fleet.

**LIVE PILOT (armed 2026-08-05, weekly tenor, all assets).** Settings per Jack: `--cadence
weekly`, ladder **3 x 2** (doubled from 3x1 on 8/10, caps 2x'd 40/200/400 -> **80/400/800**),
**3c off fair**, 2c apart, band **10-90c**, **8 markets/event**.
The offset went 5c -> 3c after the first live cycles showed us resting 5-6c behind a ~2c-wide
book — at 5c we would essentially never have filled.

**INCIDENT 2026-08-05 -> 08-08: the whole updown fleet died and stayed dead 3 days.** The seven
bots were launched fire-and-forget (`Start-Process wscript`), NOT as scheduled tasks, and the
watchdog filter only covered `KL crypto_touch_mm *-M*`. At 12:57:57Z on 8/5 all seven pythons
exited code -1 simultaneously (launchers respawned them); ~2 min later the entire chains died
mid-write — an external kill sweep, consistent with the monthly fleet's restart procedure,
whose structural sweep kills ANY python whose parent is cmd (the updown bots match). Nothing
restarted them, the 8/7 weekly settled unquoted, and the 8/14 weekly listed with nobody on it.
TTL cleaned the book (0 orphans); the settled weekly had **zero fills** in ~14h of quoting, so
nothing was lost — but auto-roll only works if the process is alive. Fixes: the watchdog now
also sweeps `KL crypto_updown_mm *` (run_watchdog_hidden.vbs), and the fleet must be run as
**registered scheduled tasks**, never bare Start-Process. Note for the restart procedure: the
structural python sweep WILL kill updown bots too — with tasks + watchdog they come back
within 15 min, but expect it. Registration is one elevated double-click:
`register_updown_tasks.bat` (idempotent; UAC-elevates itself, registers all 7 at-logon tasks
and starts them).

The 3x1 ladder bounds
resting size at 3 contracts per market per side — 48 contracts per asset if every level on both
sides filled (~$25/side at mid). The 40/200/400 caps are non-binding backstops at this size;
**the ladder is the pilot control — scale it and revisit the caps together.** Kill switch:
`python crypto_updown_mm.py --asset BTC --cancel-all`.
`test_crypto_updown_mm.py::test_ladder_is_the_live_pilot_shape` pins the deployed shape, so
loosening size has to break a test first.

Markets the one-touch fleet does **not** cover: `KX{ASSET}D`, "What will {ASSET}'s price be on
{date} at {hour} ET?" — 21 open events across 7 assets right now, far better quoted than the
monthlies.

**These settle on the TERMINAL price, not on a touch — and that is easy to miss.** They carry
`strike_type="greater"` and a `floor_strike`, *exactly* like the MAX one-touch markets, so
`crypto_touch_mm.py` parses them without complaint. Measured, `touch_prob` is **2.0–2.1×** the
true terminal probability at every tenor here: a market genuinely worth 31c prices at 62c under
the one-touch model. That would systematically overpay for YES and undersell NO across the whole
ladder with no existing guard catching it, because the numbers still look plausible. Hence a
separate module, a separate `terminal_prob()` (Black-Scholes N(d2), r=0, MC-validated to
<0.001), and a regression test pinning the two models apart.

- **Three tenors trade under one series**, classified by the event's own window (exchange
  metadata, not ticker convention): `hourly` ~1h (188 strikes on BTC), `daily` ~25h, and
  **`weekly` ~169h** — so a 7-day crypto market does exist; it is above/below, not one-touch.
  One bot quotes all selected tenors of one asset concurrently: `--cadence hourly|daily|weekly`
  (comma list), `both` (default), or `all`.
- **Live calibration, measured 2026-08-05** against real two-sided books (bid>0, ask<100,
  spread≤10c) across 7 assets — model fair vs book mid: hourly `MAE 2.7c` (n=24), daily
  `MAE 1.6c` (n=41), weekly `MAE 3.1c` (n=46). Mean error is −0.4 to −0.9c on every tenor, i.e.
  a small consistent bias below the market — worth watching, plausibly the driftless assumption.
  Thin books (a BNB hourly, MAE 13c) are caught by the 15c divergence stand-down.
  *Beware when re-measuring:* Kalshi reports `yes_ask_dollars=1.00` when there is **no** offer,
  so a naive "mid" of a one-sided book reads ~51c and fabricates huge errors. The bot is immune
  (it uses `external_best()` on the real orderbook), but a diagnostic script is not.
- **Volatility is horizon-matched**: 5m candles under 6h, 60m under 3d, daily beyond, each
  scaled to a per-day sigma and blended 70/30 with the daily estimate. A 1h market priced off
  90-day candles ignores the regime it expires into.
- **Near-money band only** (`fair` strictly between 10c and 90c, then the 8 nearest to 50c).
  Without it an hourly BTC event would need 188 orderbook calls per cycle.
- Caps 40 / 200 / 400 (market / event / **asset**, the last spanning all tenors). Bug found and
  fixed in dry run: draining the asset budget greedily in expiry order
  let hourly+daily consume all of it and the weekly quoted **neither side**; each event now gets
  an even share of the remaining budget with unused share rolling forward.
- Own env namespace `CUD_*`, own prefix `cud-`, own heartbeat dir `run-logs\crypto-updown\`.
  `test_crypto_updown_mm.py` has 58 tests; `TestFleetIsolation` asserts all three fleets'
  prefixes and status dirs are pairwise disjoint. **223 tests pass across all three suites.**
- **DOGE uses a different market shape.** Every DOGE rung across all three tenors (118 markets)
  is `strike_type="custom"` with `floor_strike=None` — same "$0.18 or above" payoff as the
  others, but the numeric strike exists only in the ticker suffix. Every other asset is
  `greater` with a numeric strike. Unhandled, DOGE priced 0 strikes and quoted nothing while
  reporting a healthy `36 strikes -> 0 quotable`. Now recovered from the ticker, but only when
  `yes_sub_title` independently confirms both the direction ("or above") and the number to
  within 1% — otherwise the market is skipped rather than traded on a guessed strike.
- **BNB and HYPE weekly books are empty** (bid 1c / ask 99c, nothing between). Join-don't-lead
  matches those extremes, so we rest one 1c bid and one 99c ask per market — free options
  (max loss 1c, hugely +EV if ever hit) but not market making. Real two-sided quoting is
  BTC / SOL / ETH / XRP.
- ZEC lists no `KXZECD` events (configured anyway; it idles).
- Files: `crypto_updown_mm.py`, `test_crypto_updown_mm.py`, `run_crypto_updown_mm.ps1`,
  `run_crypto_updown_mm_hidden.vbs`. Tasks `KL crypto_updown_mm {ASSET}` ×7 registered
  2026-08-08 (weekly cadence), watchdog-covered since 8/8, battery-safe since 8/9.
- **Daily tenor live 2026-08-14** (Jack "turn daily on live at 1/1/1 ladder"):
  cadence `daily,weekly`, with **per-tenor ladder overrides** (size + levels +
  offset tables, env `CUD_*_DAILY`) while weekly keeps its doubled 2/2/2 @3c. The
  side/level backstops in `place_with_side_cap` stay derived from the largest shape
  (6/side); the per-event ladder build enforces the tenor's shape.
- **Daily resized 2026-08-16** (Jack "daily crypto bot is losing"): first two
  settles −110.93, **−105 of it KXBTCD near-money strikes** picked off from both
  sides at the print (other six assets ±$2). Daily is now a **1/1 ladder (two
  1-contract rungs) 4c off fair** — the offset is the MINIMUM edge; join-don't-lead
  still caps at the touch, so the extra cent holds us 1c behind touches the 3c
  ladder used to join in the pick-off zone. Rolled out by killing the 7 pythons
  only (launchers respawn with new code; tasks never leave Running — the clean
  path for code-only changes). Banner shows `ladder 3x2 (daily 2x1 @4c)`.
- **Daily defenses 2026-08-17** (fill autopsy first: per-fill P&L by hours-to-close
  showed the bleed spread across the WHOLE day — worst 12–18h out, the overnight
  session — with the final hour actually positive, 3.3x heavier on the NO side,
  all of it BTC; i.e. drift/momentum against the driftless fair, not
  settlement-window gamma. All three daily-only; weekly/annual pinned untouched):
  1. **Inventory skew** — the QUOTING fair (never the divergence-guard fair)
     shifts against the event's net position, ±4c saturating at 25 contracts
     (`SKEW_BY_CADENCE`, env `CUD_SKEW_*_DAILY`). Short YES ⇒ both sides lift:
     stop re-offering cheap, bid toward buying back. **Event net is ACCOUNT
     net** — a manual position could otherwise pin the skew and thin the bot's
     edge to 0-2c while fading Jack's own bet (adversarial review), so the
     thinned side keeps ≥ `CUD_SKEW_EDGE_FLOOR` (3c) of edge: effective skew
     ±3c on BTC daily, ±1c elsewhere, plus a `skew_saturated` digest alert.
  2. **Momentum stand-down** — 1h log-return beyond 1.5×σ₁ₕ (σ_d/√24) blocks the
     FADING side (asks in an up-move) for 1800s past the last trigger
     (`CUD_MOMO_*`; heartbeat shows `momo_blocked`/`last_ret_1h`). The 1h-ago
     reference is the close of the latest **5m candle** that closed ≥1h ago:
     Kraken stamps candles with OPEN times, and an hourly-candle filter
     anchored the reference to the top of the CURRENT hour — a 0-60min window,
     blind after every boundary (adversarial review caught it; test pins the
     convention). |ret|>1.0 is treated as a data inconsistency (candle-vs-spot
     source slip) and ignored — a guard must never act on broken data.
  3. **Per-asset offset** — `KXBTCD` daily quotes 6c off fair
     (`QUOTE_OFFSET_BY_ASSET_CADENCE`, env `CUD_QUOTE_OFFSET_DAILY_BTC`); the six
     benign assets stay at 4c.
  Startup logs a `=== defenses: ... ===` line after the banner.
- **BTC daily to a SINGLE rung 2026-08-18** (Jack "do 1 only on BTC, keep 1/1 on
  others"): `NUM_LEVELS_BY_ASSET_CADENCE {("BTC","daily"): 1}` (env
  `CUD_NUM_LEVELS_DAILY_BTC`); daily default stays 2 rungs × 1. So BTC daily =
  one 1-lot quote per side at 6c min-edge with ±3c skew and the momentum guard;
  the other six = two 1-lot rungs at 4c with ±1c skew.
- **Weekly size test, 4 v 2 a rung** (Jack 2027-01-01 "Yes"): on the eight weekly
  expiries 2027-01-08 to 02-26 a random draw (`crypto_weekly_size_test.DRAW`) rests
  4 contracts a rung on 2 or 3 of SOL/XRP/DOGE/BNB/HYPE, the rest stay at 2; BTC and
  ETH are not in it, caps unchanged. Task `KL crypto-weekly-size-test` marks the P&L
  every 15 min: the 4-contract coins down $100 in total = everyone back to 2
  (`weekly_size4_off.txt`), and no good check in 3 h = 2 until one comes back. It
  emails the readout once after 02-26 (4 makes more a coin-week = all five to 4, a
  code change; else 2). Score now: `python crypto_weekly_size_test.py`. Off: create
  `run-logs\crypto-updown\weekly_size4_off.txt`, no restart.
- **Tenor-collision guard** (Jack 2026-08-14 "do not let it collide with weekly"):
  `select_events` drops any event whose end is within `TENOR_COLLISION_SECS` (300s)
  of a LONGER-tenor selected event's end — same settlement print, same bet, quoted
  once at the longer tenor's size. Concretely: Fridays the 5pm close IS the weekly
  event (no separate daily lists — verified live), Saturday's daily lists Friday
  ~5pm and quotes on its own print; and if Kalshi ever double-lists a Friday-close
  daily it stands down automatically. Generalizes to hourly (the 5pm hourly shares
  the daily/weekly print every day) should hourly ever be enabled.
  Switch applied via `enable_updown_daily.bat` (elevated): stop 7 tasks → kill
  surviving chains (status-file PIDs + cmdline sweep, claude.exe ancestries
  skipped) → re-register with `daily,weekly` → start → banners must say
  `cadence=daily,weekly` and `ladder 3x2 (daily 3x1)`.

## Annual variant (`crypto_annual_mm.py`, v1.0 — built 2026-08-13)

**3x since 2026-11-01** (Jack "3x"): ladder **3x3** (was 3x1); caps **120/600/1,200**
(market/event/asset); **$180** at risk per event and direction; skew full at **180**;
reduce-only at **360**. The v1.1 ratios to the event cap are kept.
- Evidence: a public-tape replay of 400 annual fill clusters. The median outside volume at or
  through our price within 2s was 61 contracts against our 1, and 3x size fills 2.4-2.8x the
  contracts.
- The extra fills mark at about +5-7c each: asks +14c, bids -7c.
- A deeper ladder adds little: 5x3 over 3x3 is +42 ask contracts in a 333-cluster replay,
  against +349 for 3x1 -> 3x3.
- Stop rule: back to 3x1 if the annual's marked P&L since the change falls below -$200, or the
  Dec 31 / Jan 1 settlement is negative.
- Re-decide the size before the 2027 events, which would sit for a year.

One bot per asset (8: BTC/ETH/SOL/XRP/DOGE/BNB/HYPE/ZEC) quoting THREE annual series
concurrently, with the model chosen **by series, never by strike_type**:

| series | product | model |
|---|---|---|
| `KX{A}MAXY` | "how high this year" — settles EARLY on touch | `crypto_touch_mm.touch_prob` (max) |
| `KX{A}MINY` | "how low this year" — settles EARLY on touch | `touch_prob` (min) |
| `KX{A}Y` | terminal end-of-year price (SOL: **`KXSOLD26`**) | `crypto_updown_mm.terminal_prob` |

Subclasses `UpDownMarketMaker` (multi-event plumbing, divergence guard, budget
sharing) which itself rides on the monthly bot's ledger/caps/fail-safe machinery.
What's new here:

- **Terminal rung shapes**: `greater` (T-rung upper tail), `less` (T-rung LOWER tail
  — new; YES = ends below cap_strike), `between` (B-rung buckets, floor+cap; fair =
  `terminal_prob(floor) − terminal_prob(cap)`, telescopes to 1 over a full ladder —
  pinned by test). Census 2026-08-13: 131 between / 16 greater / 7 less / 91 touch,
  **0 unpriceable** across all 245 open annual markets.
- **"annual" cadence** added to `crypto_updown_mm.classify_cadence` (window >
  `CUD_WEEKLY_MAX_HOURS` = 400h). Annual events run ~8700h from their January open.
- **YTD breach guard** (touch families only): a strike whose measurement window the
  year's realised extreme already crossed is settled money in settlement lag — never
  quoted (`breach` alert, digest-level). Window = the MARKET's own `open_time`
  (rules: measurement runs "from market issuance" — a rung listed in March is NOT
  touched by a February spike). Extremes = daily candles (in-progress candle
  included) + session live-price extremes + current spot. Caught a live one on day
  one: `KXZECMAXY-...-53000` open with YTD hi 537.37.
- **Model risk over ~5 months is the point of the guards**: driftless GBM understates
  fat tails badly at this horizon, so the 10-90c band + 15c fair-vs-mid divergence
  stand-down + join-don't-lead do the protecting. Observed on day one: our touch
  fairs sit consistently BELOW deep two-sided market mids (e.g. BTC MINY 44c vs 58c
  book) — where >15c apart, the bot stands down rather than take the view.
- **Account positions count toward caps**: the IMM's frozen KXBNBMAXY inventory
  (+25/−26/−13) shows up as `net=-14` on the BNB bot. Deliberate — caps bound the
  ACCOUNT per market. incentive_mm **blocklists all annual crypto series** as of
  2026-08-13 (same arrangement as MAXMON/MINMON; its yearly-pair allowlist entry
  retired). NB the running IMM picks that up on its next restart.
- Pilot: 3×1 ladder, 3c off fair, 2c apart, band 10-90c, ≤8 mkts/event, caps
  40/200/400 (mkt/event/asset), poll 60s, idle 600s, prefix `cay-`, env `CAY_*`,
  status `run-logs\crypto-annual`. Pinned by `test_crypto_annual_mm` (32 tests).
- Ops: tasks `KL crypto_annual_mm {ASSET}` ×8 via `register_annual_tasks.bat` (one
  elevated double-click; **refuses while tasks are Running** — 8/9 lesson), launcher
  `run_crypto_annual_mm.ps1` + hidden VBS, watchdog covers `KL crypto_annual_mm *`,
  digest has an Annual section (`fleet_entries(ANNUAL_STATUS_DIR)`).
- HYPE MAXY/MINY list nothing (idles). HYPE `KXHYPEY` prices all rungs <10c at its
  73%-annualized vol → correctly quotes nothing at pilot band settings.

## Quick commands

```powershell
# --- annual variant ---
python crypto_annual_mm.py --discover                       # all open annual events
python crypto_annual_mm.py --asset BTC --once               # dry run, one cycle
python crypto_annual_mm.py --asset BTC --cancel-all
python -m unittest test_crypto_annual_mm

# --- above/below variant ---
python crypto_updown_mm.py --discover                       # all open events, all tenors
python crypto_updown_mm.py --asset BTC --cadence all --once  # dry run, one cycle
python crypto_updown_mm.py --asset BTC --cancel-all
python -m unittest test_crypto_updown_mm

# --- weekly variant ---
# what weekly one-touch events are live right now (nothing, as of 2026-08-05)
python crypto_touch_mm_weekly.py --discover
python crypto_touch_mm_weekly.py --market BTC-MAX --once      # dry run, one cycle
python crypto_touch_mm_weekly.py --market BTC-MAX --cancel-all
python -m unittest test_crypto_touch_mm test_crypto_touch_mm_weekly

# fleet status
Get-ScheduledTask -TaskName "KL crypto_touch_mm *" | Select TaskName, State
# deliberate pause / resume one market (watchdog-proof)
Disable-ScheduledTask -TaskName "KL crypto_touch_mm DOGE-MAX"
Enable-ScheduledTask  -TaskName "KL crypto_touch_mm DOGE-MAX"
# emergency flatten one market's quotes
python crypto_touch_mm.py --market DOGE-MAX --cancel-all
# live health: heartbeats + P&L without emailing
python -c "import json,glob;[print(json.load(open(f))['market'], json.load(open(f))['updated_at']) for f in glob.glob('run-logs/crypto-touch/status_*.json')]"
python send_daily_digest.py --test
# tests
python -m unittest test_crypto_touch_mm
```

## Session history (what changed and why)

Built 2026-07-03 from scratch; went live the same day after a single 1-contract write-path
verification. Expanded to 8 assets, then to MAX+MIN (16 bots). Notable fixes, each driven by a
real incident: dead SMS gateway → email (also fixed 4 other repo bots); Modern Standby freezes →
power settings + wake grace; TTL death-loop after slow wake-up placement waves → per-send
expiration stamps; overlapping ladders → order ledger + hard caps; fleet-scale API throttling →
shared cache + startup jitter; alert storms → digest-only categories; accidental window closes
→ watchdog + windowless shims; two stale-code rollouts → PID-based restart procedure.
