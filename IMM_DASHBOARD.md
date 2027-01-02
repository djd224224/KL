# IMM command center

One self-contained HTML page for the incentive MM bot: how the day went at a
glance, what drove it, where the risk is and what is left on the table, with
every number drillable to the market. Built by `imm_dashboard.py`; rebuilt
every 10 minutes by the `KL imm dashboard` task.

- **Page:** `run-logs\incentive-mm\dashboard\imm_dashboard.html` (open it in a
  browser; a local copy reloads itself every 10 minutes). In the Claude desktop
  app, the `imm-dashboard` preview config in `.claude/launch.json` serves it on
  http://127.0.0.1:8874/imm_dashboard.html.
- **Build by hand:** `python imm_dashboard.py [--open] [--no-api] [--api-refresh]`.
- **Task:** run `register_imm_dashboard.ps1` once, by hand, to create the
  10-minute rebuild (nothing registers it automatically). Until then the page
  refreshes only when `imm_dashboard.py` is run. Log:
  `run-logs\incentive-mm\dashboard\dashboard-task.log`.
- **Summary for the morning email:** each build also writes
  `imm_dashboard_summary.json` beside the page (`summary_of`): every window's
  card totals (modeled rewards, trading P&L, realized, change in marks), each
  event's share of Yesterday and 7 days, and each ET day as its day card shows
  it. The IMM section of the 7:00 portfolio email reads its yesterday / 7-day /
  30-day figures from this file rather than re-deriving them (Jack 2026-10-02:
  "yesterday RAW will equal the dashboard's total trading P&L"), and says so
  when the file is missing or was not rebuilt since midnight ET.

## What the headline numbers are

| Number | Definition | Source |
|---|---|---|
| Modeled rewards | the bot's reward estimate (`est_frac x pool_per_day`) integrated over each gap between full cycles, gaps capped at 900 s; exactly `imm_reward_recon._scan_cycle_log`, bucketed by UTC hour | `cycle_log_*.csv` |
| Projected full day (Today only; replaced the "now $X/day run-rate" line 2026-10-02) | modeled rewards so far + the bot's last full cycle carried to 00:00 ET: each market keeps its share of its pool (`est_frac x pool_per_day`), rescaled every ET hour to the size the bot quotes then (`share_at`: k f / (1 + (k-1) f), k = `incentive_mm.hour_size_mult` then / now; it put 10/2's 10:00 ET drop from x2 to x1 at $751/day against $788 logged), until the market's cutoff or program end. n/a when no cycle in 15 min. A model: before the $1 floor; new markets and competition changes are not in it | `cycle_log_*.csv`, the decision snapshot, the bot's size schedule |
| Trading P&L | mark-to-market on the bot's own book: realized in the window + change in unrealized between the 5-minute position snapshots at the window's edges + exits the bot does not book (below). Open positions are valued at Kalshi's last trade (`last_cents`, as the portfolio email; a market that never traded at the bot's own mark) from the first snapshot that carries it (2026-11-10; Kalshi's own `portfolio_value` is the positions at their last trade, which the portfolio email reproduces to the cent), at the bot's mark (`mark_cents`) before (the rows the reverted 10/29 deploy wrote 02:18-02:31Z 10/30 included: `LAST_TRADE_FROM`); a window that spans that snapshot leaves the change of basis out (`rebase_in`). Mark-outs stay on `mark_cents` | `realized_*`, `marks_*`, `settlements_*`, Kalshi market results |
| Net | modeled rewards + trading P&L | |
| Trading and net at the middle of the book (Jack 2027-01-01: "Do 2") | the same P&L with open positions at the bot's own mark (`mark_cents`: the mid, or the last trade kept inside a one-sided or very wide book) instead of Kalshi's last trade. Shown next to the headline net (Jack 2027-01-01: "the new one should show next to it"; the headline itself stays at the last trade), under the trading total and as two History columns; `mid_gap` on a window or a day is the dollars between the two (`Builder.mid_gap`), `pnl_mid` in the summary file. The last trade stays the basis everywhere else. 2026-12-31: trading -$883.45 at the last trade, +$63.35 at the middle. n/a on a window that reaches a day whose marks file was cached before these totals were kept: one such file is read again per build, the newest first, and the page says how many days are left (`mid_wait`). Since inception (Jack 2027-01-01: "Yes") = the archived days' own gaps (`cache/day_mid.json`: each build saves the days it knows; `--fill-day-mid` worked out 2026-11-08..12-02 once) + the 30-day window's; before 2026-11-08 the two are the same figure | `marks_*` |
| Credited | Kalshi credits by credit date (IMM-attributable when the calibration has it) | `reward_credits.csv` |

**Exits the bot does not book** are valued at Kalshi's actual settlement:
scalar settlements (NFL ladders and escalators settle at a fractional value;
until 2026-09-29 the bot booked only yes/no and logged the rest as
`manual_offset` -- all 34 such rows on 9/6-9/29 were scalar settlements, +$299
measured from the dashboard's last mark; the bot's own ledger, which dropped
them at cost, was short +$29.95) and positions that leave its book with no
record at all (4 on 9/6-9/29: markets that settled while the bot restarted,
zeroed by its startup reconcile; ledger short +$62.38). Since 2026-09-29 the
bot books both itself (scalar at `settlement_value`, void at cost; the
reconcile settles instead of zeroing), so new exits of either kind should not
appear. Only an exit Kalshi has not settled counts as a transfer at the last
mark. Results are cached in `cache/exit_results.json`.

**A position the bot dropped on a bad read and booked back** (since 2027-01-01;
Jack: "Do 2"). The drop is an exit at its last mark. Until this change the
return had no entry, so everything the lot had lost or made since it was bought
read as a loss or a gain of the day it came back: -$155.73 over five markets on
2027-01-01. The return is now booked as the drop's mirror (`build_exits`), so
only what the price did in between counts. It is found by the bot's own log line
("own-book take-back", kept in `cache/take_backs.json`; the log is read only
while a drop from the last 8 days has no return), or by the same position at the
same cost coming back with no fill. Kalshi is never asked about either half.

Days are **ET calendar
days**; the bot's own halt counter rolls at 5am CT and is shown under Risk
next to the daily-loss meter.

**Audited 2026-09-29** against sources the dashboard does not use:

- Trading P&L equals a replay of Kalshi's own records (the account's fills on
  the bot's order ids, Kalshi settlement results incl. scalar values, start
  positions from the snapshot) to the cent: 9/16 -$637.10, 9/22 -$776.20,
  9/27 -$278.51, 9/28 -$450.48, 9/29 intraday, and the 7-day window. The
  replay reproduces the bot's end-of-day positions on every market, and the
  bot's own book equals the account's positions API on all 926 open markets.
- Marks are Kalshi's top-of-book mid (1-minute candles at the snapshot minute:
  median gap 0.0c), or the last trade when the book is empty.
- Modeled rewards equal `imm_reward_recon`'s hourly cache on every market-hour
  of 80 cycle-log files, and the bot's own `reward_history` within 0.2%.
- Quoting now equals Kalshi's resting orders: 367 two-sided / 55 one-sided on
  all 422 markets, resting $8,923 vs $8,916 (top-rung pricing); run-rate equals
  the bot's status line.
- Fills (after de-duplicating the sink's double-written rows), $ traded,
  30-minute mark-outs (25 of 25 recomputed by hand), toxic-halt counts, guard
  holds, the decision mix, the program feed (680 vs 678 events, minutes
  apart), pick-off windows and the credit history all tie out.

The bot's own `pnl_today_carry` differs from the dashboard for two reasons: it
drops P&L across restarts, and before 2026-09-29 it never booked scalar
settlements.

## Sections

- **Summary:** net (hero), rewards and trading tiles with 14-day sparklines,
  pace against the same time yesterday, the cumulative intraday chart, fills
  with per-contract edge / 30-minute / to-date mark-outs, quoting now, open
  inventory with the book's worst case, halts.
- **By day** (Jack 2026-12-27: "a time series chart showing: rewards, trading
  PnL, net PnL on a per day basis; % share of quoted markets, quoted events, and
  kalshi-wide incentive rewards"). On the 7-day, 30-day and since-inception
  windows only; ET days. It covers the whole book: the filter does not narrow it.
  - **Rewards, trading and net:** modeled rewards, trading P&L and their sum per
    day, the same day rows as History. Today so far is dotted and not in the
    averages. Trading P&L starts 2026-09-07, the first full day of the position
    log; the averages use the days that have it.
  - **Share of Kalshi's programs:** markets and events the bot earned modeled
    rewards on, out of all that a liquidity program paid that day; and the bot's
    modeled rewards out of the dollars those programs paid for the day (each
    period's reward spread evenly over its time): on all events, on every market
    of the events it earned on, and on the markets it earned on alone (Jack
    2026-12-27: "Also want Reward dollars % of rewards for those events, and
    those markets"). A market counts its whole day's dollars, however little of
    the day the bot quoted it. `imm_share_days.py` works it
    out from `reward_programs.json` (read 07:50 ET daily) and the day files, so a
    day appears the morning after. `imm_dashboard_light.py` calls it, so only the
    tailnet page has this chart; the full page says so.
    `python imm_share_days.py` prints the days.
  - **What the rewards cost** (Jack 2026-12-27: "Yes", to four more metrics):
    trading loss as a share of modeled rewards, each point over the 7 days to that
    day because one day's ratio swings too far to read; modeled rewards per $1,000
    of the day's average resting dollars; and trading P&L split into that day's
    fills and the change in value of positions held at midnight ET (the Drivers
    split). Full days since 2026-09-07. The figures beside the names are totals
    over totals, and averages a day for the P&L split.
  - **Contracts filled and what each cost** (Jack 2026-12-27: "build all 3"):
    contracts filled per day, and trading loss per contract, each point over the 7
    days to that day. The loss is all trading P&L over all contracts filled, so it
    takes in the change in value of positions already held; it is not the
    mark-out of the day's fills. Full days since 2026-09-07.
  - **Reward dollars we miss, by reason:** the programs' dollars on markets the
    bot earned nothing on that day, by the decision in its selection snapshots
    (`selection_snapshot_<UTC day>.jsonl`), split by count where a market had more
    than one: never a candidate (in no snapshot), `extreme_mid`, `payout_floor`,
    `cutoff`, everything else. The snapshots do not say whether a series that was
    never a candidate is blocked or was never enrolled; the list below does. A
    day's reasons take about 15 s to read and are kept by series in
    `cache/missed_series.json`; a page build adds at most two days,
    `python imm_share_days.py --backfill N` adds N. A day only in
    `cache/missed_days.json`, the cache before the series were kept, still has its
    reasons but no series.
  - **Series behind the missed reward dollars** (Jack 2026-12-27: "build all 3"):
    the ten largest series under one reason at a time, over the window's days, and
    whether the bot is set to quote each now. Blocked (blocklisted, frozen or a
    never-scan family) and Not enrolled (on none of the bot's lists) come from the
    last scan of what the bot does not quote to list the series
    (`gap_scans_<UTC day>.jsonl`, 30 days back); a series the bot has earned on
    since that scan is Enrolled, and one in no scan is Not listed lately. It is read
    when Kalshi's program list is, once a day. A series not enrolled shows its call
    from Opportunities, which has the scores. The list says so when it covers fewer
    days than the window.
- **Needs attention:** stale heartbeat, daily-loss / manual halts, toxic event
  and side halts, risk guards, a morning email that did not send, a stale credit
  ledger, restarts, promising new launches, open pick-off windows.
- **Drivers** (below), **Movers** (its own window: the page's, or the last
  15 minutes to the last day, below), **Quoting now** (coverage, share of pool,
  yield in cents per $1 resting per day, why candidates are not quoted),
  **Opportunities**, **Risk & halts** (inventory by event, sorted by worst
  case), **Fill timing** (below), **Fills** (edge and every mark-out horizon
  per family and per fill), **History** (daily net, modeled vs credited),
  **Health**.
- **Fill timing** (Jack 2026-10-03: "a timeseries of fills throughout the day,
  and any relevant info so i can understand the shape of fills throughout the
  day"). Maker fills only, ET, following the window and the filter.
  - A family dropdown (Jack 2026-10-04: "let me dropdown to view by event
    family"): all families or one of the dashboard's, kept per browser
    (`imm.fdFam`). It narrows every panel, tile, the reading and the table;
    with a family picked, "Most filled" names its series instead. The search
    box still applies on top, but resting $ and the money curves are per
    family, so a ticker search narrows the fills only.
  - The window as three panels on one time axis (15-minute buckets up to a
    day, hourly for 7 days): contracts filled, the dollars resting in quotes
    (hourly average, from the cycle logs' `rest`), and the mark-out at the
    chosen horizon (¢ per contract, drawn from 20 contracts up). Hours where a
    long-dated market carried a size multiplier above 1 are shaded and labelled
    (×2 quiet hours, Saturday, the evening window).
  - Under them, earnings and net per hour (Jack 2026-10-04: "show chart for
    earnings by hour, and net by hour") on the same time axis. They are
    differences of the hourly family curves the Drivers sparklines use
    (`fcurves` / `days[d].fc`): earnings follow the Drivers rewards toggle
    (modeled, or at the paid rate), and net = earnings + trading, marked to
    market. Trading counts every trade of the family, not just the maker
    fills above. They are hourly at most, and only reach as far as the
    hourly detail (the last 8 days). A missing hourly snapshot moves that
    hour's marks into the next. The window totals equal the Drivers totals
    (checked 10/4 on today, 24h, 7d, yesterday, a past day and the paid rate).
  - The same panels for a typical day by ET hour, averaged over the last 7
    complete days. The money panels average the days that carry a curve. The
    shaded hours use each hour's median multiplier, so one Saturday does not
    mark a weekday's ×1 hour as larger size.
  - Tiles: contracts, earnings, net, the busiest hour, and the larger-size
    hours' share of contracts against their share of resting dollars (above
    the window's own base size). Then the mark-out and the worst hour. A
    generated reading covers the typical day's earnings and net, the
    larger-size hours' part, and the best and worst net hour. An hour-by-hour
    table follows (fill rate = contracts per $1,000 resting per hour,
    earnings/day, net/day).
  - Data: `fday` = {"h0": first UTC hour, "rest": {family: [$ per hour]},
    "mult": {ET day: [24 multipliers]}}. Multipliers come from
    `incentive_mm`'s current schedule (`long_dated_hour_mults`): global window,
    else the evening window, times Saturday. That schedule describes days
    from 2026-09-12 (the 0-9 ET ×2 start), so earlier days carry none.
- **Market drawer:** position and worst case, live quote, reward share,
  per-window P&L as new fills vs carry, 7-day hourly P&L / mark / position,
  fills with edge, 30-minute and to-date mark-outs.

## Drivers: what drove the window, and what to do about it

A family -> event -> market tree. Families promote the rewards report's
"Quiet-print & scan" subjects to top level (`family_of`), because that bucket
is most of the book. Every header sorts (default: worst net first); inside
an open family or event, the events and markets sort by the size of that
column, biggest gain or loss first; the
horizon buttons pick the mark-out column; "At paid rate" swaps modeled
rewards for what Kalshi has paid per modeled dollar.

| Column | What it is | Source |
|---|---|---|
| New fills | the window's own fills, marked to its end (or to the settlement) | `pnl - cr - cs` |
| Carry: marks (`cr`) | the position held at the window's start x (end mark - start mark); for a position that left the book, its last mark before leaving | 5-minute snapshots, `gone` |
| Carry: settled (`cs`) | that start position in a market Kalshi settled in the window, start mark -> settlement | settlement rows, resolved exits |
| Mark-out | maker fills (no pads, no taker fills), $ and cents per contract, at the chosen horizon: *at fill* = edge vs the mid of the external book the bot read the cycle before the fill (none on a 50c+ book); *5m / 30m / 4h* = the first 5-minute snapshot that long after (within 5 / 15 / 15 min); *to date* = Kalshi's settlement, else the bot's mark while held, else the external mid it quotes against, else Kalshi's touch under the bot's mark rule | `fills_*` ext_bid/ext_ask, `marks_*`, market records |
| Coverage | rewards / what the new fills lost (under 1x: the pool does not pay for the flow) | |
| Typical day | mean net per complete ET day over the 7 (and 30) days before the window; the net cell carries a sigma mark at 1.5+ sd, pro-rated to the window | `days` |
| Shape | cumulative net, hourly; "jump" when one hour holds half the trading move; ticks = code / config changes whose IMM commit subject or IMM_* knob names the family | `fcurves`, `config_history_*`, `git log` |
| Quoting / Est $/day | resting now / the estimator's rewards on what rests now | last cycle |
| Exp. net/day | a model: est $/day now + the last 7 days' average trading P&L per day | |
| Worst case | loss from today's marks to settlement if everything goes against the book, netted per event: across its strikes when every market prices one number, across names when Kalshi marks it mutually exclusive; mention words and unread structure count in full. On a past day: the book at that day's close | Kalshi market / event records |

The three trading parts add up to trading P&L exactly; the tie-out to Kalshi
(`imm_dashboard_verify.py`) is unchanged. Above the table: the window's P&L
bridge (rewards -> new fills -> carry -> net) and the mark-out heatmap
(family x horizon, blue made money, red lost, capped at +/-5c). Row notes say
what settled, the biggest market, a jump, halts and pick-offs (yesterday and
today), guard holds, accrual projected under the $1 floor this period, and the
changes that name the family.

**Paid rate** = credited / modeled per family from `imm_reward_recon`'s
calibration (settled events only). The calibration's post-amendment
`series` (written by `write_calibration` since 2026-10-01) carries the RAW
estimate, so the rate covers the $1 floor and the model error together;
until the next recon run the page falls back to the lifetime series on the
FLOORED estimate (model error only) and says so. Account credits include other
bots quoting the same markets.

**Kalshi reads.** Market records (strike type / floor / cap, value now) are
cached in `cache/markets_meta.json` forever for the structure and for 30 min
(a market traded in the last day) or 3 h (older) for the value, at most
`MARKET_READ_BUDGET` (1,500) tickers per build; event exclusivity in
`cache/events_meta.json` (`EVENT_READ_BUDGET` 60 per build). A cold cache
fills in over a few builds; until then the worst case counts unread markets in
full. Multi-horizon mark-outs are cached per fill in `cache/markouts_h.json`
(seeded from the old 30-minute `markouts.json`); a completed marks file is
re-parsed only while it still owes a mark-out, so the first build after the
upgrade re-reads the history once (~30 s).

## Any past day

Every ET day the cycle history covers (30 days) can be opened as its own
window, computed exactly as "Yesterday" is: rewards, trading P&L, net, the
intraday curve (15-minute steps), drivers, movers (with start and end-of-day
positions) and fills. Open a day by clicking it in the Daily history table or
either history chart, from the day picker beside the window buttons, with the
◀ ▶ buttons or the left/right arrow keys, or with a link such as
`imm_dashboard.html#2026-09-28`. Quoting, inventory, halts, opportunities and
health always show the book now; a banner says so. Days before the position
log (2026-09-06) show rewards only. The ET-midnight position snapshots are
kept for the whole history (`edges` in the marks cache), so a month-old day
measures P&L between the same snapshots its history row uses.

A build fixes "now" when it starts and ignores log rows written after it, so
a slow build cannot pull a window's end edge back to an older snapshot.

**Window edges line up with the snapshots.** A 5-minute position snapshot is
stamped at its cycle's start but written after that cycle booked its fills
and settlements, while the bot writes the matching realized row only at its
next state save (37s later on median, 2+ minutes at the 90th percentile). So
each realized row is dated by the cycle that booked it (the fills log's
`cycle_ts`; a settlement's or offset's own cycle), and a vanished position by
the first snapshot without it. Without this, a window ending on that snapshot
held the position change but not the realized P&L (9/30: -$5.80 shown for a
true -$12.80 on one gas market).

`imm_dashboard_verify.py` lists apart any market whose end position Kalshi's
fills on the bot's orders cannot reproduce: there the bot's own book was
edited without a fill (a state restore, a reconcile adopting someone else's
fill), and the dashboard follows the bot's book. First seen 9/30 on
KXMLBSEASONGAMES-27-2425 (book -47.36 vs fills -25.00 until the 0077bd5
restore), worth about $1-2 a day.

## Movers: the last 15 minutes to the last day

Jack 2026-10-16: "in 'Movers' section ... i should be able to select in last
15min, last 30min, last hour, last 3 hours, last day". The Movers header has
its own window buttons, kept per browser: the page's window (the default),
15 min, 30 min, 1 hour, 3 hours, and 1 day (the 24h window).

Columns (Jack 2026-11-05): Largest trading P&L moves splits trading into
new fills and carry (`cr + cs`), as Drivers does; hovering a Trading cell shows
realized vs the change in marks, and a Carry cell re-marked vs settled. Top
reward earners shows each market's est $/day now (a dash when not quoting).
Quoting now's Quoted events table shows the window's net, rewards and trading.

The four short windows (`SHORT_WINDOWS`) run between two 5-minute position
snapshots: from the snapshot nearest their length before the newest one, to
the newest. Trading P&L is exact between the two. Rewards are the modeled
accrual of the cycles in between: a cycle's accrual covers the gap before
it, and the cycle log stamps a snapshot's own cycle at the snapshot's whole
second, so the window takes the cycles stamped after the start snapshot, up
to and including the end one. The note beside the buttons gives the clock
times, and a gap in the snapshots shows there as a longer or shorter span.
With no snapshot in the last 15 minutes the windows end at the build and
their P&L reads n/a. The page rebuilds every 10 minutes, so "last 15 min"
means the 15 minutes before the newest snapshot the build saw.

To serve them, the parsers keep `FINE_SPAN` (3.5 h) of per-cycle rewards
(`fine` in `parse_cycle_file`) and of every snapshot (`fine` in
`parse_marks_file`). A completed UTC-day file keeps that tail in its cache
entry while a short window still reaches into it (the first hours after
00:00 UTC) and drops it afterwards. An entry cached before the tail existed
is re-parsed once, when it is needed. Only markets that moved, earned,
filled or settled in a short window go on the page.

## New launches and "promising"

Events are grouped by series. A series that already had events before the
window is a **routine re-listing** (daily rain, state gas, weekly YouTube...)
and is hidden unless flagged. `left` = pool $/day x time left in the programs,
so a 15-minute program at $480/day counts as the $5 it holds.

For new series nothing quotes, the dashboard runs the bot's own estimator
(`build_meta` + `_estimate_candidate_yield`, the 7:20 email's path) on the
biggest-pool markets (3 per event, 120 book reads per hourly refresh, biggest
pools first). **Promising** = modeled >= $3/day (or >= $1.50/day at >= 2%/day
ROI) and >= $3 over the time left, not off by a standing decision (blocklist,
freeze, open-scan family exclusion). **Unestimated pool** = no estimate yet but
>= $500 left. These are models: standard ladder, full coverage, no competitor
response.

## IMM Pocket (the phone page)

Jack 2026-10-03: "how can i ensure ... #drivers can be seen on mobile?",
then "abbreviated to just the top section and families table", then
"Scheduled Claude task every 30min". The full page cannot reach a phone (a
file on this PC, 12 MB), so **IMM Pocket** is a private claude.ai page at
https://claude.ai/artifact/4qqWauCV23mEMCUT1g8Lj9 (Claude app or claude.ai,
signed in as Jack).

- **Contents.** The summary hero (net, rewards, trading, at this time
  yesterday), the cumulative curve, the four tiles, and one row per family,
  with tap-to-expand detail:
  - new fills, carry: marks, carry: settled
  - fills and the 30m mark-out, edge, to date
  - coverage, worst case
  - quoting now, est and exp $/day, typical full day

  Windows: Today / Yesterday / 24h / 7 days.
- **Numbers.** `imm_pocket.py` reads the `const D` model out of the built
  `imm_dashboard.html` and adds it up the way the page does (aggregate /
  addM / derive / baseline). It ties to the page: 9:55 ET 10/03, net +$618,
  rewards $1,009, trading -$391, fills 69, 1,771 markets quoting, worst
  case -$14,882.
- **Top events (2026-10-12).** Jack: "when I click into a family, I should
  be able to see the top events contributing". An expanded family opens with
  its 8 biggest events by |net| in the window. The rest are summed in one row,
  so the list ties to the family row. Titles come from the dashboard's
  `cache/event_titles.json`, then `cache/pocket_event_titles.json`. That file
  is filled from Kalshi's public `/events/{ticker}`; a 404 falls back to the
  parent event, then the series. It fetches at most 60 per build; `--no-fetch`
  skips the fetching.
- **Writes.** `imm_pocket.json` (~90 KB) and `imm_pocket.html` (the template
  with the data embedded), both beside the dashboard.
- **Refresh: on request only (Jack 2026-10-10).** His words: "i dont want
  it to always run. but i want to be able to call on it to refresh at any
  time through claude". Say "refresh IMM Pocket" (or `/imm-pocket`) in any
  Claude session on the PC, including one reached from the phone through
  Remote Control. That runs the user-level skill
  `~/.claude/skills/imm-pocket`:
  1. `python imm_pocket.py --summary`
  2. ArtifactData `get` (for the version), then `set` of `pocket/latest`
     from `imm_pocket.json` with `if_version`. An open page redraws without
     a reload. Both steps are allowlisted in `~/.claude/settings.json`, so a
     normal desktop session doesn't prompt.

  A session without ArtifactData (a plain CLI) runs `imm_pocket_publish.py`
  instead. It rebuilds the page, and one headless Claude Code run (Haiku,
  `claude -p --restricted`, only Read and Artifact) reads the live page and
  `imm_pocket.html`, then republishes it. That costs ~$0.08-0.20 at list
  price, and a page open on the phone needs a reload. The run sets
  `CLAUDE_CODE_ENTRYPOINT=claude-desktop`, because the CLI's Artifact tool
  exists only under the desktop app's entrypoint (undocumented; Jack's call
  10/10). Its log is `imm_pocket_publish.log` in the dashboard folder. The
  outcome comes from the Artifact tool's own result, not the model's reply
  (12/26: a refused publish was logged as ok): a refusal is logged FAILED
  with the tool's reason, exit 1.

  Nothing refreshes it on a schedule. The scheduled paths were removed:
  - The desktop routine "imm-pocket-refresh" stops on an ArtifactData
    prompt with no "always allow". It is retired and disabled.
  - A session's CronCreate timer dies with its session.
  - The 30-minute Windows task "KL imm pocket" (10/10, a87652f) was
    deleted the same night.

  The page shows whichever build is newer, the embedded one or
  `pocket/latest`. The chip at the top says Live (database), Fresh (the
  embedded copy) or Stale (over 60 min, with a tooltip asking for a
  refresh).
- **Template changes.** Edit `imm_pocket_template.html`, then run
  `python imm_pocket_publish.py` to republish the page.

## Knobs (environment)

`IMM_DASH_DIR`, `IMM_DASH_HISTORY_DAYS` (30), `IMM_DASH_API_TTL_MIN` (60),
`IMM_DASH_PROGRAMS_TTL_MIN` (30), `IMM_DASH_PROMISING_EST` (3.0),
`IMM_DASH_PROMISING_LEFT` (500), `IMM_DASH_EXTRA_PER_EVENT` (3),
`IMM_DASH_EXTRA_MAX_BOOKS` (120), `IMM_DASH_TITLE_BUDGET` (80),
`IMM_DASH_MID` (1; 0 leaves out the figures at the middle of the book),
`IMM_DASH_RETURNS` (1; 0 books a returned position the old way).

## Guarantees

Read-only: GETs against Kalshi through the same code the morning emails use;
nothing places, amends or cancels. Writes only under `DASH_DIR` (the page,
`imm_dashboard_summary.json`, `cache/`, `programs_seen.json`). Completed UTC-day sink files are parsed once
and cached on size:mtime; the live day's files are re-parsed each run.
Output lines are ASCII-safe (stdout is reconfigured with `errors="replace"`).
