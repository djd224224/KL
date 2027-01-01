# IMM analytics logging

What `incentive_mm.py` records for analysis, added 2026-09-06. Before this the
bot fetched fills, booked them into memory and dropped the dict; settlement —
where nearly all of its trading P&L lands, since it is a maker that almost
never closes a position — existed only as prose in a 1.1 GB stdout log.

Everything below lives in `STATUS_DIR` (`run-logs/incentive-mm/`, override with
`IMM_STATUS_DIR`). All JSONL files are one append-only file per UTC day, so a
day of any stream is one `bq load` or `pd.read_json(lines=True)` away.

**Kill switch:** `IMM_ANALYTICS=0` disables every JSONL sink at once.
`IMM_CYCLE_LOG=0` disables the two CSVs.

## Guarantees

Three rules hold for every sink, and they are why this is safe on a live book:

1. **No sink changes a trading decision.** Fills are booked into P&L *before*
   they are logged, so a broken analytics row cannot cost a fill.
2. **No sink raises.** Failures are swallowed.
3. **No sink floods the log.** A sink that fails mutes itself for the rest of
   the run after one line — on a live book a per-cycle failure would otherwise
   bury the trading messages that matter.

Every row carries `run_id` and `config_hash`.

## Streams

| File | Cadence | What it answers |
|---|---|---|
| `fills_*.jsonl` | per fill | realized edge, adverse selection, pad economics |
| `orders_*.jsonl` | per order event | fill rate, queue position, ladder shape, churn |
| `settlements_*.jsonl` | per settlement | where the P&L actually lands |
| `realized_*.jsonl` | per P&L change | per-market rent vs risk |
| `marks_*.jsonl` | 5 min, open positions | mark-out (`mark_cents`), MTM history (`last_cents`: Kalshi's last trade, the dashboard's valuation from 2026-11-10; also on rows 02:18-02:31Z 10/30, unused) |
| `selection_events_*.jsonl` | on decision change | why market X was not quoted |
| `selection_snapshot_*.jsonl` | hourly, all candidates | the counterfactual |
| `config_history_*.jsonl` | per run | which config produced which rows |
| `cycle_log_*.csv` | per full cycle | book panel + quote shape (34 cols) |
| `fastlane_*.csv` | per fast-lane cycle | same schema, 5s resolution |
| `book_depth/book_depth_*.jsonl.gz` | every book read | re-scoring ANY alternative ladder (since 2026-09-27) |
| `guard_skips_*.jsonl` | on guard change + hourly | why a managed market went quiet, and on what book |
| `floor_state_*.jsonl` | on member floor-state change | the hopeless clock and near-cliff, visible |
| `ws_stale_*.jsonl` | per stale-quote episode event | would a fast WS cancel have paid (2026-10-04) |
| `ws_sweep_*.jsonl` | per sweep-breaker trip | would pulling an event on a sweep have paid (2026-10-04) |
| `join_wait_*.jsonl` | per join-wait hold / join / gone | which better prices an at-ref rung waited on, for how long (2026-11-02) |
| `gap_scans_*.jsonl` | per gap scan (hourly, plus the 7:20 email) | every unquoted paying event, why, and its modelled $/day, all day long (2026-11-25) |
| `fair_marks_*.jsonl` | 15 min, outside the bot | each fair model's view beside the market's book: does the model beat the price (2026-11-26) |
| `fair_results_*.jsonl` | per settled market a model priced | the outcome those marks are scored on (2026-11-26) |
| `fair_raw_*.jsonl.gz` | hourly, when a file changed | the fair files of other shapes, kept whole for a later extractor (2026-11-26) |
| `toxic_halts_*.jsonl` | per pick-off and per halt | which maker fills were picked off, and what each side / event halt took out (2026-09-29) |
| `datacenter_counts_*.jsonl` | every Data Center Map read (~3 min a state) | each state's listed count over time, for the year-end fair (2026-10-01) |
| `openrouter_share_chart_*.jsonl` | per new chart snapshot (~15 min) | OpenRouter's share chart over time, past the fair file's 48h (2026-10-06) |
| `ca_shadow_*.jsonl` | per Carbon Arc candidate book, hourly or on change | what the empty-book rule (C) and the 1-99 band (D) would quote (2026-10-16; none since 11/26) |
| `back_of_line_*.jsonl` | per re-queue move | which rungs went to the back of their price's line, and how much size was behind them (2026-10-17) |
| `low_risk_*.jsonl` | when low-risk mode goes on, off, or sits out | which hours a day's results ran in the mode, its net against the loss line (`pnl`, `ref`), and how long each sit-out lasted (`until`, `outs`) (2026-12-18) |
| `risk_dry_*.jsonl` | per side state change, plus a 5-min summary | would dollar worst-case limits block or skew a side (dry, 2026-10-17) |
| `ca_settled_dry_*.jsonl` | per settled strike, every 30 min (family watch) | what a Carbon Arc settled-strike mode would rest and earn (dry, 2026-11-01) |
| `ws_tape_*.jsonl` | per taker burst, trip and held fill | other traders' sweeps on the public tape, and the pauses they set off (2026-11-01) |
| `twin_check_*.jsonl` | when a market's re-price changes | which rungs the twin check moved against their siblings' books (2026-11-11) |
| `heightened_*.jsonl` | per pull, trip, clear, fill, strike, actor | better prices shown and pulled around us: bait, measured dry (2026-11-14) |
| `alone_front_*.jsonl` | per trip | sides left holding the reference alone after the other offers left (2026-11-15) |
| `fair_hold_*.jsonl` | per pull | the orders pulled at once when a live-fair underlying stood aside whole (2026-11-15) |
| `ws_cand_*.jsonl` | per candidate-breaker trip or held fill | one name's big fill pulling that name's side in every state (2026-11-15), and in the person's other series (`linked`, 2026-12-22) |
| `natnom_floor_*.jsonl` | when a market's re-price changes | state-primary rungs moved to the national nominee price (2026-11-16) |
| `natnom_level_*.jsonl` | when the price a side is held at changes | state-primary rungs held near their own usual multiple of the national price (2026-12-29) |
| `psp_fair_*.jsonl` | when a market's re-price changes | presidential state winner rungs moved to their fair (2026-12-22) |
| `ws_group_*.jsonl` | per cross-event group-breaker trip or held fill | the group breaker's trips across events (2026-10-19) |
| `name_bid_cap_*.jsonl` | when a name's kept / trimmed / off counts change | which names the name bid cap trimmed or turned off (2026-11-16); `series` reads A+B when one person's bids in two series count together (2026-12-22) |
| `comp_hedge_*.jsonl` | per lock job and its orders | the complement hedge's locks (2026-10-29) |
| `ws_ogroup_*.jsonl` | per order-group create, fill, trigger, delete | Kalshi's own cancel-on-fill groups, by event (or series) x side: what tripped and when (2026-12-12) |
| `tox_ab_*.jsonl` | per unit opened, extended, closed; one row a start | the toxic-fill pause and halving: each fill or book move they acted on, and what it gave up (two A/Bs 2026-12-15 to 2027-01-01, with an arm; every unit since) |
| `natflow_*.jsonl` | per national-flow fire | a big YES sale on a national nominee market, and the state bids it held (2026-12-15) |
| `exchange_pauses_*.jsonl` | per exchange pause episode | when the exchange paused trading, and for how long (2026-10-29) |
| `bait_stops_*.jsonl` | per bait-fingerprint stop | the bait-fingerprint stop's firings (2026-11-06) |

### fills

One row per fill, carrying three joins that cannot be reconstructed later:

- **ledger** — `our_book_side`, `our_price_cents`, `our_remaining_before`,
  `is_pad`, `order_age_secs`, `client_order_id`: the order the fill hit, **as
  it stood when the fill hit**. Since 2026-10-04 they come from
  `_fill_join`, which keeps every version the ledger gave the order
  (placement, amend, restart adoption) for `FILL_JOIN_KEEP_SECS` (1800)
  after the order leaves the ledger, and is handed over at a restart. The
  row takes the version in force at Kalshi's fill stamp, with the fill's
  price (a maker fill trades at our resting price) settling an amend inside
  the stamp's second. Two columns ride along:
  - `join_src`: `ledger` (this run's record), `handoff` (the run before a
    restart handoff), `derived` (no record of the order -- a restart that
    handed nothing over, a taker order: `our_book_side` from Kalshi's
    side/action, every other join column null).
  - `our_left_before`: what was left of the order just before this fill,
    i.e. `our_remaining_before` (the size as we last set it, not reduced by
    fills) less the order's earlier fills on that version. `count >=
    our_left_before` = the fill took the rung. A poll's batch arrives newest
    first and is registered whole before any row is written, so the order is
    right. Null when the version was set after the fill (an adopted order's
    gap fill with nothing handed over); `our_remaining_before` is then null
    too.

  **Rows before 2026-10-04 (from 9/6):** 29-48% of maker fill rows a day
  carry no join. The ledger let the order go before the next fills poll
  booked its fill: `_merge_ledger` dropped an order the resting read no
  longer held (it filled out), a cancel or amend of it got 404/409, our own
  cancel pulled what a partial fill left, or a restart started the ledger
  empty. On 10/4 to ~22:00Z: 87 / 26 / 23 / 93 of 231 unjoined rows (the 93 = 51
  adopted orders dropped the same ways + 42 restart-gap fills). They are
  mostly the fills that took the whole rung, so use Kalshi's side/action for
  the side (exact on every joined row) and count an unjoined row as
  full-rung. ~8% of the JOINED rows (37 of 489 on 10/3-10/4) carry a price
  and size set by an amend AFTER the fill. Every fill's `order_id` joins to
  a `place` row in `orders_*.jsonl` (100%, using day N and N-1), and
  replaying that order's `place` + `amend` rows up to the fill's `ts`
  recovers its resting price.
- **panel** — the book from the last cycle read (`ext_bid`, `ext_ask`,
  `yes_depth`, `no_depth`, `target`, `est_frac`, `qual_sides`,
  `pool_per_day`). A fill arrives one cycle *after* the read that produced the
  order it hit, so the cached panel is the correct context — and it costs no
  API call.
- **position** — `pos_before`/`after`, `avg_before`/`after`, so a fill is
  classifiable as opening, adding or reducing without replaying the tape.

### orders

`kind` ∈ `place` | `reject` | `uncertain` | `amend` | `cancel` | `gone`.

Two distinctions prose could not express, and both matter for a denominator:

- `uncertain` vs `reject` — an ambiguous timeout may have left a live untracked
  order, so it must be *excludable* rather than silently counted as unfilled.
- `gone` vs `cancel` — an order that vanished before we could pull it (404/409,
  i.e. filled or expired) is not one we chose to cancel.

`ticks_from_touch` is signed on our own side: positive = resting behind the
touch, negative = inside it. Cancels carry a `reason` (`cancel_all` /
`market_cancel` / `stray_unmanaged` / `requote_diff`) and `rested_secs`.

### selection

`selection_events` fires only on a *change*, which is what makes an incident
reconstructable — both times this bot silently benched hundreds of markets, the
state had to be recovered from prose after the fact. `selection_snapshot` dumps
every candidate hourly with its modelled yield, which is the only thing that
makes the counterfactual possible: realized credits on what was kept against
modelled yield on what each cut reason dropped.

Decisions: `selected`, `manual`, `book_unreadable`, `no_new`, `hopeless`,
`rate_floor`, `zero_yield`, `payout_floor`, `event_top_n`, `finecon_top_n`,
`scan_top_n`, `budget`, `gone`, plus any `_screen()` reason.

**Decision inputs (since 2026-09-27).** Selection rows also carry what each
floor rule looked at, so a rule change can be replayed rather than guessed:
`banked` (this program period), `period_base`, `period_start`, `floor_bar`,
`projected_total`, `reaches_min_raw` (before near-cliff can flip it) and
`reaches_min`, `peak` and `peak_age_s`, `qdays`, `est_total`, the hopeless
clock (`hopeless_since`, `sub_bar_secs`), `rate_bar` / `rate_est` (the $/day
the bar compares: the schedule-weighted floor rate since 2026-09-27) /
`rate_proj`, `exempt`
(the tier that bypasses a floor), `near_cliff_armed_ts`, `est_frac`,
`est_hour_mult` / `nc_size_mult` (`null` = the estimate never ran at a
multiplier), `floor_by_mult` (`[[mult, weight, $/day], ...]`; `null` = the floor
is the live estimate; a row whose per-side multipliers are not 1 -- the Carbon
Arc late-month cut, the bid-only quake family -- carries them as two more
entries, `[mult, weight, $/day, bid_mult, ask_mult]`, and the matching
`floor_mult_profile` token is tagged, e.g. `1/b0a0.5:0.210`), `cutoff`,
`program_end`, and `screen_waived` (the sticky waiver that kept a member). Fields only appear on candidates that reached pass
2. Selection rows never lose their existing keys: the email that reads them
substring-matches `"decision": "selected"` and `"is_scan": true`.

### book_depth

One row per book the bot reads -- managed markets every full cycle,
candidates every universe refresh -- with the **raw** Kalshi `orderbook_fp`
arrays (sub-penny exact; `orderbook_levels` floors and merges, so it is
lossy) plus our own resting size per exact level. Kalshi serves no historical
orderbook, so this is the only way to re-score a different ladder shape, size,
depth curve or sub-penny snap later. Read it with `imm_book_depth_read.py`
(`iter_day`, `competitor_levels`); plain `gzip.open` works too but raises on a
truncated tail member. Managed rows join `cycle_log` on `(cycle_ts, ticker)`.

- `unit` is `dollars` for the book arrays; own size is in **cents**
  (`own_yes_cents`, `own_no_cents`). Our ask at YES `p` is a NO bid at `100-p`.
- `own_src`: `resting_read` (managed; this cycle's exchange read, empty for
  an event an earlier sibling's event-wide cancel pulled this cycle) or
  `resting_prev_cycle` (candidate; one cycle old). For a market we quote,
  prefer the managed row.
- Sampled: ~every cycle for managed books, ~every refresh for candidates,
  against Kalshi's per-second reward snapshot. Re-scoring is still an
  estimate, and there is no trade tape or order identity in it.
- Dedup on read by `(ts, ticker, source)`.

### guard_skips

A market that an in-loop guard skips writes **no** `cycle_log` row that
cycle. These rows record which guard, what it judged (`inputs`), and the book
it judged. `kind`: `enter` (a guard starts holding a ticker, or it moves to
another guard; `prev` = the old one), `clear` (evaluated clean again;
`managed=false` means it left the book, and then the book fields are null),
`snapshot` (hourly, every held ticker), `cycle` (hourly counts per guard with
`n_managed` as the denominator). The key is `(ticker, guard)`, so input drift
while a guard holds shows only in the hourly snapshot. After a restart every
held guard re-emits `enter` with `prev=null`, which does not mean a new
episode.

Guards: `manual_grace`, `manual_yield`, `scan_evicted`, `cutoff_passed`,
`aaa_blackout`, `astest_window` (an AS family outside its quote window: MLB
next team's 00:00-07:00 ET nights, VoteHub's), `closing`, `breaker_cooldown`, `event_fill_tripwire`,
`scan_fill_tripwire`, `fill_burst`, `blind`, `event_depth_trip`,
`event_depth_hold`, `one_sided_breaker`, `scan_mid_tripwire`, `move_breaker`,
`crossed`, `wide_spread`, `band_both_out`, `cannot_qualify`, `rain_fair`,
`cutoff_extra`. Several are dead under the live env (breakers off, scan
tripwires at 0, `MAX_JOIN_SPREAD_CENTS=99`) and will simply never appear. A test
fails if a new `continue` is added to the quote loop without a row.

### floor_state

Members only. A member under the floor bar keeps decision `selected` while its
hopeless clock runs, so `selection_events` never showed the clock starting,
resetting, being carried by near-cliff, or the size boost arming. A row is
written when `(reaches_min_raw, reaches_min, near_cliff_boost_armed)` changes,
with `prev_state` and the full decision inputs. Its own file, so
`selection_events` still means one row per decision change.

### gap_scans (2026-11-25)

Written by `imm_quote_gaps.archive_scan` at the end of every
`classify_and_estimate`: the dashboard's hourly scan (`source` "scan") and the
7:20 email ("email"). There is one line per scan: `ts`, `source`, the scan's
scalar `ctx` (books read, batch calls, unestimated pool, ...) and `rows`, one
per unquoted paying event (`event`, `series`, `n`, `n_est`, `pool` $/day, `est`
$/day or null, `yld`, `reason`, `end` epoch). A line is about 100 KB, about 3 MB
a day.

The daily review adds up the ET day (`imm_review.whole_day_misses`). Each scan
stands for the time to the next one, capped at 2h. This catches pools that ended
before the 04:30 morning scan. `IMM_GAPS_ARCHIVE=0` stops the writes, and
`IMM_GAPS_ARCHIVE_DIR` moves them (tests). The files are gzipped after 35 days
with the other text sinks (see "Retention" below). The review reads the `.gz`
through `imm_logfiles`, so a re-run for an old day adds up the same day.

### fair_marks, fair_results, fair_raw (2026-11-26)

The bot logs no fair values, so until now nothing could say whether a model's
fair beat the market's price. `imm_fair_marks.py` runs outside the bot and is
read-only on it: Task Scheduler `KL imm fair-marks` (`register_imm_fair_marks.ps1`)
runs it every 15 minutes. It reads every `*_fair*.json` in `STATUS_DIR` and
writes:

- **`fair_marks_<UTC day>.jsonl`**, for:
  - the files of the standard shape (`markets` -> ticker -> `p` or `fair`; 15
    files and 4,852 markets on 11/26). A file of that shape with nothing
    priced right now (ERCOT past its cutoff, Trump mentions between
    speeches, Pokemon unmapped) is a family with 0 markets, not a raw file;
  - and, since the bot view (below), ten files of other shapes: 1,157
    markets on 11/26.
  - **When:** a row lands when the fair moves 1 point or more, when the mid
    moves 1c or more, or after 30 minutes (an hour without a book).
  - **Fields:** `ts`, `family` (the file name less `_fair`), `ticker`, `p`
    (the YES probability, 0-1), `src_ts` (the model's own stamp), `bid` and
    `ask` (cents; an empty side is null), `book_ts`, and `book_src`:
    - "cycle": the bot's cycle log, at most 20 minutes old;
    - "api": Kalshi's top of book, read hourly for the markets the bot is not
      cycling;
    - null: no book.
- **`fair_results_<UTC day>.jsonl`:** a market's result once it has settled
  (`ticker`, `family`, `result` yes/no, `close_ts`, `status`). The result is
  looked up when the market leaves its model's file (every 6 hours, for up to
  14 days), or seen in the hourly reads.
- **`fair_raw_<UTC day>.jsonl.gz`:** every fair file not of the standard
  shape (Vercel, Carbon Arc, OpenRouter, the temperature grids ...), archived
  whole when it changes. This happens at most hourly, for files up to 3 MB.
  It keeps what the marks drop (mu, sigma, the error sample), and the history
  of the files nothing prices yet.
- **`fair_marks_state.json`:** the last mark per market, the result lookups,
  and the last run (`python imm_fair_marks.py status`).
  - Each run appends a one-line summary to `fair-marks-task.log`.
  - A run that crashes, or reads no fair file, writes a `FAILED` line there.
    The review's task-log scan reports that line.

**The bot's view (later on 11/26).** Ten files price a distribution or an
event, not each market: Carbon Arc's mu and sigma per series, OpenRouter's per
event, Vercel's error sample, and the temperature and YouTube writers'
events. The bot turns them into a market's YES probability with its own
functions, so the task imports the bot's module the way
`imm_model_coverage.py` does (`imm_quote_gaps` first, which mirrors the
launcher's env) and asks those functions.
- **Which markets:** the tickers of the bot's newest hourly
  `selection_snapshot` (about 4,300 candidates) and of the cycle log. The
  temperature and YouTube families also price the markets their own files
  list.
- **When a market is priced:** when the bot's fair function returns a fair
  (`ca_fair_p`, `or_fair_c`, `rain_fair_p`), or when its gate passes with no
  book given. These include `share_gate_reason`, `vercel_gate_reason` (the
  MODEL, `vercel_fair_p`, not the blend with the book's mid), the
  temperature gates and the YouTube gates. A stale read, a decided strike, a
  live period or a complete window gets no mark, because the bot uses no fair
  there.
- **Checked on 11/26:**
  - 866 Carbon Arc and 9 OpenRouter markets, re-derived from the raw JSON
    with no bot code, matched exactly.
  - 107 Vercel fairs the running bot logged in `guard_skips` were within
    0.72c; 75 were identical. The rest were strikes whose file was rewritten
    after the bot logged them.
- **Not priced, so raw only:**
  - gasbuddy (retired);
  - Carbon Arc's array shadow;
  - the per-city rain dailies. The station each one's rules name is learned
    by the running bot, so only the KXRAIN dailies are priced.
- **Safety:** the bot's globals each pass sets (the file path, the loaded
  state) are put back after it. A failure writes `bot view <family> FAILED`
  to the task log, and the standard families' marks still land.
  `IMM_FAIR_MARKS_BOT_VIEW=0` turns off this step alone. Tests never import
  the bot (`imm_quote_gaps` would change the env for the rest of a test run),
  so they hand `run()` a fake.

**Size:** the first run wrote 4,852 marks (1.0 MB). After that it is
ESTIMATED at 30-35 MB a day, and about 6 MB a day more with the bot view
(ESTIMATED: ~1,160 markets, mostly hourly rows). Nearly all of it is the 30-
and 60-minute repeats. The review's data-health table measures it daily.

**Scoring:** the review scores every model on these files
(`imm_fair_scorecard.py`, evidence section 13) three ways:
- Brier skill against the mid at settlement;
- convergence over the day;
- the edge on our own fills.

The scores accumulate in `daily_review/moat/model_scores.jsonl`, which is
backed up to BigQuery.

**Stop and retention:** `IMM_FAIR_MARKS=0` stops the writes. `fair_marks` and
`fair_results` are gzipped after 35 days with the other text sinks.
`fair_raw` is already gzip.

### A refused Carbon Arc feed: no raise, no write, one line a day (2026-12-10)

Review R-261209-07 (Jack 2026-12-10: "do the housekeeping"). Every one of the
33 fair files above is written by a refresher thread INSIDE the bot: it
imports its writer module once, so a change to a writer takes effect only
when the bot restarts.

**carbon_arc_fair** (thread `ca-fair`). The subscription ended 12/06 (Jack
12/07: keep the families quoting). Each sweep 401'd and raised, so the bot
logged `! ca-fair refresh failed` on each of its ~7 starts a day. Because the
file was never rewritten, each sweep (every 2 min) also re-read Kalshi's
whole series catalog once the map's 24 h TTL ran out on 12/06. Now a 401 or
403:
- is remembered in `carbon_arc_feed_auth.json`;
- makes the sweep return with NO WRITE. `carbon_arc_fair.json` stays exactly
  as the last good sweep left it (12/05 19:33Z on the box), and its reads stay
  stale to the bot. Nothing quoted changes: the band gate has been off since
  11/07. The post-read holds, the ad-spend scheduled hold and the array leads
  all need a fresh file, and lapsed by 12/06;
- leaves one probe an hour (`IMM_CA_AUTH_RETRY_SECS`), with no catalog read,
  or one at once when `~/.carbonarc_feed.json` changes;
- logs one line per ET day: `! Carbon Arc refused the feed` the first time,
  then `Carbon Arc feed still refused` once a day. A probe that gets through
  logs `feed accepted again` and the sweep runs as before.

The bot also hands the writer `fair_family_admitted`: the quote loop's
`_blocked` on the `<series>-X` family probe. While no series of the map
passes, the sweep reads and writes nothing and logs one idle line a day
(`carbon_arc_refresh_idle.json`). The Carbon Arc families that quote (card
spend, foot traffic, ad spend, the arrays) pass it, so today it never fires.

Neither state file has "fair" in its name, so the fair log never reads them.
The bot's own `ca-fair refresh: 0 series` line still prints once per start:
it is not an error line. **Kill switch** (launcher env, so a restart):
`IMM_CA_FAIR_FORCE=1` reads Carbon Arc every sweep and raises a refusal to
the bot, as before.

**gasbuddy_fair** (thread `gb-fair`) is NOT changed. It keeps reading
GasBuddy and writing `gasbuddy_fair.json` and `gasbuddy_live.jsonl`, as the
11/16 fuel cut chose. The live log has been kept on purpose since the 10/01
gas trial, and its reads still succeed. An idle for it was built and taken
back out before landing (branch `claude/review-r-261209-07`, c87da4f): no
read and no write while no gas or diesel series is admitted. It is
available, not wired; whether to stop the log is Jack's call.

**The sweep (12/10, read-only):** the 33 writers of the files the fair log
read at 12:56Z, each a bot thread, against seven days of bot logs (12/03-12/09)
and the newest selection snapshot.
- 2 found:
  - `ca-fair` can only fail (fixed above);
  - `gb-fair` feeds no quoting family (left to Jack, above).
- No other writer's feed is dead. Some log errors from feeds that work:
  - approval-fair's Google News read hits 429 rate limits 19-66 times a
    day, out of about 720 tries (one every 2 min, by the code), and logs
    every failure. Its family quotes.
  - precip-days and snow-days had one mesonet timeout spell.
  - or-fair had one OpenRouter 500 on 12/06.
  Left as they are.
- Three run for a family that does not quote, each by design:
  - `share-fair`: the OpenRouter share family has been blocklisted since
    10/09. The blocklist entry was chosen over `IMM_SHARE_FAIR_ENABLE=0`
    to keep the refresher and its archives running for scoring.
  - `yt1-fair`: runs in shadow mode.
  - `ytw-fair`: its thread stopped with the pilot (`YTW_ENDED`, 11/10). Its
    file has not changed since.

### ws_stale (2026-10-04)

One row per event of a stale-quote episode: a resting rung the WebSocket
stale-quote check found strictly ahead of the external touch, on two looks
at least 1s apart (dry in shadow; the cancel itself with IMM_WS=on +
IMM_WS_FAST=1). `ev` is one of:

- `flag`: the episode opens, once per order and price. It carries `mode`
  (dry/live), `ticker`, `order_id`, `side` (bid/ask), `px` (our YES cents),
  `rem`, `age_s` (since placed), `ahead_s` (since first seen ahead), `phase`
  (cycle = the in-cycle check caught it, idle = between cycles; flags before
  the evening of 10/4 carry none),
  `ext_bid` / `ext_ask` (the external touch in cents, our own size taken
  out), `gap_c` (cents ahead of it), `yes` / `no` (the WS book's best 60
  levels as [cents, qty], deep enough to re-run the reward model) and `ours` (our orders on the market, as [side,
  cents, remaining]).
- `clear`: the touch came back level with or past the rung, so a fast
  cancel would have pulled it for nothing. It carries the new `ext_bid` /
  `ext_ask`.
- `amend` (`new_px`) / `cancel`: the cycle repriced or pulled it. A fast-path
  cancel carries `by: "fast"`.
- `gone`: it left the book with no cancel or amend of ours: filled out, or
  expired. Its fills are in `fills_*.jsonl`, by `order_id`.
- `narrow` (2026-10-08, IMM_WS_FAST_MIN_GAP_C > 0): the episode reached the
  narrow gate's gap -- the moment the gated fast cancel goes (`mode` live)
  or would go (dry). Once per episode, and NOT an end: the episode closes
  with one of the rows above. It carries `gap_c`, `min_gap_c`,
  `since_flag_s` and `phase`.

Every end row carries `stale_s` (seconds since the flag). A cycle's `amend` /
`cancel` / `gone` row is stamped with that CYCLE's start time, so its
`stale_s` runs short; the exact amend / cancel time is the order's row in
`orders_*.jsonl` (ws_stale_score.py uses it). An episode can stay
open across a restart, because the new process starts with none. The check
runs only between cycles (the ~10s idle), so a rung that went stale
mid-cycle is flagged at the next idle. `ws_stale_score.py` turns a day of
rows plus the fills and cycle logs into the verdict on a fast path.
`IMM_WS_STALE_LOG=0` turns this file off.

### ws_sweep (2026-10-04)

One `trip` row per event the sweep breaker trips (SWEEP_BREAKER dry / on).
The trigger is a maker WS fill that took all that was left of our order. Each
row carries:
- `mode`, `event`, `ticker`, `order_id`, `side`, `px` (YES cents);
- `count` and `rem_before` (the fill and what was left of the order);
- `fill_ts` (Kalshi's), `trade_id` and `hold_s`;
- `pull`: our other resting orders in the event that the trip pulls (on) or
  would pull (dry), as [ticker, order_id, side, cents, remaining].

ws_stale_score.py scores the dry trips: our fills in the event inside
(trip + 2s, trip + hold], marked out, against the event's modelled reward
for the hold. `IMM_SWEEP_BREAKER=off` writes nothing.

### toxic_halts (2026-09-29)

Written by the toxic-flow halt (`incentive_mm._toxic_confirm`, TOXIC_HALT). A
non-pad maker fill is judged TOXIC_CONFIRM_SECS (300s) after it against the
market's mark from that cycle; 5c or more against the fill is a pick-off.
`kind` is one of:

- `pickoff`: `ticker`, `event`, `side`, `fill_px`, `fill_ts` (Kalshi's),
  `mark` (cents, at the check) and `exempt` (a mention, election-night or
  no-halts series: written, never halts). `ts` is the check, not the fill.
  From 2026-12-17 also `count` (contracts filled; 0 for a fill queued before)
  and `cash_usd` (count x the cents against it / 100).
- `pickoff_cash` (2026-12-17, R-261216-01): a fill under the 5c bar whose
  `cash_usd` reached TOXIC_PICKOFF_USD ($250): the same fields as `pickoff`.
  It counts toward neither the side rule's 2 pick-offs nor the event rule.
- `side_halt`: the 2nd pick-off on one side inside 24h halts that side for
  30 min: `until`, `pickoffs`, `window_secs`, and `est_per_day` (half the
  market's estimated reward: what the halt gives up). From 2026-12-17 ONE
  pick-off whose cash cost reached TOXIC_PICKOFF_USD halts it at once: that
  row adds `rule: "cash"`, `cash_usd` and `count` (not in the toxic-pause
  A/B's families while that A/B ran, to 2027-01-01; `IMM_TOXIC_PICKOFF_USD=0`
  off).
- `event_halt`: pick-offs on 2+ markets of one event inside 60 min halt the
  whole event for 30 min: `markets_picked`, `pickoffs`, `window_secs`,
  `markets_halted`, `est_per_day` (the event's selected markets). The monthly
  TRUMPSAY quick halt writes this kind too, with `rule: "twk_say"` and `why`.

**Size:** 3-11 KB a day (11/21-11/27). 11/27: 25 rows (20 pick-offs, 4 side
halts, 1 event halt).

**Readers:** `send_imm_toxic_halts.py` (the 7:15 ET email, task "KL imm
toxic-halts"; it keeps each day's profit in `toxic_halts_profit.json`, which
is not a sink), `imm_risk_controls.py` (the 7:00 email's risk block),
`imm_dashboard.py`, and the review (`sec_adverse`, and watch W-261126-03,
which counts every row, pick-offs included). `IMM_TOXIC_HALT=0` stops the rule
and its rows.

### datacenter_counts (2026-10-01)

Written by `datacenter_fair.write_fair_file`, which the bot's `dc-count`
refresher thread runs every IMM_DC_REFRESH_SECS (180s) for DC_STATES (AZ, CA,
FL, GA, NY, OH, PA, TX, VA) plus any state with a live program (Jack
2026-10-01: "start the logger so we can hone the fair value"). It is NOT
written through `_sink`: no `run_id` / `config_hash`, `ts` is an ISO string,
and `IMM_ANALYTICS=0` does not stop it. `kind` is one of:

- `read`: `state`, `count` (the page's "We currently have N data centers
  listed" line, which settles), `title_count`, `operators`, `markets` (the
  page's market count) and `ms`;
- `error`: `state`, `err`. The gate's entry then ages out of DC_TTL_SECS and
  the state stands aside;
- `detail`: `state`, `count`, `geo_sum`, `geos` ({market slug: count}; it does
  not always add up to `count`) and `stats` (Data Center Map's operator and MW
  figures). Written on a state's first read of the UTC day and whenever its
  count or breakdown changes.

Since 2026-12-26 it is also what the fair value's short-horizon terms were fitted
on (`datacenter_fair.py`, THE FAIR VALUE; `python datacenter_fair.py backtest`
re-scores them on this log). The fair itself is in `datacenter_fair.json`
("markets"), which the fair snapshotter marks beside the book.

**Size:** 0.56-0.57 MB a day (11/21-11/27). 11/27: 4,050 `read` rows (9
states) and 21 `detail`.

**Readers:** `datacenter_fair.py backtest`, by hand. No switch stops the log alone: the refresher
runs while `IMM_DC_GATE_ENABLE` and `IMM_DATACENTER_ALLOW` are on, and the gate
off quotes the family blind.

### openrouter_share_chart (2026-10-06)

Written by `openrouter_share_fair.write_fair_file`, which the bot's
`share-fair` refresher thread runs every IMM_SHARE_FAIR_REFRESH_SECS (300s;
120s while a feed has stalled). One row each time OpenRouter's market-share
chart shows a new `cachedAt`. It is NOT written through `_sink` (no `run_id` /
`config_hash`; `IMM_ANALYTICS=0` does not stop it), and the file's day is the
snapshot's `cachedAt` in UTC, not the write time. A row: `t` (the chart's
`cachedAt`, epoch s), `x` (the first day of the week the chart is counting)
and `ys` (each author's week-to-date requests, as the chart gives them).

The fair file keeps only the last 48h of snapshots (`chart_hist`), too little
to fit the run rate or to score the fair; this keeps every one.

**Size:** 27-44 KB a day (11/21-11/27); 94 snapshots on 11/27.

**Readers:** none (only the writer's test). `IMM_SHARE_ARCHIVE_DIR=` (empty)
turns it off; the default is STATUS_DIR.

### ca_shadow (2026-10-16)

Written by the bot's `_ca_shadow_note`, from `_estimate_candidate_yield`
(Jack 2026-10-16: "build B2, C and D in shadow mode"). Every Carbon Arc book
the universe refresh reads goes to `ca_shadow_proposals`, which says what two
rules WOULD quote; nothing is placed. A market is logged once per
CA_SHADOW_LOG_SECS (1h), or sooner when its proposal changes. It is NOT
written through `_sink`: no `run_id` / `config_hash`, `ts` is an ISO string,
the keys are sorted, and `IMM_ANALYTICS=0` does not stop it. A row:

- `ticker`, `src` (the fair: `live`, else the array's shadow read
  `array_shadow`), `fair_lo` / `fair_hi` (the fair band, YES cents), `bid` /
  `ask` (the external touch), `band` (the member price band), `depth` ([YES,
  NO] contracts), `target`, `pool_day` ($/day);
- `C`, the empty-book rule (a placeholder-only book; one tick inside each
  touch the fair clears by IMM_CA_SHADOW_TOL_CENTS, 3c): `sides` and `by_size`
  ({"200", "1000": `share`, `usd_day`});
- `D`, the 1-99 band (a touch outside the member band but inside 1-99, joined
  at the series' size on the side the fair clears): `sides`, `size`, `share`,
  `usd_day` and `eligible` (the program started on or after 2026-11-01).

It answers whether either rule would have paid, before either goes live.

**Size:** 1-45 KB a day (11/21-11/26; `D` rows only). No row since 04:46Z
11/26, and no failure line in the bot logs since; the cause is not checked.
No files 10/28-11/01.

**Readers:** `imm_ca_shadow_report.py` (on demand). `IMM_CA_SHADOW=0` turns it
off.

### back_of_line (2026-10-17)

Written by the bot's back-of-the-line pass (`_back_of_line_move`,
BACK_OF_LINE; Jack 2026-10-17: "Build 7, back of the line."). Kalshi fills a
price level oldest order first, so a rung at the front of a level with other
makers' size behind it is the first thing a small taker hits. Every 60s the
cycle plans; between cycles the bot reads the queue positions and, for each
whole-cent, non-pad rung with at least 20 external contracts (and 25% of the
level) behind it, amends +1 contract (Kalshi re-queues it at the back) and at
once -1. One row per move:

- `ts`, `mode` (`on`, the default, or `dry`: logged only), `ticker`,
  `order_id`, `side`, `px` (YES cents), `rem` (its size);
- `ahead` (Kalshi's contracts ahead of it), `ext` (the external contracts at
  its price: the WS book less our own), `behind` (`ext` - `ahead`);
- `bumps` (the order's earlier moves this run), `plan_age_s`, and with `on`,
  `ok` (the +1 went) and `restored` (the -1 went).

It answers how many fills our place in the line costs us; Kalshi's queue
reads are the only record of where our orders stood.

**Size:** 9.6-29.1 MB a day (11/21-11/27, median 20.8 MB; 26-29 MB since
11/25). 11/27: 79,781 moves, all `on`.

**Readers:** `send_bol_report.py` (the 6:45 ET email, task "KL imm
back-of-line"; it joins these rows to the orders and fills and keeps
`bol_report.json`, which the review reads) and the review's data-health
table. Gzipped after 35 days (see "Retention"). `IMM_BACK_OF_LINE=off` stops
the moves and the rows.

### risk_dry (2026-10-17)

Written by the bot's dollar worst-case limits and inventory skew (#4/#5 of
the 10/17 review), dry only: `IMM_RISK_LIMITS=dry` is the default and no `on`
is built. Between cycles, a pass every 60s asks of each side where our orders
rest: if that whole side filled, would its event's worst P&L to settlement get
worse, and past what? A side that adds is `block` (it would put the event or
its risk group past its limit: max($150, 30 days of its reward) an event,
max($750, 30 days) a group) or `skew` (the event or group already uses half
its limit); a side that reduces is `ok`. `ev` is one of:

- `start`: once a run: the limits, `exempt`, `directional`, `events`,
  `prime_s`;
- `state`: a side's state changed: `ticker`, `event`, `group`, `side`,
  `state` (`ok` / `skew` / `block`, or `none` once its orders are gone),
  `prev`, `by` (`event` or `group`), `px` (its best rung), `rest`, `pos`,
  `mark`, `w0` / `w1` (the event's worst case now / if the side filled),
  `lim_e`, `u0e` / `u1e` (its use of the event limit), `side_day` (half the
  market's reward a day) and `ev_day`. A grouped side adds `g_w0`, `lim_g`,
  `g_day`, `gdir`, `directional`, `with_dir`, `u0g` / `u1g`; a `block` adds
  `fit` (the share of the side that would still fit); a change from a held
  state adds `secs`;
- `pass`: every 5 min: the counts, `block_day` / `skew_day` (the reward the
  blocked / skewed sides earn a day), `worst_total`, `exempt_worst`, `groups`
  (each group's worst, limit, reward a day, long, short, events) and
  `top_events` (the 15 most over the skew line: [use, event, worst, limit]).

It answers what dollar limits would cost in reward and save in risk, before
they go live.

**Size:** 4.1-13.4 MB a day (11/21-11/27, median 9.1 MB, up most days).
Nearly all of it is `state` rows (27,845 of 28,065 on 11/27), and most of
those are re-entries after a restart: the side states live in memory, so
each run re-emits every held side as `block` or `skew` from `ok`. 16,664 of
11/27's 23,322 such rows came within 5 minutes of one of that day's 10 run
starts. No file for 11/14 (no rows 22:43Z 11/13 - 05:08Z 11/15).

**Readers:** `imm_risk_dry_report.py`, run once on 10/20 by the one-shot task
"KL risk-dry-report", which unregistered itself after it emailed; nothing
scheduled has read it since. The review's data-health table sizes it.
Gzipped after 35 days (see "Retention"). `IMM_RISK_LIMITS=off` stops it.

### ca_settled_dry (2026-11-01)

Written OUTSIDE the bot by `ca_settled_dry.run_pass`: the family watch's
pass 8 (`imm_family_watch.py`, task "KL imm family-watch", every 30 min; Jack
2026-11-01: "Yes, both"). For every Carbon Arc brand market with a running
program whose strike our read already settles (|read - strike| at least a
per-category margin, the market agreeing), it reads the book from Kalshi's
public API and prices what a settled-strike mode would rest: a bid joining
the settled side's best bid, and on the other side a bid at its best only at
3c or under, else 1c. Nothing is placed, and no `run_id` / `config_hash` is
written. One row per strike per pass:

- `ts` (epoch s), `t` (ticker), `cat`, `month` (the measurement month), `mu`
  (the read, with the Cyber Monday factor for November's online card names),
  `thru` (the read's data-through day), `k` (strike), `need` (the margin it
  cleared), `side` (the settled side, `yes` / `no`);
- `mid` (the settled side's mid), `rpx` (the settled side's best bid, joined),
  `wpx` (the other side's price), `usd` (the program's $/day) and `est` (the
  bot's reward share at each size pair, settled/other: `20/20`, `20/1000`,
  `150/1000`).

It answers how much of the late-month Carbon Arc pool, which pays mostly
while the bot is out, a settled-strike mode would earn.

**Size:** 4.2-6.4 MB a day (11/21-11/27), rising through the month as more
strikes settle: 48 passes a day, ~340 strikes a pass on 11/21, ~520 on 11/27.

**Readers:** `python ca_settled_dry.py --report` (on demand; it adds the fills
the public tape would have given). `imm_family_watch.py --no-ca-settled` skips
the pass.

### ws_tape (2026-11-01)

Written by the bot's tape trigger (`_tape_close`, `_tape_trip`,
`_tape_note_fill`; TAPE_TRIGGER; Jack 2026-11-01: "build this"). A second
WebSocket carries Kalshi's public trade channel for the markets the book feed
watches; prints by one taker side on one market no more than 1s apart are one
burst. Live it runs as `IMM_TAPE_TRIGGER=ab` with `IMM_TAPE_AB_FRAC=1` (every
window pauses since 11/06): a burst of 100+ contracts (200+ on a wave's
series) in an event we rest in pulls our orders there and holds them 60s.
`ev` is one of:

- `burst`: every burst of 10+ contracts, once it goes quiet: `ticker`,
  `event`, `group`, `taker_side`, `hits` (the side of ours it takes: `ask`
  for a YES taker), `count`, `levels`, `px_first` / `px_last` / `px_lo` /
  `px_hi`, `t0` / `t1` (first / last print), `prints`, `own_ct` (our fills in
  it) and `trip` (null; `none` = it crossed the line with nothing of ours
  there; else the trip's `mode`);
- `trip`: the burst crossed the line, mid-sweep: `mode` (`on`, `dry`, `held` =
  already dark, `inside` = an open window, `group_only`, `exempt` = a mention
  series), the burst's fields, `lag_s` (from its first print), `cross_lag_s`
  (from the crossing print), `hold_s`, `group_orders`, `markets`, `event_day`
  (the event's modelled reward a day) and `pull` ([ticker, order_id, side,
  px, remaining]); in the A/B also `ab` (`pause` / `control`), `ab_frac`,
  `window_at`, `until`, `cross_tid`, and `ab_u` (a new window) or `extend`;
- `held_fill`: a fill of ours inside a trip's window: `scope` (`event`, or
  `group` for the risk group's other events), `order_id`, `side`, `px`,
  `count`, `fill_ts`, `trade_id`, `trip_ts`, `since_trip_s` (negative = the
  same sweep, which no pull beats), `trip_ticker`, `trip_event`, `ab`.

It answers whether pulling on other traders' sweeps saves more than the
reward it gives up.

**Size:** 1.6-2.9 MB a day (11/21-11/27). 11/27: 1,946 bursts, 686 trips (488
`on`), 16 held fills.

**Readers:** `imm_tape_ab_report.py` through `send_tape_ab_report.py` (task
"KL imm tape-ab", disabled; it last ran 11/08), `imm_tape_report.py` (on
demand) and the review's data-health table. `IMM_TAPE_TRIGGER=off` drops the tape feed and
the rows.

### twin_check (2026-11-11)

Written by the bot's twin check (`_twin_note`, TWIN_CHECK_MODE; Jack
2026-11-11: "make sure the quotes on each side make sense relative to each
other"). In a mutually exclusive event our YES bid rests at most 100 - the
siblings' summed YES-bid references + 2c, and in a two-market election pair
our YES ask at least the twin's NO-bid reference - 2c (each sibling's external
book walked to target/5). It runs after every path that adds a rung; a rung
past its bound is re-priced at it. One row when what it re-prices on a market changes,
not every cycle:

- `ts`, `mode` (`on` / `dry`), `ticker`, `side`;
- `from` / `to` (the side's best rung before / after, YES cents; `to` null =
  the bound is outside 1-99c and the side rests nothing);
- `cap` (the bid cap), `floor` (the ask floor), `sibs` (siblings in the group)
  and `books` (those with a WS book).

It answers which rungs a sibling's book moved, and how far.

**Size:** 10-45 KB a day (11/21-11/27); 173 rows on 11/27 (137 bids, 36
asks).

**Readers:** none (only tests). `IMM_TWIN_CHECK=off` stops the check and its
rows; `dry` logs without re-pricing.

### heightened (2026-11-14)

Written by the bot's heightened bait mode, dry (`_hz_emit`; the detector is
`imm_heightened.HeightenedWatch`; Jack 2026-11-13: "Build it dry"). Every
second the WS books of markets in events we rest in are read with our own
orders netted out. A side's external reference (target/5) that improves and
reverts inside 120s with no print at the better price is a pull. A pull
COUNTS only at 10c+ over its base, having stood 10s+, outside the exempt
series (mentions, crypto, *EVENT strikes), and followed by our rung. Three
counted pulls in 30 min on a market (or across an event) open a window 60 min
past the last pull (a second trip the same ET day: to ET midnight). No quote
changes; every row has `mode: "dry"`. `ev` is one of:

- `pull` (counted ones only): `ticker`, `event`, `side`, `base` / `px` /
  `after` (YES cents: before, the better price, after), `gain_c`, `life_s`,
  `size`, `added`, `joined`, `followed`, `n_market` / `n_event` (pulls in the
  window), `exempt`;
- `trip`: `key` (`m|<ticker>` or `e|<event>`), `scope`, `ticker`, `event`,
  `until`, `trips_today`, `to_midnight`, `exempt`, `markets` and `pulls` (the
  pulls that tripped it);
- `clear`: a window ends: `key`, `scope`, `since`, `until`, `dur_min`,
  `pulls`, `fills`, `fill_ct`;
- `fill`: our maker fill inside a window: `px`, `count`, `order_id`, `scope`,
  `key`, `trip_ts`, `since_trip_s`, `side_pulled`;
- `strike`: our fill within 120s after a counted pull on its side, better than
  the pull's base: `pull_ts`, `since_pull_s`, `pull_px`, `pull_base`;
- `actor`: a level in the event grew by exactly a pulled size (bait lots
  repeat): `ticker`, `event`, `side`, `px`, `size`, `first_seen_ts`.

It answers whether our fills inside the windows lose more than the reward the
windows hold: the go / no-go pre-registered in `imm_heightened.py`.

**Size:** 0.05-12.7 MB a day (11/21-11/27). The swing is the `actor` rows:
15,896 of 16,111 rows on 11/26, 121 of 177 on 11/27. 11/27: 43 pulls, 6
trips.

**Readers:** `imm_heightened_report.py` (on demand), the review's watch
W-261127-02 (at least one `trip` a day) and its data-health table.
`IMM_HEIGHTENED=off` stops it.

### alone_front (2026-11-15)

Written by the bot's alone-front guard (`_alone_front_note`; Jack 2026-11-14:
"Yes, build it"). The at-reference price is read off the full book, our own
orders in it, so a rung that rested beside other offers stays put when they
leave, and its own size then makes the reference. A side trips when the full
book's reference sits 10c+ ahead of the reference the book sets without our
orders, and inside the last 60 min that outside reference stood within 1c of
our price: the others were with us and left. `on` rests the side at the
outside reference (or stands it aside when there is none); `dry` logs. Live:
`on` on wave-listed markets (IMM_ALONE_FRONT_PVD), `dry` on every other market
(IMM_ALONE_FRONT). One row per trip, once per episode:

- `ts`, `mode`, `ticker`, `event`, `side`;
- `rest` (YES cents, where the side rests), `ext_ref` (YES cents, the outside
  reference; null = the outside book no longer reaches target/5), `gap`
  (cents);
- `own_n` (our contracts at `rest` or better) and `target`.

It answers how often our own size holds a deserted front, and where the
outside book would put it.

**Size:** 3-50 KB a day (11/21-11/27); 200 rows on 11/27, all `dry`. `on` rows
are rare: 362 on 11/19, 0-8 a day since.

**Readers:** none (only tests). `IMM_ALONE_FRONT=off` and
`IMM_ALONE_FRONT_PVD=off` stop it.

### fair_hold (2026-11-15)

Written by the bot's fair hold pull (`_fair_hold_pull`, FAIR_HOLD_PULL; Jack
2026-11-15: "build these to generalize into the market-wave skill"). A
live-fair underlying -- a coin of the crypto event fair, an FX / metals series
of the FX event fair, a listed combo event -- in its jump hold, or priced off
a read older than its gate's TTL, has every order on it pulled at the feed's
next look, in batches, instead of strike by strike. One row per pull:

- `ev`: `pull` when the episode starts, `repull` when orders rest there again
  while it lasts (none written yet);
- `ts`, `underlying` ("fx KXUSDCADEVENT", "crypto BTC", "lcombo <event>"),
  `why` ("KXUSDCADEVENT source price is 180s old"), `since_s` (since the
  episode began);
- `orders`, `cancelled`, `markets`, `secs` (how long the pull took).

It answers how often a whole underlying goes dark, why, and how fast its
orders came off.

**Size:** 0.2-9 KB a day (11/21-11/27); no file on a day with no pull (11/19,
11/23). 5 pulls on 11/27.

**Readers:** none (only tests); the same counts are in the status file's
`fair_hold_pull` block. `IMM_FAIR_HOLD_PULL=off` stops the pulls and the rows
(the gates still stand strikes aside one by one).

### ws_cand (2026-11-15)

Written by the bot's candidate breaker (`_cand_note_fill`, CAND_BREAKER,
default `on`; Jack 2026-11-15: "build both", after the Mark Kelly run). A maker
fill of 200+ on a candidate market of a per-state series
(KXDPRESPRIMARY-28AK-MKEL: series + name code) holds that name's same side in
every state and pulls those orders at once. Since 2026-12-08 the hold scales
with the tripping fill's cash cost (CAND_HOLD_BY_COST; Jack: "the bot's cash
cost is what's important"): 10 min per $50 of count x px for a bid, or count x
(100 - px) for an ask, at least 10 min and at most 1 h. Before that every trip
held 10 min. `ev` is one of:

- `trip`: `mode` (`on` / `dry`), `series`, `name`, `side`, `ticker`, `event`,
  `order_id`, `px`, `count`, `fill_ts`, `trade_id` (the fill that tripped it),
  `hold_s` (this trip's hold), `cost_usd` (the fill's cash cost) and `by_cost`
  (the cash-cost hold on; both since 2026-12-08), `states` (how many other
  states' events the pull covers) and `pull` ([ticker, order_id, px, remaining]);
- `held_fill`: a fill of ours on that name and side inside the hold:
  `series`, `name`, `side`, `ticker`, `order_id`, `px`, `count`, `fill_ts`,
  `trade_id`.

It answers whether a name's first big fill is the start of a cross-state
sweep (11/15: a taker bought Kelly YES at 2c state by state, 1,600 of our
contracts).

**Size:** 2-37 KB a day (11/21-11/27); a day with no trip writes no file
(11/26). 7 trips on 11/27.

**Readers:** none of its rows. The review's data-health table checks a missing
day against the bot log's "candidate breaker (on|dry):" lines (R-261126-06).
`IMM_CAND_BREAKER=off` stops it; `dry` logs without pulling.

### psp_fair (2026-12-22)

Written by the presidential state fair (`_psp_note`; Jack 2026-12-22: "cross
check again candidate likelihood to win the state primary, and the party
likelihood to win the state to determine fair value"). A KXPRESSTATEPERSON YES
bid rests at most `bid` (at most `lo` before 2026-12-26, when the row had no
`bid`), a YES ask at least `ask` (`hi` on a row with no `ask`, before
electability). One row when what it re-prices
on a market changes: `ts`, `mode`, `ticker`, `lo` / `hi` (YES cents, the fair's
two ends; null = that side adds nothing), `bid` (between them: the middle, never
over the nominee's ask x the party's; IMM_PSP_BID_FRAC, IMM_PSP_BID_NOM_CAP),
`ask`, `elect` (electability: the log odds on the party's price in the state
for this person, 0 = none; it moves `bid` and `ask`, never `lo`; IMM_PSP_ELECT),
`why` (when either end is null), `party`, `src` (primary /
nominee / party -> [YES bid, YES ask]), `from` / `to` (the rungs before / after:
side, price, contracts), `own_pos`. `IMM_PSP_FAIR=off` stops it; `dry` logs
without re-pricing. Reader: `pvd_waves.py` darkcheck (`own_bid_limit`).

### natnom_level (2026-12-29)

Written by the bot's own-level cap (`_natnom_level_note`; Jack 2026-12-29:
"Yes", to "Want me to build the cap for the state primaries, with an off
switch?"). On a state-primary market (IMM_NATNOM_EVENTS) each side has a
level: the median, over its last 24 hours of quoting, of what we rested there
as a multiple of the name's national price, times that national price now. A
YES bid rests at most the level plus the larger of 0.5c and 15% (a limit that
is never under the national price itself since 2027-01-01), a YES ask at
least the level less the same; a rung past its bound is re-priced at it. One
row when the price a side is held at changes (a book stepping further against
a held side writes nothing):

- `ts`, `mode` (`on` / `dry`), `ticker`, `side`, `from` / `to` (the side's
  best rung before / after, YES cents; `to` null = not resting);
- `bound` (the price it may not pass), `level` (the usual multiple x the
  national price now), `ratio` (the usual multiple), `n` (samples behind it);
- `national`, `national_ref` (the national market and the price read: its YES
  ask for a bid, its bid when it has no ask; its YES bid for an ask);
- `at_national` (true: the limit is the national price, above the level plus
  the slack; rows since 2027-01-01);
- `short` (contracts short YES: that many of the bid's keep their price, the
  buy-back), `slack_c`, `slack_frac`, `hours` (the knobs in force).

The histories themselves are in `natnom_level.json` (written every 5 minutes
by the live bot, read at its start; `natnom_level_seed.py` wrote the first
one from the order log). `IMM_NATNOM_LEVEL=off` stops the rule; `dry` logs
without re-pricing; `IMM_NATNOM_LEVEL_ASK=off` leaves the asks alone;
`IMM_NATNOM_LEVEL_NAT_FLOOR=off` lets a bid's limit sit under the national
price again.

### natnom_floor (2026-11-16)

Written by the bot's national nominee floor and bid ceiling (`_natnom_note`,
`_natnom_bid_note`; Jack 2026-11-16: "Yes, build it"; the ceiling 2026-11-19:
"build it, with a 6c buffer"). On a state-primary market (IMM_NATNOM_EVENTS:
KXRPRESPRIMARY -> KXPRESNOMR-28, KXDPRESPRIMARY -> KXPRESNOMD-28) our YES ask
rests at least the national nominee market's YES bid + IMM_NATNOM_FLOOR_ADJ_C
(-1.5c live), and our YES bid at most its YES ask + 6c (its bid when it has no
ask; not on a market where we are short YES). A rung past it is re-priced at
it. One row when what it re-prices on a market changes:

- `ts`, `mode` (`on` / `dry`), `ticker`, `side`, `from` / `to` (the side's
  best rung before / after, YES cents; `to` null = not resting), `national`
  (the national market);
- ask rows: `floor`, `national_bid`;
- bid rows: `ceiling`, `national_ref` (the national price it is built on) and
  `ref` (`ask`, or `bid` when the national market had no ask).

It answers which state rungs the national price moved, and by how much (11/16:
a taker bought DeSantis YES at 13c in 30 states, 9,000 of our contracts, while
the national market traded 15/16c).

**Size:** 39-153 KB a day (11/21-11/27); 583 rows on 11/27 (576 asks, 7
bids).

**Readers:** none (only tests). `IMM_NATNOM_FLOOR=off` and
`IMM_NATNOM_BID_CEIL=off` stop it; `dry` logs without re-pricing.

### ws_ogroup (2026-12-12)

Written by the bot's order groups (`_og_note_event`, `_og_drop`, `_og_housekeep`;
ORDER GROUPS BY SIDE in incentive_mm.py). Each resting order joins a Kalshi
order group keyed `<event>|<side>|<n>`, or `<series>|<side>` for the two
primaries series since a883e53: past the group's contract limit in 15 s,
Kalshi itself cancels every order in the group. `ev` is one of:

- `created`: `key`, `group` (Kalshi's id), `limit` (contracts);
- `fill`: `group`, `ticker`, `order_id`, `trade_id`, `count`, `fill_ts` (a fill
  of an order in a group, from the fill feed);
- `triggered`: `key`, `group`, `ts_ms` (Kalshi's own time): the limit was
  passed and Kalshi cancelled the group's orders;
- `refused_triggered`: an order sent to a group Kalshi had already triggered;
  the bot drops the group and the side's next order opens a fresh one;
- `deleted`: a dropped group removed at Kalshi;
- `pruned_idle`: a group with nothing resting let go by the housekeeper.

There is no hold timer here: the side comes back on the bot's next cycle,
under whatever its own breakers decide. Off: `IMM_ORDER_GROUPS=off`; the
series key: `IMM_ORDER_GROUP_SERIES=off`.

### tox_ab (2026-12-15)

ON FOR EVERY UNIT SINCE 2027-01-01 (Jack: "End the toxic fill pause AB and
Book-move halving AB test and turn both on 100%"): `mode` is `on`, `u` null,
`arm` always `pause` / `halve`, and no control exists to compare with.

Written by the two toxic-fill A/Bs (c66681d; the rule and its stop lines are
PREREGISTRATION_TOX_AB.md, written before either arm had a number). `ab` is
`pause` (after a fill, pull that side for a window) or `halve` (halve a side
while the book moves against it), plus one `boot` row a start with both
tests' settings (`pause`, `halve`, `frac`, `pause_windows`). A unit is one
fill (pause) or one book move (halve); a coin flip on its key and the test's
salt puts it in an arm (`u` in [0, 1), treated when under `frac`). `ev`:

- `open`: `ticker`, `event`, `series`, `family`, `side`, `arm` (`pause` or
  `halve` / `control`), `hkey` (the unit's key), `u`, `salt`, `frac`, `mode`, `held`,
  `est_day` and `pool_day` (the market's modelled reward and pool a day);
  pause adds `fill_ts`, `trade_id`, `px`, `count`, `window_at`, `until`;
  halve adds `mid`, `prev_mid`, `drift`, `quoting`;
- `extend` (pause only): a second fill inside the window moved `until`;
- `close`: `reason`, `rate_usd` over `rate_s` (the reward rate the unit ran
  at, for what the treated arm gave up); pause adds `n_inside`, `n_ext`,
  `pull_ts`; halve adds `moves`, `move_end`, `cut_at`, `cut_cycles`, `cut_max`.

A control unit logs the same rows and changes nothing, so the arms compare
on fills the day's sinks already hold. Read by the review's running-tests
block to 2026-12-31, by `imm_tox_ab_report.py` through 2027-01-01 (the last
day with a coin flip). Back out, either rule, no restart: `tox_pause_off.txt` /
`tox_halve_off.txt` in the status folder.

### natflow (2026-12-15)

Written by the national flow stand-down (7691d25). One row a fire: YES sold
on a national nominee market reaching `IMM_NATFLOW_USD` (10,000) inside
`win_s` (300 s). Fields: `national` (that market), `usd`, `prints`, `px`,
`trade_ts`, `trade_id`, `mode` and `cand_breaker` (it holds only when both are
on; else the row is what it would have done), `targets` (the state series and
name codes it maps to), `pull` (each order pulled: ticker, order id, price,
remaining), `hold_s` and `until`. An empty `targets` is a national market no
state market's name matches: nothing held, logged once a market. Off:
`IMM_NATFLOW=off`.

### The `risk:` log line (2026-10-03)

Not a sink: one bot-log line per FULL cycle, right after the cycle summary,
written by `incentive_mm.risk_line`:

    risk: account value $27,862 (anchor $24,387, up $3,475 of $2,000 halt) | P&L today $-85.66 of -$1,200 halt | open-scan $+7.03 of -$200 budget

It records where the three daily halts stand, so the 7:00 email can report
each one's worst point in the day rather than its value at 7:00, an hour after
the roll re-anchors them all. `imm_risk_controls.py` parses it with
`RISK_ACCT_RE` / `RISK_PNL_RE` / `RISK_SCAN_RE`. Change the wording in both
places; `test_imm_risk_controls.BotRiskLineContractTests` fails if they drift.

Since 2026-12-17 (`ACCOUNT_DROP_OWN_BOOK`) the account part's `down $X of $L halt`
is the COUNTED drop, the number the account-value guard halts on: the drop less
what the bot's own book lost since the anchor at Kalshi's last trade (at most
`DAILY_LOSS_LIMIT` minus the line). When that excuses $0.50 or more, the plain
drop follows in a bracket:

    risk: account value $131,841 (anchor $134,815, down $533 of $2,000 halt) [$2,974 drop less $2,441 the IMM's own book lost at Kalshi's last trade] | P&L today ...

The same regexes read it (the bracket sits between the account part and the
P&L part). State: `acct_own_unreal0` / `acct_own_realized` / `acct_own_told` in
`imm_state.json`, beside `account_value_day_start`. Alert kind
`balance_floor_own`: one email per anchor when a drop at the line did NOT halt
because the own book explains it; `balance_floor` stays the halt.

Also since 2026-12-17 (`ACCOUNT_DROP_TRANSFERS`) the counted drop leaves out the
cash taken out of the account by transfer since the anchor: withdrawals from
the moment Kalshi lists them (pending or applied; not failed or returned) and
moves from the main account to a numbered subaccount. The bracket names it,
alone or ahead of the own book's part:

    risk: account value $128,515 (anchor $134,815, down $300 of $2,000 halt) [$6,300 drop less $5,000 taken out of the account by transfer and $1,000 the IMM's own book lost at Kalshi's last trade] | P&L today ...

The figure is each list's last good read: fresh whenever the plain drop is at
the line, every `IMM_ACCOUNT_OUT_REFRESH_SECS` (300) otherwise, so a withdrawal
under the line can read as a drop for up to five minutes. A change logs
`account guard: $X taken out of the account by transfer since the anchor
(withdrawals $W, moves to a subaccount $M; was $P): left out of the drop`; a
failed read logs `! account guard: <path> could not be read (...); $X from its
last good read stands`. State: `acct_anchor_ts` / `acct_out_wd` / `acct_out_mv`
/ `acct_out_told` in `imm_state.json`. Alert kind `balance_floor_out`: one
email per anchor and amount when a drop at the line did NOT halt because the
cash was taken out.
The account part is missing when the floor check did not run that cycle or
read nothing. The open-scan part is missing while the tier holds no book.

### status `latency.ws` block

Not a sink: since 2026-10-03 `status_incentive_mm.json` carries
`latency.ws` -- the WebSocket feed (kalshi_ws.py) in shadow: feed health
(connected, healthy, books_ok, want, gaps, resnapshots, resyncs, errors,
msgs), the shadow compare of every REST book read against the WS book
(compared, exact, top, ws_missing), `check_in_cycle`, the dry stale-quote counts
(would_cancel, in episodes since 2026-10-04) and `stale_open` (episodes
open in `ws_stale_*.jsonl`). Since 2026-10-04 also `audit`, the REST
audit of the WS books: audits, rest_errors, trips, rearms, tripped,
tripped_at, last_trip, every, and the trip window's size and mismatch
counts (window, window_bad_top, window_bad_book). Since the same evening
`latency.sweep` (the sweep breaker's trips and counts) and `latency.cycle`
(the full cycles' REST read phase and length, medians of the last 30:
reads_s, run_s, period_s, last_reads_s, last_run_s). A live fast-path cancel
(IMM_WS=on + IMM_WS_FAST=1, not enabled) would carry the orders-row cancel
reason `ws_stale`.
Since 2026-10-08: `latency.ws.fast_min_gap_c` (the narrow gate),
`fast_stats.would_cancel_narrow`, `latency.ws.cand` (IMM_WS_CANDIDATES:
mode, want = candidates on the feed, ws / rest / rest_fallback reads,
audits, warm_waits, warm_s, and `shadow` -- the compare of candidate REST
reads with the WS book), and `latency.universe` (the universe refreshes:
n, median_s, last_s, last_reads, last_ws, last_at).
Since 2026-10-11 `latency.universe` also carries the refresh network
guard's counts (UNIVERSE_NET_GUARD): deferred, aborted, last_skip (kind,
time, why) and deferring_s (how long the current run of deferrals has lasted).
Since the same day also `latency.ws.book_rest` (the quote loop's book-read
REST budget: cycles_off, skipped, last, budget_s, max_fails) and a top-level
`power` block (ac: true / false / null, pct, saver, at), from the bot's
per-cycle power check.
`power.priority` (cpu, memory, io: "<was> -> <now>" as _normal_priority set
them at start) and `power.memory` (free_mb, total_mb, committed_mb,
commit_limit_mb, low: in a spell under 512MB free) are there too, from
2026-10-11 ~13:45Z.

## Two compatibility traps, both tested

**Cycle-log columns are APPEND-ONLY.** `imm_reward_recon.py` reads the file
positionally (`row[0],[1],[7],[8],[11]`) and gates on `len(row) >= 13`.
Verified against 60k rows of production data: 579 markets, accrual identical to
8 decimal places, narrow vs widened. Never reorder these columns.

**Fast-lane rows are NOT in the cycle log.** The reconciler derives each
market's accrual from the gap between consecutive *distinct timestamps*.
Interleaving 5-second rows would shrink those gaps and silently under-count the
reward estimate the whole realization factor rests on. They go to
`fastlane_*.csv`, whose name also stays outside the `cycle_log_*.csv` glob.

`2026-09-06` is a transition file: it opens with the old 13-column header and
carries a re-emitted 34-column header inline at each restart. The reconciler
already skips rows whose first field is `ts`. Files from 09-07 on are clean.

## Retention: text sinks are gzipped after 35 days

Decided 2026-11-25 (review R-261124-03, Jack: "Yes, 35 days"). The directory
grew ~2.4 GB a day with nothing compressing it. `imm_log_retention.py`
(Task Scheduler `KL imm log-retention`, 02:40 ET) now gzips the text sinks in
place once they are 35 days old, so `cycle_log_2026-10-01.csv` becomes
`cycle_log_2026-10-01.csv.gz`. Nothing is deleted.

- **What:** an allowlist. `cycle_log`, `orders`, `marks`, `selection_snapshot`,
  `selection_events`, `floor_state`, `guard_skips`, `back_of_line`, `ws_stale`,
  `risk_dry`, `gap_scans` (added 2026-11-25), `fair_marks` and `fair_results`
  (added 2026-11-26), and the console logs
  `incentive-mm-<date>.log`, judged by their last write.
  - **Never:** `fills` (the bot reads 30 days of them for its marks),
    `settlements`, `realized`, `book_depth` (already gzip).
  - A new sink stays plain until it is added to `ALLOW`.
- **When:**
  - The cutoff is the dashboard's `IMM_DASH_HISTORY_DAYS` (30) + 5, because
    the dashboard rebuilds its last 30 days of day archive from these files.
  - A UTC day goes only once both ET days that read it are in
    `dashboard/cache/day_archive`.
  - Never a file written in the last 2 days, or one another program holds open.
- **How:**
  - The compressed copy is verified first (decompressed size + sha1 against
    the original). Only then does the plain file go.
  - The `.gz` keeps the original's mtime and gzip keeps its size, so the
    readers' caches carry over with no rescan.
  - A `.gz` is never overwritten.
  - `retention/manifest.jsonl` gets one line per file. `retention/last_run.json`
    is the summary the daily review reports.
- **Reading old days:** go through `imm_logfiles` (`day_files`, `resolve`,
  `open_text`, `open_bin`, `sig`). A reader that globs the plain names silently
  loses every compressed day.
  - `imm_reward_recon`, `imm_saturday_tracker`, `imm_dashboard`, `imm_review`,
    `imm_fair_scorecard` and `imm_sweep_backtest` already do.
  - The job refuses `--apply` unless the first five import it.
  - Ad hoc: `pd.read_csv("x.csv.gz")` and `gzip.open(path, "rt")` read them
    directly; in Git Bash use `zcat` / `zgrep`.
- **Stop / undo:** `IMM_LOG_RETENTION=0`, or a `retention/STOP` file, stops it.
  `python imm_log_retention.py restore --all` gives every original back
  (create STOP first).

## Helper scripts

- `imm_reward_recon.py` → `program_history.jsonl`, a daily per-series roll-up of
  reward-program supply (~2,350 rows/day from the capped read; ~5,500, ~1.3 MB,
  from the complete one). Since 12/05 every row says `"read": "complete"`: it
  counts every program Kalshi lists. Older rows come from the capped read (no
  program started before ~09/26), so most series' totals step up the first
  complete day, and the daily review does not compare supply across it
  (`supply_note`). `reward_programs.json` is overwritten
  each run, so there was no time series — which is why the KXTEMP pool removal
  around 2026-08-07 is prose in a memory file rather than data. Reward fields
  are named `_raw`: they sum the API's `period_reward` as-is, whose unit is not
  dollars and is not verified, so compare them across time for a series rather
  than reading them as currency.
- `reward_programs.json` (one record a market, rewritten daily at 07:50 ET by
  `imm_reward_recon.py --refresh-programs`): `period_rewards` (2026-12-05) is
  each period's own `period_reward` in 1e-4 $, aligned with `periods`
  (overlapping programs summed; None where one has no reward). `reward` is
  only the first program read for the market: on 12/05
  KXTOURCANCEL-LOOP-12DEC26-T10 read $170 (its December program) for every
  week; every earlier week paid $100 or $85. The file is written only from a
  complete read of Kalshi's program list (since 12/05; before, each status
  stopped at 200 pages, and no program that started before ~09/26 was in it).
  A failed read logs "program read FAILED" and leaves the last file.
- `reward_credits.csv` (one row a credit: ET date, event, amount, kind): the
  rewards Kalshi has PAID. Since 2026-12-26 the same 07:50 ET run reads them
  from `GET /portfolio/credit_history` (signed; `limit` up to 1000, `cursor`,
  `min_ts`): it asks from 7 days before the newest row and merges what is new.
  It holds type `incentive`, status `applied` only, so refunds, interest and
  one-off credits are left out and counted in the log. A page that fails, or a
  row of ours in those 7 days that Kalshi's list lacks, writes nothing and logs
  "credit pull FAILED". Off: `IMM_RECON_CREDIT_PULL=0`. `--statement` still
  takes a pasted rewards page.
- `reward_calibration.json` is rewritten after each pull. `recent` (2026-12-26)
  sets the last 28 days of credits beside the periods they paid: a period is
  paid the ET day after its last (877 of 902 events, 11/24-12/26). Never set a
  day's credits beside the same day's accrual.
- `imm_health_alert.py` emails when the newest credit in `reward_credits.csv` is
  more than 3 days old: the daily pull is failing.
- `imm_fair_marks.py` (every 15 minutes) writes `fair_marks`, `fair_results` and
  `fair_raw` (see above). `imm_fair_scorecard.py` scores them for the daily
  review.

## Kill switches

`IMM_ANALYTICS=0` (every JSONL sink, and the fills join's memory),
`IMM_CYCLE_LOG=0` (the two CSVs),
`IMM_BOOK_LOG=0`, `IMM_BOOK_LOG_CANDIDATES=0`, `IMM_GUARD_LOG=0`,
`IMM_SELECTION_INPUTS=0`, `IMM_WS_STALE_LOG=0`, `IMM_SWEEP_BREAKER=off`. Setting any of them in the launcher changes
`CONFIG_HASH`, like every `IMM_*` variable. Tests prove order placement is
identical with the logging on or off. The nightly compression is outside the
bot: `IMM_LOG_RETENTION=0` (in the task's environment) or a
`retention/STOP` file stops it. So is the fair log: `IMM_FAIR_MARKS=0` (in the
task's environment) stops it. `IMM_CA_FAIR_FORCE=1` makes the Carbon Arc
writer read every sweep again while its feed is refused (see "A refused
Carbon Arc feed").

## Still open

- Four writers bypass `_sink`, so their rows carry no `run_id` / `config_hash` and
  `IMM_ANALYTICS=0` does not stop them (the Guarantees above hold for `_sink` rows only):
  `ca_shadow` (a direct write in the bot), `datacenter_counts` (datacenter_fair.py, a bot
  thread), `openrouter_share_chart` (openrouter_share_fair.py, a bot thread) and
  `ca_settled_dry` (ca_settled_dry.py, the family watch). Found 2026-11-28 (R-261124-16).

- **Storage.** The book log roughly doubles IMM's disk growth (~385 MB/day
  before it; ESTIMATED 100-200 MB/day more for `book_depth`, possibly higher),
  on a directory with no off-box backup. Retention is now a deliberate,
  registered decision (see "Retention" above: text sinks gzip after 35 days,
  read through `imm_logfiles`). There is still no backup: a dead disk loses
  everything.
- **Memory.** Queued books are held until the flush at the end of each cycle,
  which makes the bot's existing full-GC pauses roughly twice as frequent.
  Trading was unaffected in replay.
- **BigQuery.** These are still flat files, so every analysis is a pandas scan
  rather than SQL. An `imm_bq_load.py` daily job would fix that — the dataset is
  in `northamerica-northeast1` and needs explicit expiration clearing given the
  two prior incidents.
- **`STATUS_DIR` sits in a disposable worktree** that has been wiped once. It is
  already env-overridable; moving it is one edit to `run_incentive_mm.ps1`.
