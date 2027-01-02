# Polymarket US incentive market maker (`polymarket_imm.py`)

The Kalshi IMM's strategy (INCENTIVE_MM_STRATEGY.md) pointed at Polymarket US's
Liquidity Incentive Program. Built 2026-10-04. **The fair test trades real money since
2026-12-29** (Jack: "Start live"); every other way of running it is paper by default.

**To turn it off:** an empty file named `HALT` in `run-logs\polymarket-imm\`. Every order is
cancelled at the next pass, normally within 20 seconds. What it already bought stays. If the
bot or the PC dies, its orders expire within 15 minutes.

**To restart it (new code):** `restart_polymarket.ps1`. Its orders stay up; see "A restart keeps
the orders" below.

The runs so far:
- **October 2026 pilot (live, 10/04 to 10/18).** Joined whatever touch it found, with no
  opinion of its own. The credits came in well under the model, and the fills cost about as
  much as they paid. It ended without a clean stop: its last status still listed resting orders.
- **The fair test (paper 2026-12-28/29, live from 2026-12-29).** Quotes where something
  outside Polymarket is watching the market (Kalshi's book, or a weather forecast) and, since
  2026-12-31, the kinds Kalshi's bot quotes without a fair too. See "The fair test" and "Live" below.

| File | What |
|---|---|
| `polymarket_us_client.py` | Signed REST client (Ed25519). Reads go to the signed host: the public gateway is Cloudflare-throttled (429 after ~5 requests). |
| `polymarket_imm.py` | The bot: universe, scoring, selection, quoting, paper fills, risk, logs. |
| `polymarket_fair.py` | The fair test's values: ski snowfall from `resort_snow_fair.py`, and Kalshi's middle where Kalshi lists the same question. |
| `polymarket_own.py` | Which kinds are quoted on Polymarket's own price, when they are out, and that price. |
| `polymarket_noaa.py` | Values for the daily weather Kalshi lists no same bet on (Des Moines, gusts, snow), from NOAA's hourly forecast. |
| `polymarket_yields.py` | Values for Treasury yields, from the live yield the Kalshi bot writes down. |
| `polymarket_homes.py` | The check on home values: the Kalshi bot's Zillow model, 15c either way. |
| `polymarket_match.py` | Finds new events by itself: which Polymarket reward markets ask a question Kalshi lists too. |
| `polymarket_board.py` | For the page: the reward markets the bot does not quote and why, the new ones and the coming ones. Places nothing. |
| `polymarket_risk.py` | Kalshi's risk controls for the fair test: what a fill, a sweep, the tape or a loss stops, and for how long. |
| `polymarket_live.py` | What Polymarket says happened to our orders: our fills from its trade list, checked against its position list. |
| `polymarket_feed.py` | Live only. Polymarket's own streams: every book we quote, and our fills. Kalshi's stream, as an alarm for a price that moved there. |
| `polymarket_watch.py` | Every 5 minutes: one email when the live bot stops (and one when it is back), hits a stop, passes a limit, has under half its orders out, a stream is down 30 minutes, an event's fills of the day are $25 down, or new paying markets are not quoted for want of a price. |
| `polymarket_daily.py` | One email a day at 7:15am ET on how the live bot did yesterday. |
| `polymarket_review.py` | For that email: why the day went as it did and what to do about it, by rule and by a Claude run that can only read. |
| `polymarket_imm_eval.py` | Scores a run by program. `--fair-test [--live]` prints the test's days against its pass bar. |
| `test_polymarket_{imm,fair,own,noaa,yields,homes,match,board,risk,live,feed,watch,daily,review,imm_eval}.py` | `python -m unittest <name>`. `live` runs the whole bot against a made-up exchange: fills, restarts, lost orders, refusals, every stop. |
| `run_polymarket_imm.ps1` | October's restart-forever launcher (`-Live` for real orders). Not registered as a task. |
| `register_polymarket_fair_test.ps1` | Task "KL polymarket fair test", at logon plus a 15-minute watchdog. `-Live` = real orders, plus task "KL polymarket watch". |
| `restart_polymarket.ps1` | One restart of the live bot with its orders left resting. Says how long nobody watched them. |
| `register_polymarket_daily.ps1` | Task "KL polymarket daily email": 7:15am ET, then every 15 minutes for 3 hours until it has gone out. |

Credentials: `%USERPROFILE%\.polymarket_us\credentials.json` (`key_id`, `secret_key`),
or the `POLYMARKET_US_KEY_ID` / `POLYMARKET_US_SECRET_KEY` env vars. **Never in this
repo: it's public.** Make keys at polymarket.us/developer; Retail keys only (UUID key ID
plus a 64-byte base64 Ed25519 secret).

## Commands

```
python polymarket_imm.py --scan        # rank reward markets once (no orders)
python polymarket_imm.py               # paper loop: live reads, simulated orders + fills
python polymarket_imm.py --once        # one cycle
python polymarket_imm.py --preflight   # validate the orders --live would send (nothing placed)
python polymarket_imm.py --live        # REAL orders (--budget / --max-markets / --periods override env)
python polymarket_imm.py --cancel-all  # cancel every open order the bot journaled
python polymarket_imm.py --earnings 7  # rewards Polymarket actually credited
python polymarket_imm.py --fair-test --live       # the fair test, REAL orders (the task runs this)
python polymarket_imm.py --fair-test --preflight  # check the orders it would send (nothing placed)
python polymarket_imm.py --fair-test --scan       # what it would quote now
python polymarket_imm_eval.py --fair-test --live  # PASS / FAIL / RUNNING, day by day
python polymarket_watch.py --dry                  # what the alert would say now
```

Logs: `run-logs\polymarket-imm\{paper,live}\`, the fair test's in `...\fair-test\{paper,live}\`. Files there:
- `status.json`: heartbeat, markets, orders, positions, estimated accrual.
- `cycle_*.jsonl`: per market per cycle: touch, depth, our share, est $/day.
- `selection_*`, `orders_*`, `fills_*`, `toxic_halts_*`, `daily_*`.
- `order_journal.jsonl`: live order ids, used for crash cleanup.
- `halts.json`: markets halted now.
- Fair test only: `state.json` (what a restart picks up: our positions, the day, the stops now on), `risk_*.jsonl` (each stop as it starts), `pnl_*.jsonl` (every 5 minutes: the day's modelled rewards and trading P&L, by market, with our mark and the last trade), `last_trades.json` (the last trades at the closes before those rows had them), `earnings.json` (what Polymarket paid, by day and family), `watch.json`, `resume.json` (live: what the next run needs to go on with the same quotes at once).

Drop a `HALT` file in `run-logs\polymarket-imm\` to cancel everything and idle.
Fair test only: an `UNWIND_ONLY` file in its run folder quotes only what closes a position.

## The program, as the bot models it

Source: docs.polymarket.us/incentives/liquidity.md and polymarket.us/rewards.

**Scoring.** Each second the exchange takes a random snapshot.
- Each order scores `discountFactor^(ticks from its side's best) × size`.
- The walk goes out from the best one whole level at a time until `targetSize`. The level that crosses the target scores in full; deeper levels score zero.
- A side that never reaches the target pays nobody.
- Each qualifying side normalizes to 1.0. One-sided quotes are allowed.
- This is Kalshi's **pre-2026-07-30** rule: there's no target/5 reference price and no both-sides requirement.

**Max Spread** (optional; by 12/28 every daily program on politics, the Fed, CPI, GDP and payrolls had one, 4.5c; ski snowfall had none).
- Both sides must reach the target, and each side's size-adjusted price (where its walk lands) must be within maxSpread of the two prices' midpoint.
- Otherwise nobody is paid for that second.

**A daily program's end.** A program paid by the day carries an `end`, and the reward list can show it for a while after. From that moment the bot takes its orders out of the market (unless another program pays there). On 2026-12-31 the same programs were listed again 16 to 54 minutes later, so it then asks the list every 2 minutes, for these markets alone (`symbols=`, 200 a request, about a second), and its quotes return as they were at the first pass after one is back; a ranking follows. After 2 hours the half-hourly read of the whole list is left to find them. `programs_awaited` in `status.json` is how many it waits for.

**Pools.** `rewardPool` is per time period and **shared across the program's markets for an event**.
- The bot splits it evenly over the event's markets in the program. By default it groups an event by the slug through its date (`event_key`); the fair test groups by the market's `question` text (`pool_key`), which is what October's payouts followed: markets sharing one question across deadlines shared one pool (3-37% of the split assumed), single-date questions paid 75-100% of it.
- That ski resort-dates each have a pool of their own is **inferred from the same rule, not yet paid out**.

**Periods.**

| Period | Window |
|---|---|
| `early` | listing → 6h before the event |
| `day_of` | 6h before → start (daily weather: the 6h before its day begins) |
| `live` | start → settlement (**off by default**) |
| `daily_event` | midnight–midnight ET |

**Payout.** Calculated within 5 business days after the period ends, then credited within 2 business days. A day's total under $1 is forfeited; the minimum is not per market. `--earnings` reads the ledger.

**Fees.** Takers pay 0.0695·C·p(1−p). Makers got a 0.0125·C·p(1−p) rebate on each fill until 2026-10-19; since then it takes $10M of maker volume a month to get any, so ours is zero (every fill of the live test shows 0).

## Strategy defaults (micro-probe sized)

| Env var | Default | Meaning |
|---|---|---|
| `PMIMM_LEVELS` | `0:50` | ticks behind the touch : contracts per rung |
| `PMIMM_MAX_MARKETS` | 10 | |
| `PMIMM_MAX_PER_EVENT` | 1 | per cluster: one bet across deadlines, lines and complementary sides (`cluster_key`) |
| `PMIMM_BUDGET` | 200 | $ reserved (live: also capped by buying power) |
| `PMIMM_POS_CAP` | 100 | net contracts per market. The side that adds exposure halves at 50 and stops at 100. |
| `PMIMM_MIN_PERIOD_INCOME` | 1.50 | expected $ per market per period to enter |
| `PMIMM_MIN_JOIN` | 10 | contracts an external level needs before we join it. Dust at the touch isn't followed: live 10/4, a 0.21-contract order flipped one market's quotes every cycle. |
| `PMIMM_PERIODS` | `daily_event,daily` | (the fair test adds the `day_of` pools of daily weather, `Config.day_of_programs`) game-day `early,day_of` opt-in (paper 10/4: an ITF match's bid swept 3x in 35 min); `live` at your peril |
| `PMIMM_STANDDOWN_MIN` | 15 | stop quoting a game this long before it starts |
| `PMIMM_DAILY_LOSS` | 50 | an equity drop from the ET-day anchor of this much halts the day |
| `PMIMM_FILL_COOLDOWN_S` | 300 | side pause after any fill |
| `PMIMM_TOXIC_MOVE` / `_HALT_S` | 0.05 / 1800 | mark ≥5¢ against a fill within 5 minutes halts the market |
| `PMIMM_UNIVERSE_S` | 900 | re-rank cadence (runs on a thread) |
| `PMIMM_CANDIDATE_BOOKS` | 300 | books read per re-rank |
| `PMIMM_CATEGORIES`, `PMIMM_INCLUDE_PROGRAMS`, `PMIMM_EXCLUDE_PROGRAMS` | | filters (regex on programId) |

**Quoting.** The bot uses the IMM's rules:
- Join the external touch. Never improve it or cross it; orders are post-only (`participateDontInitiate`).
- Quote only rungs inside the walk.
- Drop a side that can't reach the target even with our size.
- Stand down on one-sided or crossed books and outside the 5–95¢ mid band.
- Halve the long-shot side when mid ≤ 20¢ (the ask: selling there risks 80¢ or more) or ≥ 80¢ (the bid). Buying at 10¢ is at full size: it risks 10¢.
- Orders are GTD with a 15-minute expiry, so a dead bot's quotes die. If the exchange refuses the GTD format, the bot falls back to GTC on its own.

**Selection.** Rank by estimated $/day ÷ reserved $, then fill the budget.

**The reward estimate.** Our share is computed from the live book with our quotes overlaid:
`(bid share + ask share) / 2 × the market's pool slice`.

**Paper fills** (`paper_fill`). An order joins the back of the queue at its price. It fills in full when the other side reaches its price, and otherwise by the size that traded at its price beyond what stood ahead of it. After a gap in the readings (15 minutes) nothing is guessed from volume. October's paper runs filled an order whole on any print through it.

## The fair test

`--fair-test` is the same bot with one more rule: **no fair value, no quote.** For the kinds Kalshi's bot quotes without a fair, the fair is Polymarket's own slow middle (see "Markets on Polymarket's own price").

**Where a fair comes from** (`polymarket_fair.py`):
- **ski**: season snowfall by resort and date, priced by `resort_snow_fair.py` (gauge history, forecast, the last wet hour). A child process writes a pass every 20 minutes. **Its level is Polymarket's own middle** at the first dry read, followed over about a day; gauge reports and the forecast move it from there. It catches weather, not a book that was wrong from the start, and it has no fill record yet (Kalshi's resort markets never filled us). No fair while it snows or rains there and for an hour after, when the morning gauge report is late, or in the last 3 days before the date.
- **twin**: Kalshi's middle where Kalshi lists the same question (2028 nominees and president, the 50 states' 2028 winners, three state primaries, France, the Fed, CPI, GDP, payrolls), only while Kalshi's book is 3c wide or less with 10+ contracts on both sides. A name that does not match exactly is not quoted. The president markets differ in rules: Polymarket pays on winning the election, Kalshi on who is inaugurated.
- **How often Kalshi is read** (since 2026-12-30): the markets we quote at every pass (every 20 seconds, or as soon as 5 after the last when a stream wakes it), their order books in one read of up to 100 markets, and the pass waits up to 2 seconds for it, so its quotes use that price. Everything else once a minute from Kalshi's market list, as all of it was before. A read that fails or is late changes nothing. The 3c jump rule holds a price against every read of the last 80 seconds, so more reads do not make a move look smaller. `fairs.each_pass` in `status.json` has the last such read and how many passes went on without theirs. **To turn it off:** an empty file `each_pass_off.txt` in the run's `fair\` folder; no restart needed.
- **Why order books, and not the market list** (measured 2026-12-30 against Kalshi's stream, on 20 busy crypto markets): the list was behind in 1,822 of 4,080 answers, by 6 to 8 seconds in the middle and up to 24. The order books were current in 1,739 of 1,740. So a read of the list never overwrites an order book read less than 30 seconds before it (`LIST_LATE_S`).
- **Kalshi's stream** (Jack 2026-12-30: "Why not do kalshi live stream ?", "Yes"): it watches the books of the markets we quote, and when a middle is 1c or more from the one the last pass priced from, the next pass comes early, at least 5 seconds after the last one began. It never prices anything: that pass reads the order books itself. A level under 10 contracts does not count, as for a fair. While it is down the bot goes on reading Kalshi at every pass. `stream.kalshi` in `status.json` has how many books it holds and how often it called. **To turn it off:** an empty file `kalshi_stream_off.txt` in the run's `fair\` folder; no restart needed.
- **state winners** (added 2026-12-29): `pvwc-usp-<state>-2028-11-07-<dem|rep>` against `KXPRESSTATE-<STATE>-28-<D|R>`, one read of the whole series. Polymarket pays on the statewide vote, Kalshi on the most electoral votes in the state. They would part only on a tie, or if a state gave its electors to the national winner (the popular vote compact). Their tick is 0.1c, so a book sits past Kalshi's middle more often than not. Since later on 2026-12-29 a state quote may sit up to 1c past it (`STATE_SLACK`; 0 = never past it): more states and more second sides, for up to 1c a contract given away on a fill. In `status.json` and the daily rows they are the family `states`.
- **Kalshi's price on ski** (added 2026-12-29). Where Kalshi asks the same resort for the same or an easier amount, its price is a limit on ours: a Polymarket bid never above what Kalshi's sellers ask for a snowfall at least as easy, an ask never below what its buyers bid for one at least as hard, with 10+ contracts there. It covers 6 of 17 resorts and the bot will not rank ski before it has read them.
- **daily weather** (Jack 2026-12-30: "Quote daily weather too"): the day's highest or lowest temperature (`tc-temp-<city><high|low>-<date>-gte42lt43f` against `KXHIGH...` / `KXLOWT...`, 9 cities' highs and 3 cities' lows) and whether it rains (`raincli-rain-daily-<date>-<station>` against `KXRAIN`, 8 cities). Its pools pay only in the 6 hours before the day begins: 18:00 to midnight ET for New York, Miami, Philadelphia, Atlanta and all rain, an hour later for Chicago and Austin, three for Los Angeles, San Francisco and Seattle. It is quoted then and at no other time; a ranking runs when a window opens and when it ends, and everything is out when the day begins.
  - *The same bet, checked:* Polymarket pays on the weather service's daily climate report, Kalshi on The Weather Company's number for the same station. From 11/01 to 12/30 Kalshi's number was the report's on 528 of 528 city-days for temperature, and on 345 of 345 for rain (0.01 inch or more, a trace is no on both).
  - *A temperature behind a thin Kalshi price* (Jack 2026-12-31: "Yes"): where Kalshi's best price holds under 10 contracts on a side, the fair is the middle of the best levels that hold 10 or more, if those are 3c apart or less (`deeper` in `known_fairs`). A full best price gives the fair it always did. Scored on Kalshi's archived order books of the evenings before, 5/08 to 12/30, the nine cities' highs, fairs of 5c to 95c; "miss" is the squared miss against the result over what a perfectly calibrated price would have (1 = calibrated):

    | | Books | Miss | Kalshi's middle 15 minutes later, on average |
    |---|---|---|---|
    | a full best price | 78,612 | 0.962 | 0.5c away, over 3c in 4.0% |
    | a thin one, read deeper | 48,841 | 0.986 (0.000 to 0.048 more, by day) | 1.2c away, over 3c in 7.7% |

    Levels of 5, 20 or 50 contracts scored the same (0.985 to 0.990), and so did 15 other cities (0.943 against 0.951). The lows have 40 evenings of last summer in other cities (108 books, 0.825 against 0.827), so theirs is a thin check. Rain has no such archive and stays at the best price. **To turn it off:** an empty file `weather_deeper_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
  - *A temperature in a wide or one-sided Kalshi book* (Jack 2026-12-31: "we should have a temperature fair just like how kalshi weather bot has one, so the 24 wouldn't stay out") has a fair too: Kalshi's middle, up to 20c between its bid and ask, and where one side is missing, if the other is within 3c of the end (a range sold at 1c that nobody bids on is worth 0.5c). The Kalshi weather bot's own model was tried for the job, and lost to that middle at nearly every width. The nine cities' highs of May to November on 1,516 evenings, mean squared miss x 10,000 a market (less is better):

    | Kalshi's book | Markets | Kalshi's middle | The weather bot's model | That model held inside Kalshi's bid and ask |
    |---|---|---|---|---|
    | 4 to 5c wide | 1,127 | 1,645 | 1,796 | 1,647 |
    | 6 to 8c | 521 | 1,822 | 1,844 | 1,809 (too close to call) |
    | 9 to 12c | 110 | 1,783 | 1,887 | 1,801 |
    | 13 to 20c | 25 | 1,818 | 2,072 | 1,843 |

    NOAA's blend did worse still on 527 events of November and December, the lows among them (4 to 5c: 2,196 against 1,495). A middle that only moves inside the book it came from is no jump. Rain stays at 3c. **To turn it off:** an empty file `weather_wide_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
  - *What Kalshi has no same bet for* (Jack 2026-12-30: "Build fairs for all of them") has a fair of our own. Each was scored on days it had not seen, by its mean squared miss x 10,000 a market (less is better):

    | | Fair | Its score | To compare |
    |---|---|---|---|
    | A temperature range one degree off Kalshi's | a line through the six books of Kalshi's event (`_curve_fair`), 3c band | 940 (391 events, 11/01 to 12/29, 21:00 ET) | 926 = Kalshi's prices at its own ranges |
    | Snow, 0.1 inch or more (`snowcli-snow-daily-`, 13 airports) | NOAA's hourly blend (`polymarket_noaa.py`), 4c band | 346 to 365 (2,155 airport-days since 10/2025) | 830 = the usual for the season |
    | Peak gust (`windcli-wind-daily-`, LaGuardia, Midway, Seattle) | the same | 957 to 964 (808 days) | 1,351 |
    | Des Moines's high | the same | 1,317 to 1,350 (270 days) | 2,092; on Kalshi's cities a model like it scored 1,206 and Kalshi's books 944 |

    Des Moines is the weakest: ranges it called under 5% came true 9% of the time.
  - *The line* needs all six books of the event 20c wide or less (5c with `weather_wide_off.txt`), levels under 10 contracts not counted, and middles that add up to 1 give or take 0.10. Where a book is over 5c it scored 1,000 to 1,016, and NOAA's blend 1,447 to 1,471 on the same ranges. It is read with the order books of all six at every pass, and Kalshi's stream watches all six.
  - *NOAA's child* (`polymarket_fair.py noaa`) runs every 20 minutes in the hours something pays, reads the newest run (40 to 80 minutes old when it is posted) at a few kB a station, and takes seconds. A fair older than 50 minutes is no fair, and a run older than 6 hours is no source. A snow bid never goes over what Kalshi sells a trace of snow for at that airport. Its files in the run's `fair\` folder: `noaa_in.json`, `noaa.json`, `noaa_places.json` (where each station stood in the file), `noaa.log`.
  - **To turn these four off** and keep the bets Kalshi lists too: an empty file `weather_models_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
  - *Left out:* rain in a city without a Kalshi market, rain and snow over more than one day, and airports without a model.
  - *Its limits:* 50 a side, no overnight size-up, 61 minutes out on the side of a fill, one dollar cap over the whole evening (`weather` in `group_caps`), each city's rain an event of its own.
  - `est_day` in `status.json` is what the evening's 6 hours pay, not 24 hours at that pace.
  - **To turn all daily weather off:** an empty file `weather_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- **Coins** (Jack 2026-12-31: "Crypto can have a fair value bot simjlar to the kalshi crypto bot"): the weekly ladders on a coin's price on Friday at 5 PM ET, off Kalshi's middle for the same strike.
  - *The same question* (both sites' rules, read 2026-12-31): the average of the same index's last 60 seconds before 5 PM. Kalshi writes "$50,000 or above" as above 49,999.99, and `_COINS` holds how far under the round number each coin's may sit. A range is the same only when both its ends are.
  - *Matched:* Bitcoin above (`KXBTCD`) and ranges (`KXBTC`), Solana above (`KXSOLD`) and ranges (`KXSOLE`), XRP above (`KXXRPD`). Every market of such a ladder is read, those Kalshi lacks too, because each takes its part of the pool.
  - *Strikes Kalshi does not list* (Jack 2027-01-02, of 81 of them the alert listed: "theze should quote"; `_coin_beside`, `_beside_fair`). Polymarket's ladders reach further out than Kalshi's (Bitcoin from $28,000 to $67,000 against $36,500 to $61,000 that week), and XRP's strikes fall between Kalshi's. *Past the end of Kalshi's ladder* such a strike has a limit one way and no middle. "$28,000 or above" is likelier than Kalshi's lowest strike, so it is worth at least what Kalshi's bidders pay for that one: a bid 1c under it, never an ask. "$61,500 or above" is a part of Kalshi's highest, and a range or one of Polymarket's two ends inside the "below" or "above" that ends Kalshi's ranges is a part of that: worth at most Kalshi's ask, so an ask 1c over it, never a bid. The limit needs 10 contracts behind it. *Its book needs no other side* (`Fair.one_way`, `build_quotes`): at 97c a near-certain strike has bids and no offer to lead, and its middle is outside the 5c to 95c band by its nature. The bot still only joins a level that is there. *Between two of Kalshi's strikes* whose books are fairs it is on the straight line between their middles, quoted both ways like any other coin; left out in turn on the four ladders of 2027-01-02, a strike was 0.5c from the line between the strikes two apart on average and 2c at most (69 strikes, one reading, at twice the distance). Where only one of the two has a price on the side that limits ours, that limit alone. On the first reading 62 of the 81 had something to rest ($3,039 at 50 a side): the 19 Bitcoin ranges under $37,000 did not, because Kalshi offers that whole end at 3c and Polymarket's offers stand at 2c and 3c. An empty file `coin_ends_off.txt` in `run-logs\polymarket-imm\fair-test\` takes them out again at the next pass, no restart. Not changed: a strike Kalshi lists with a one-sided book stays out, and so does one it prices outside 5c to 95c.
  - *Left out:* Ether (Kalshi has other strikes), XRP's ranges (Kalshi cuts them narrower), weekly "will it hit" (Kalshi lists none by the week), up or down, and the monthly and yearly ones.
  - *Why Kalshi's middle and not our model:* the middle was nearer the result than the model at every hour tried, and the two together were no better. Squared miss x 10,000, less is better, `KXBTCD` on 45 settled days, strikes at 5 to 95c:

    | Hours before 5 PM | Strikes | Kalshi's middle | The Kalshi bot's model | Half and half (its calmer version) |
    |---|---|---|---|---|
    | 23 | 978 | 1,437 | 1,496 | 1,468 |
    | 18 | 951 | 1,302 | 1,342 | 1,301 |
    | 12 | 729 | 1,117 | 1,192 | 1,119 |
    | 8 | 826 | 1,168 | 1,257 | 1,177 |
    | 5 | 557 | 1,148 | 1,205 | 1,149 |
    | 3 | 433 | 1,241 | 1,338 | 1,265 |
    | 1 | 238 | 1,406 | 1,553 | 1,460 |

    The rule Kalshi's bot quotes by (2c outside the model's whole band) leaves 15 to 17c between bid and ask there and up to 40c in the last hour; that far from the best price the reward is next to nothing.
  - *1c inside it* (`COIN_SLACK`): a bid stays 1c or more under the middle and an ask 1c or more over it, since the coin moves between two reads. 0.5c did worse where a fill needs a trade past our price, and 2c about the same.
  - *Out for the last 12 hours* (`COIN_LAST_H`), from 5 AM ET on the Friday. A strike near the price then swings on the minute. Of the stops tried (none, 6, 12 and 24 hours) it did best on Bitcoin's strikes.
  - *A fair lasts 2 minutes* (`COIN_MAX_AGE_S`), not 5, where a read of Kalshi fails. The jump rule is the one of all twins: 3c within a minute and the whole ladder is out for 5 minutes.
  - *Its limits:* 100 a side, no overnight size-up (coins trade all night), one dollar cap for each coin's week (`coin` in `group_caps`; Jack 2027-01-01, of that limit: "on each crypto coin"): Bitcoin's two ladders of a week share it, Solana's have their own, XRP's theirs. Until then all coins of a week shared one, because they move together; an empty file `coin_each_off.txt` in `run-logs\polymarket-imm\fair-test\` puts that back at the next pass, no restart. And the cap of every event.
  - *What to expect* (a replay of Polymarket's own trades over three weeks, 2026-12-11 to 12-31, with these rules and limits, without Solana's ranges): trading about even. At settlement it made $31 in all where any trade at our price fills us and lost $80 where only a trade past it does; 30 minutes after each fill, +$59 and +$17. The worst day was -$100 and -$151. The reward is the gain, and it is small: under $5 a day, modelled. The trades are public: https://www.polymarketexchange.com/time-and-sales.html, a file a day, without the side.
  - **To turn it off:** an empty file `crypto_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- **Treasury yields** (Jack 2027-01-01: "Do both Zillow and treasury"; `polymarket_yields.py`): does the 2-, 5-, 10- or 30-year yield reach a level in a month or a year (`tenyc-10yr-hi-mth-01-2027-gte5pt30`, `-lw-` for a low), and is it at or over one on a Friday (`-day-`). Settled on Treasury's own curve, read off the market at 3:30 PM ET every business day.
  - *The fair:* the chance that a random walk from the live yield gets there, with as many looks as there are 3:30s to come. The yield is the one the Kalshi bot reads and writes down once a minute (`treasury_yield_state.json`), and so is its size of a normal day, without that bot's widening. The Kalshi bot's own fair is a simulation in a library this bot does not load; the formula is within 3c of a simulated walk, and up to 5c low in a month's last three days near the strike.
  - *Kalshi's ladder:* it has the same monthly question at some of the strikes, in books too wide for a fair. A bid here never goes over what Kalshi sells the same or an easier strike for, nor an ask under what it buys the same or a harder one for (every 5 minutes, 10+ contracts there).
  - *No quote, as on Kalshi:* without a yield of the last 3 minutes; 8:25 to 8:45 and 9:55 to 10:10 ET, when data comes out; for 10 minutes after a fast move; within 2 hundredths of a percent of the strike (a Friday's only in its last week) or past it, also where the day's 3:30 reading was; under 3c or over 97c; and, while Treasuries are shut, when the S&P's all-night price moved or nobody watches it. Out for good from midnight ET of the last day. Kalshi's Thursday closure does not matter to them.
  - *Its limits:* 4c band, only the better side to 10c; 50 a side, no overnight size-up, 61 minutes out on the side of a fill, one dollar cap for all yields together (`release`), because they move together.
  - *Tested*, this code on Polymarket's own trades of 2026-12-17 to 12-31 in December's 5-, 10- and 30-year markets, 50 a trade, held to the end (after a day in brackets):

    | Rule | Result |
    |---|---|
    | every trade it has a fair for (464) | -$75 (+$34) |
    | both sides within 3c, the better one to 10c | +$301 (-$46) |
    | **4c, as built (251 trades)** | **+$452 (+$101)** |
    | 5c | +$376 (+$103) |
    | 7c | +$79 (+$102) |

    Three days made all of it, and within an hour or six of the trade it was $7 to $20 down, so it is a look and no proof. The risk is a jump late in a month: on 12/31 yields rose 12 to 17 hundredths and strikes went from a few cents to 97. Nothing is quoted that day, but what was bought before rides it.
  - **To turn it off:** an empty file `treasury_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- Data releases stand aside from midnight ET of their day, and Kalshi's Thursday closure drops the twins.
- A ranking picks for half an hour, so a fair that is missing for a moment does not cost a market its place: where Kalshi's book is too wide or thin, its price just jumped, or it is closed for the week, the ranking goes by the last fair, up to 30 minutes old (`FairBook.lately`; the two hours of the closure not counted). Nothing is quoted until the fair is back.

**Markets on Polymarket's own price** (Jack 2026-12-31: "Why aren't these quoting? Quote based on same philosophy that kalshi would quote something"; `polymarket_own.py`). Kalshi's bot does not quote whatever pays. Without a fair, a kind has to pass two tests there: nobody decides the answer alone, and takers cannot see it coming (no live feed prices it, and the bot is out before it is published). The same tests here:

| Quoted | Out |
|---|---|
| Ship traffic (`stsc-`) | the last two days of its period (UTC), as Jack ruled for Kalshi's strait markets on 2026-11-08; the markets without a week keep a date of their own on Kalshi and get the same two days here |
| Central banks and the Fed's rate without a match on Kalshi (`rdc-`, `cbpac-`, `rvcus-`, `rvcusd-`) | from the day before a decision; the days come from the reward list's own names, and a bank without a known day is not quoted |
| Elections without a match on Kalshi | from 6 days before the vote; running mates always |
| The DSA's candidate as the 2028 Democratic nominee (`enwc-uspres-nom-dem-2028-dsa-dsaend`; Jack 2027-01-01: "Add DSA endorsed candidate") | from 6 days before 1 August 2027, the month of DSA's convention (`BY_WORD` in `polymarket_own.py`; the day was not set on 1/01) |
| Whether the federal government shuts down by 20 March 2027 (`gsc-usfedgvmt-by-2026-12-31-2027-03-20`; Jack 2027-01-01: "Quote government shutdown at 50") | from 6 days before 19 March 2027, the last day the stopgap of 2026-12-12 funds (`NAMED` in `polymarket_own.py`) |
| Figures a government agency publishes, and bird flu in an Iowa commercial flock (`_FIGURES` in `polymarket_own.py`; Jack 2027-01-01, of "the two bird-flu markets and the government-statistics markets at 50 a side": "Yes") | one number with its day in the name: from the day before; a count over a period: from the period's last day, and on the day of a U.S. release that moves it (below) |
| Home values by city (`hpizlw-`), within 15c of a model | from the 5th of the month Zillow's file is due in (below) |
| U.S. births (`gfrc-`), hottest years (`trc-`), union members (`unmbc-`), a state ban on vaccine mandates (`lawec-anyst-vaxmandban-`) | from 1 April after its year; from 1 December of its year; 15 January to 1 March; on its date |

**The DSA market** is an event of one market with a pool of its own ($1,000 a day listed on 1/01, target 15,000 a side). Kalshi's nominee event has no such market, and matching it there by name had left it without a price; it now goes by its own price like the kinds above, at the plain 50 a side (half on the long-shot side), day and night, with the limit per person of its own. It fails the first test: an organisation decides whom it endorses. The press (September 2026) has DSA's committee free to endorse early in 2027, before the convention, and that day is on no calendar: the slow middle and the 3c band are all that stand between such news and our quote. Polymarket's rules count any endorsement the national DSA announces by 31 May 2028, whether or not it is the first, so the market lives on after the convention; the bot stays out of it from 26 July 2027 until a new day is written in `BY_WORD`. Its price is not tied to one name: on 1/01 it stood at 9c to 10c while the likeliest pick's own nominee market stood near 1c on both exchanges. **To stop it:** its slug in `run-logs\polymarket-imm\fair-test\market_stop.json`, as for any market.

**The shutdown market** is one market with a pool of its own ($1,000 a day listed on 1/01; its book stood at 47c and 48c). Kalshi has no market that is the same, so it goes by Polymarket's own price like the kinds above: followed 25 minutes first, 3c band, the plain 50 a side, at most 100 contracts held, 61 minutes out on the side of a fill. Congress and the President decide it, by votes, against a deadline. The stopgap signed on 2026-12-12 (H.R. 1520) funds the government through Friday 19 March 2027, so it leaves 6 days before that, as a vote does. Neither date in its name is that day, and the end the exchange gives it (15 January) is left from when the market asked about 31 December. News of a deal or of talks failing can land on any day before the last week, on no calendar: the slow middle and the band are all that stand between it and our quote. A new stopgap moves the day: write it in `NAMED`. **To take it out:** a row for it in `market_stop.json`, as for any market.

**Published figures** (Jack 2027-01-01, of "the two bird-flu markets and the government-statistics markets at 50 a side": "Yes"). Kalshi lists none of these, so they go by Polymarket's own price like the kinds above: followed 25 minutes first, 3c band, the plain 50 a side (half on the long-shot side), at most 100 contracts held, 61 minutes out on the side of a fill. An agency's count settles each one; nobody decides it. All the strikes of one figure, and both deadlines of the bird-flu market, are one shared bet (`release:`), under the $ limit every release has. They are a family of their own on the page, "Published figures", and rest no wall. Two clocks:

- **One number, its day in the name** (`release`): the price of a dozen eggs in the month (BLS, out with the CPI), Canada's monthly GDP (Statistics Canada), Japan's unemployment rate (out at 08:30 in Tokyo, the evening before in New York). Out from 00:00 ET the day before.
- **A count over a period** (`period`): bird flu confirmed in an Iowa commercial flock by a date (USDA APHIS), the U.S. debt's high before 2028 (Treasury, daily), customs receipts in fiscal 2027 (the Monthly Treasury Statement; the period ends 30 September), SNAP participation reaching 40 million, measles cases in 2027 (CDC), whether rents or drug prices fall in 2027 (BLS), beef's high and low, unemployment's high and low, homes completed and GDP growth in a year. Out from the period's last day: one report is left, and it settles the market. So every market about 2026 was already out on the day this was built.
- **The reports in between land on no clock the bot keeps**, with one exception. A flock confirmed, a week's measles count, a month of customs receipts or of SNAP can move a price at once: the slow middle, the jump rule and the sweep holds are all that stand between such a number and our quote, at 50 contracts a side. The exception is a figure a U.S. release moves (`_MOVED_BY`: rents, drug prices and beef by the CPI, unemployment's high and low by the jobs report, a year's GDP by the quarterly GDP): the reward list carries that release's own markets with the day in their names (`_PRINTS`), the bot learns the day from there, and the figure is out on that day from 00:00 ET. With no coming day known it stays out until the next one is listed (`OwnBook.prints`, kept across a restart).
- **Not in:** Mexico's unemployment (some of its strikes are matched on Kalshi), and the U.S. releases Kalshi lists (`gdpc-us-saa-`, `urc-usunemp-sa-<month>-`, `cpic-`, `nfpc-`), which stay priced there. A figure Kalshi lists one day is priced there from then on.
- **To turn it off:** an empty file `figures_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart. One market alone: `market_stop.json`.

**Home values** (Jack 2027-01-01: "Do both Zillow and treasury"; `polymarket_homes.py`): whether Zillow's index for a city and month is over a price, in eight places.
- *The price* is Polymarket's own, as for the rest of this part. The Kalshi bot's model only holds it back: no bid more than 15c over the model and no ask more than 15c under it, the distance that bot allows on its own books. It is no fair: over 167 settled Kalshi markets the book knew more than the model.
- *The model* needs Zillow's last file. The Kalshi bot looks for a new one every minute (`home_value_fair.json`); once there is one, a child process (`polymarket_fair.py homes`) reads the eight rows, in a minute or two, into `homes.json` in the run's `fair\` folder. No quote for an hour after a new file, before it is read, for another month than it is about, or when that bot has not looked for 30 minutes.
- *Out from the 5th* of the month the file is due in, until the next month is listed. The file comes around the 16th, but Zillow's market report prints nearly the same numbers about ten days earlier: on the 5th to the 8th in the last six months of 2026, within 0.6% of the file. Whoever reads it trades against a resting quote.
- No release of Zillow's has been seen on Polymarket yet, so how its books behave around one is not measured.
- **To turn it off:** an empty file `zillow_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.

**A kind that fails a test is quoted all the same where Kalshi's bot quotes it** (Jack 2026-12-31: "Quote families if it's quoted on kalshi eg rotten tomatoes"; `_KALSHI` in `polymarket_own.py` names Kalshi's series for each), in that bot's hours and with its holds:

| Quoted | When |
|---|---|
| Rotten Tomatoes scores (`rotc-`) | until 7 days before the score is read; out for half an hour after new reviews and while a film has 1 to 9 of them, by the Kalshi bot's own file (`rt_fair.json`). A film nobody has counted in 30 minutes is quoted, there and here |
| Presidential runs (`cranc-`), Trump's cabinet and staff out (`apdc-`), the Super Bowl's first song and set list (`sbhscd-biggame-`) | **never, since 2027-01-01**: one person settles each when they choose (Jack: "Don't quote single person markets eg "newsom will announce a presidential run""; `ONE_PERSON` in `polymarket_own.py`). What was held then rides to its date; nothing is added or closed by the bot |
| OpenAI's next GPT (`aimc-openai-gpt-`), the next Bond woman (`fcrcjb-nextbondgirl-`), a company's earnings, revenue and data center revenue, GTA VI units (`kpic-`) | midnight to 7am ET, the hours of Kalshi's nights pilot, and only as long as that runs: `NIGHTS_UNTIL` is 2027-02-01, as `IMM_ASTEST_MLB_UNTIL` in the Kalshi launcher. Move both |

- Kalshi's price is not the fair for them: its film strikes sit a point away ("above 75", here "75 or more") and its run list has another end date (7 November 2028). They go by Polymarket's own price, below.
- Person caps count a politician across events, release caps a company's report (`polymarket_fair.groups`).
- *Tested*, this code on 17 hours of saved books (12/30 to 12/31, one night), 50 a side: $3.50 of modelled pay, 15 fills, up $1.60 on them at the last price. Too little to judge the kinds by.
- **Season-long sport** (`polymarket_sports.py`), all other sport stays out:

  | Quoted | Kalshi's series | The fair | When |
  |---|---|---|---|
  | An NHL player's goals and points (`aachc-nhl-plrgoals`, `-plrpts`) | KXNHLSEASONGOALS, KXNHLSEASONPPTS | Kalshi's middle, matched by name | not while an NHL game is on, nor for 15 minutes after one ends |
  | The day the 2027 baseball season opens (`asscmlb-mlb-openingday-`) | KXMLBOPENINGDAY ("before" the day after) | Kalshi's middle, matched by date | the same, by MLB games |
  | Its number of games (`agpcmlb-mlb-seasongames-`) | KXMLBSEASONGAMES | Kalshi's middle, matched by number | any hour: Kalshi's bot has no game rule for it either |

  - A bet Kalshi's event lacks (120 points, some players, the ends of months) goes by Polymarket's own price, below. So does one whose Kalshi book is wide or thin, inside that book.
  - Whether a game is on comes from ESPN's scoreboard, the Kalshi bot's rule (`espn_live_verdict`): from its listed start until 15 minutes after it is first seen over. Without a scoreboard read in the last 50 minutes nothing of that league is quoted.
  - Pools are split over all strikes and players of an event, not over those with one question: in sport the question is the player's name.
- **To turn these kinds off**, sport too, and keep the rest: an empty file `kalshi_kinds_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.

What stays out has its rule in `polymarket_board.OUT`, and the page shows it: one person, company or office decides and Kalshi's bot leaves it alone too (a CEO out, other AI releases, guidance, spending and launches, a private company's books, pandemic), a price that moves by the second (metals, oil and gas, and the coin markets without a twin), or a kind that is off on Kalshi (gas and diesel, AI rankings, impeachment). A new kind of market is never taken by itself: it needs a line in `polymarket_own.py`.

- **The price** is Polymarket's own middle, followed over a day (`OwnBook`; 3c band). A book that jumps leaves it behind and the market is not quoted until the two meet, or until the book has stood still at its new price for two hours. It catches a jump, not a book that is wrong. A market is followed for 25 minutes before its first quote, over a book 10c wide or less.
- **Standing still** (Jack 2026-12-31: "I Want to more fully quote State winners, central banks, awards, ship traffic, crypto"): ships move 10 to 20 cents in a burst when a count comes in and then hold for hours, and the slow middle kept us out for a day after each. A middle that has stayed within 1c for two hours is now the price, on every kind but ski. A ranking goes on reading a market that would pay if its price had settled. On 26 hours of saved books, 50 a side, this adds (modelled pay less the loss on fills) $2.4 on ships and $3.0 on the rest, and would lose $2.1 on ski; one hour instead of two is the same on ships and loses $4.6 on ski, three to six hours leave ships $0.8 to $1.0; always quoting at the book makes ships $4.6 and loses $32 on ski. Three or four fills a kind: thin. **To turn it off:** an empty file `calm_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- **It also stands in** for a ski market whose model has no number (no gauge report yet, no first anchor), but never while it snows or rains there, for an hour after, or without a weather report; and for a vote, a central bank or an award whose Kalshi book is one-sided, over 3c wide or thin, inside what Kalshi's book still says. Not within 30 minutes of a fair from Kalshi: a book that just went wide may be news.
- **Awards** joined on 2026-12-31 (same words of Jack's). On 26 hours of saved books, 50 a side, those with a wide Kalshi book came out $2.2 ahead on 9 fills and those with a thin one $4.6 on 20, their pay (modelled) included; no award market moved 10c in one step. Their dark days before a show hold here too. **To turn them off:** an empty file `awards_own_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- **Tested**, this code on 15.4 hours of saved books (12/29 to 12/31), 50 a side, half an hour or more between two reads, a fill counted when the market traded at or through our price: ski $108 of modelled pay and $21 lost on 53 fills, ships $13 and $4 on 10, the rest $6 and $5 on 10. The replay did not know the weather, so it quoted ski in the snow too. Of 30 pairs of speed and band, a middle followed over 2 hours lost twice as much on ski ($39), 6 to 24 hours came out alike ($96 to $101 after losses), and the band made no difference that can be told from chance: nothing jumped far. One short stretch: a first look, not a proof.
- **Its limits:** 50 a side for every kind, no overnight size-up, 61 minutes out on the side of a fill, one dollar cap for everything on one strait (`region`), one person or one company's report, and all limits of the rest.
- **Reading them:** a ranking reads the book of every one of them, every time, since 2027-01-01 (Jack, of what a ranking left unread: "fix"; `follow_books`, `dull_s` in `Config.fair_test()`). Before, it read those that paid at their last look and up to 200 others, and one with nothing to rest only again after two hours.
- `source` is `book` in `status.json`, "own" on the page, `fair_from` in the fills.
- **To turn it off:** an empty file `book_fairs_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.

**New events, by themselves** (Jack 2026-12-30: "Add new events automatically that fit our quoting"; `polymarket_match.py`). The twins above are rules written by hand for one kind of event each. For every other reward market a child process (`polymarket_fair.py match`) looks every 2 hours, or 30 minutes after a new market shows up, whether Kalshi lists the same question. What fits is quoted at the next ranking, with the same sizes, 3c band, dollar caps and stops as the rest. All of this has to hold:
- **The same question:** the two titles say the same words once spelling and filler are out ("Oscar Winner: Best Actor" and "Oscar for Best Actor?"). One telling word over (nominee, first round, average, global, exact) and it is another question. Exactly one event on each side fits.
- **The same date:** a year and month both name agree, and at least one is named by both. A data release may come up to 62 days after the month it is about.
- **The same outcome:** by name, by rate move, or by strike with the same sign ("above" is not "at least"). A name that fits two is left out.
- **The same price:** at least two markets of the event with tight books on both sites, 2c or less between the middles (median), and 90% of them inside Kalshi's quotes give or take 3c. An event that is in goes out past 4c or under 75%.
- **Our rules:** the category is one we quote (elections, politics, entertainment, economics, world, health, science, AI, social, transport); the series is not one the Kalshi bot stopped or never quotes (`OUT`: gas, Netflix charts, earnings dates, single stocks and the like; `kpic-` and `apdc-` are not looked for on Kalshi at all, see "Markets on Polymarket's own price"); and its information-risk verdict is "open", from Jack's keeps, then the Kalshi bot's file, then a reading of our own.
- **Dark days:** an award is out from 2 days before its show and from 2 days before to the end of its nominations day (no known nominations day, no quote); an election from 6 days before the vote; anything else from the day before. Then it stays out.

A market never moves to another Kalshi market once taken. One that stops fitting loses its fair, and so its quotes; what it holds stays, as everywhere else. A read that fails changes nothing. Markets of a matched event without a match of their own are counted when its pool is split, never quoted.
- Files in the run's `fair\` folder: `match_in.json` (what to look at), `pairs.json` (the answer, with the reason for each event left out under `rows`), `match_verdicts.json`, `match.log`. The bot's log says `NEW EVENT` and `EVENT OUT`; the page and the daily email have them as "New events".
- **To turn it off:** an empty file `new_events_off.txt` in `run-logs\polymarket-imm\fair-test\`. Their quotes go at the next pass and no new ones are looked for; the hand-written twins and the ski markets go on. Delete it to turn it back on.
- To keep one event out: the start its slugs share, in `market_stop.json` in the same folder (`{"tickers": {"oscw-2027-03-14-actor": {"until": "2027-03-15T00:00:00Z", "why": "..."}}}`; without an `until` it does nothing).

**What the fair does:**
- While the book's middle sits within 4c (ski, NOAA, yields) or 3c (twin, Polymarket's own) of the fair, both sides are quoted.
- *Where the two disagree by more* (Jack 2026-12-31: "when price disagrees in general, still quote the more advantageous side on Polymarket"), only the side that trades at the better price rests: an ask where Polymarket is above the fair, a bid where it is below (`edge_max` in `Config.fair_test()`). It joins the best price like any other quote and has every limit, stop and hold the others have; overnight it keeps the day's size, for it is a bet one way. What fills is held until the two prices meet or the market settles. Two cases stay out: a gap over 10c, where one of the two is likelier wrong than cheap (Kalshi's bot leaves monthly rain out at the same gap), and a fair that is Polymarket's own slow price, which is no second opinion. **To turn it off:** an empty file `better_side_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- A bid never sits above the fair and an ask never below it, state winners excepted (1c past it, above), and a coin's stays 1c away. A side may step one tick back to respect that; further back, it is left out.
- October's last-trade anchor is off: the fair is the better outside opinion.

**What limits it:** 50 contracts a side; 100 on elections (Jack 2026-12-30: "Raise size from 50=>100 on elections": the 2028 races, primaries and states, and new events Kalshi files under Elections), on ski and on U.S. data (Jack 2026-12-30: "Yes": jobs, unemployment, CPI, GDP and the Fed; the other central banks stay at 50), on awards (Jack 2026-12-30: "Raise awards to 100 too": every `tac-` market, winners and nominees), and on coins. The sizes are `sizes` in `Config.fair_test()`, the kinds `polymarket_fair.size_kind`. Half of that on the long-shot side (selling at 20¢ or less, buying at 80¢ or more); 100 net per market everywhere, so one full fill at 100 ends that side until it is worked off; no limit on the number of markets since 2027-01-01 (Jack: "Remove market limit"; it was 900, and 300 and 600 before, see Live), a dollar cap on what is held and resting, a daily loss stop and a loss stop per family (neither since 2027-01-01, see Live), and dollar caps per shared bet (a resort; a mountain region: Colorado, Utah, Tahoe, the East; a person across markets; a release; an evening's weather; a week's coins). An event and the parties' national race (every state winner plus the party market) were shared bets with caps too until 2027-01-01 (Jack: "Remove party limit. Remove $150 event limit."): a kind without a number in `test.json` has no cap, and the rest of this paragraph about the parties says how that cap counted when it has one. A cap goes by kind (`region`); one bet can have its own (`region:colorado`), which then replaces it. A market's dollars are the worst case of what it holds plus the riskier side of what it rests; against a shared bet the held part counts in full and the resting part at `rest_share`. The parties are two shared bets, each up to the whole limit (Jack 2026-12-31: "I Want to more fully quote State winners ..."), as Kalshi's bot counts them by direction: what loses when Republicans gain (`party:2028:dem`: bids on Democrats, asks on Republicans) and what loses when Democrats do (`party:2028:rep`). What one would win is not set against what the other would lose, as Kalshi's bot does. An empty file `party_lean_off.txt` in `run-logs\polymarket-imm\fair-test\` counts both together again, at the next pass. The dollars are in `run-logs\polymarket-imm\fair-test\test.json`, not here: this repo is public.

**Buffers** (Jack 2027-01-01: "Yes add buffer only when necessary and when payoff justifies it and when the top of the book is 9c or more from 1/99"): a side that holds fewer contracts than the program's target size pays nobody. Every contract on the side counts toward that size, however far from the best price. So where a side is short even with our order, the bot may rest the missing contracts at 1c (bids) or 99c (asks), and then quotes as usual. All of this has to hold:
- *Necessary:* our normal order does not complete the side by itself. The buffer is what is missing and a tenth more, 500 contracts at least. Programs with a maximum spread get none: nothing that far out counts there.
- *It pays:* what the side adds to our modeled pay is at least 3 times (`BUFFER_EDGE`) the chance of losing the buffer's whole cost. The chance is from Polymarket's own trades of 2026-12-12 to 12-31: how often a market between 10c and 90c traded at 1c or 99c a quarter of an hour later (`BUFFER_CHANCE`, a day and side: ski 1.2%, state winners 0.5%, politicians 0.6%, elections and companies 1.3%, U.S. data 1.4%, ships 1.8%, Rotten Tomatoes 1.9%). Daily weather did so on 15% of its days and gets none, nor do coins or kinds with too few days to tell.
- *Room:* our order at the best price is 9c or more from the buffer.
- *Money:* `buffer` in `test.json` is what all of them together may cost, the best pay per dollar first. Without it there are none. What rests counts until it is gone, on both sides of a market. A market that has one keeps its place at the next ranking unless another pays 1.5 times as much for the money (`BUFFER_STAYS`).
- *While it rests, we quote beside it.* Its money is at stake until it runs out, so the room and the pay are only asked again when it is renewed.
- **It is an order like any other, there to be traded with.** The exchange forbids orders meant to be cancelled before they fill (rulebook, rule 7.2(e)). So the price coming near a buffer does not pull it, and neither does a hold: it is then no longer renewed and runs out within its 15 minutes. On the same trades that costs next to nothing: on ski 23.8 hits per 1,000 market-days where the order stays for an hour, 21.6 where it is gone after 30 seconds. What does cancel it is what cancels everything (a halt, the off switch, a market that leaves the ranking), and a replacement when it got too small or is about to run out.
- The status, the daily email and the `pnl` rows say what they cost and what part of the modeled rewards is theirs.
- **To turn it off:** an empty file `buffer_off.txt` in `run-logs\polymarket-imm\fair-test\`; at the next pass they are cancelled, no restart.

**Overnight** (Jack 2026-12-30: "Apply the kalshi overnight size up too"): from 0:00 to 9:00 ET a market may rest and hold up to three times its size, four times on a Saturday, as on Kalshi (`night_hours` and `night_times` in `Config.fair_test()`). The dollar limits do not grow with it:
- The ranking first gives every market its day's size, as by day. What room the limits have left goes to a second, third and fourth size, the best next dollar first (`_size_up`). A bigger order also has to fit the limits of its shared bets once it has filled whole. So with the whole cap in use by day there is next to nothing to add; `night_budget` in `test.json` is a cap of its own for these hours.
- A ranking runs when the hours start and end. A bigger size replaces the order when it is next renewed, within 15 minutes; at 9:00 every bigger order goes back at the next pass. What is held above the day's 100 stays and is worked off, with nothing added on its side.
- A limit that fills up between rankings takes the market back to its day's size, not out.
- **To turn it off:** an empty file `night_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.

**Kalshi's risk controls** (Jack 2026-12-29: "It should have same risk controls as kalshi"; `polymarket_risk.py`, its docstring has the times):

| Kalshi | Here |
|---|---|
| Order groups, event sweep breaker | 20 contracts or a whole order taken on one side of an event in a pass: that side of the event is out 10, then 30, then 60 minutes |
| Correlated-group breaker | two events of one region, release or party swept the same way |
| Candidate breaker, name unwind | a full lot on a person; net short past half the person cap = no more asks until flat |
| Skew, pause after a fill, drift halving | half size after one lot, none after two; 61 minutes in weather, politics, new events, yields and on Polymarket's own price; half size against a move |
| Tape burst, toxic fills, bait stop | 100+ contracts traded in an event in a pass; two markets picked off in an hour; an order bought out alone at a price only we held. At 5:30 PM ET Polymarket raises every market's traded count without a trade (149 false bursts on 12/31): a higher count with the same `lastTradeSetTime` is no trade |
| Loss halts | the day's, and one per family |
| Hand stops, news pauses, election week | Kalshi's own files are read, so a stop there stops the same market here; `market_stop.json` in the run folder adds to them |
| Limits audit | `polymarket_watch.py`, from Polymarket's own order list |

Not carried over: exchange-side order groups (Polymarket has none), so a sweep is seen at the next pass, which a fill brings forward (see "Live"); the national flow stand-down (its tape has no side); mention live events (no such markets quoted); low-risk mode.

**Kept across restarts:** positions, accruals, the day's totals (`state.json`) and market names (`markets.json`); live, also the orders and the quotes themselves (see "Live"). One process at a time.

**The pass bar**, fixed before the run in the same `test.json` (`pass`), read by `polymarket_imm_eval.py --fair-test --live`:
- 7 full ET days (up and allowed to quote 85% of the day), at least 50 fills, and 7 days Polymarket has paid;
- rewards a full day at or above the dollar bar: what was paid once it is listed, the model until then;
- at least half of the model paid, over the days that are paid;
- trading loss, marked to market, at most half of those rewards, every day counted;
- the daily loss stop never hit (there was none on 2027-01-01 from 09:00 to 17:41 ET).
- If a rule changes mid-run, set `scored_from` to the first ET day under the new rule.

A pass opens the question of more money; it does not add any. `--fair-test --live` refuses without `"live": true` in `test.json`.

## Live

- **Our fills are the trades that carry our order ids.** The account also holds October's leftovers and Jack trades it by hand, so its cash and net positions are not the bot's to score: P&L starts at 0 and counts only the bot's own fills. A position that moved without a trade row stops new orders on that side at once; a gap still open after 10 minutes halts the market 4 hours and emails.
- **More rests than the cash** (Jack 2026-12-29: "Like kalshi, can't I rest more size than the money i have"). Polymarket checks an order against the buying power market by market, so each market's quotes have to fit it on their own and all of them together need not. After a fill it cancels what the cash no longer covers; the bot reads the balance again right then, and a market that no longer fits it rests only what closes a position. What can be held is bounded by the cash in the account, all of it, October's part included.
- **At most 60 orders go out in a pass** (`PLACES`), the best-ranked markets first; a full book takes several passes. Each order gets its own share of its 15 minutes, 60% to all of it (`RENEW_FROM`), so they are not renewed all at once.
- **A pass renews only the old orders it can place again** (Jack 2027-01-01: "9,10,12,13"; 10 on that morning's list was the orders that ran out unrenewed). An order due for renewal used to be cancelled in the pass that found it, whether or not that pass still had room to place its successor. After one slow pass hundreds were due together: all were cancelled, 60 were placed, and the cancels made the next pass slow as well. On 1/01, 12:21-12:35Z, two thirds of the resting orders were gone; there were eight such stretches that morning and none on the two days before, when the book was half the size. Now a pass renews the 50 orders nearest their end (`PLACES` less one in `NEW_KEPT`, kept for a new price), and the others stay up at their price until a later pass. One that reaches its 15 minutes first runs out as before. An order at a price or a size that is no longer wanted is still cancelled at once. A log line says how many wait, once a minute at most. **To turn it off:** an empty file `renew_all_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- **Old orders come back 20 to a request, up to 334 a pass** (Jack 2027-01-01: "Renewal fix"; `cancel_many`, `PLACES_TOGETHER`). Placing had gone to 20 orders a request that morning, but each cancel was still a request of its own and a pass still renewed 50. With about 1,600 orders resting on a 15-minute life, 143 come due a minute, so 50 a pass keeps up only while a pass takes under 22 seconds. By the afternoon (no market limit, a ranking that reads every priced book) passes often took 45 to 100 seconds, and after each ranking a backlog of 250 to 420 due orders stood for 5 to 15 minutes (19:39Z, 20:04Z, 20:29Z). At 20:10-20:20Z, when the stream connected again twice, about 330 orders ran out unrenewed and the resting count fell from 1,599 to 1,209. Now the cancels of a pass wait with the orders that replace them and go first, 20 to a request (`POST /v1/orders/batched/cancel`), and a pass may place 400 orders, 334 of them renewals: 40 requests, under 3 seconds at the bot's pace. The exchange's answer does not say which orders it cancelled, so each one sent counts as gone, as a single cancel answered "not found" did; one that had just filled is booked from the trades as before. A cancel request refused whole for a wrong order goes again order by order, as a placing request does. One that fails for the exchange's own reasons (no answer, a 5xx, a 429) leaves its orders resting and nothing is placed beside them. Once the exchange answers 429 to either kind of request, the pass renews nothing more, so a cancel that got through is not followed by more of them. **To turn it off:** an empty file `cancel_batch_off.txt` in `run-logs\polymarket-imm\fair-test\`; at the next pass each cancel goes alone and a pass renews 50. (`batch_off.txt` turns this off too, with the batched placing.)
- **Votes are quoted from 1c to 99c** (Jack 2027-01-01: "bots price band should be extended for elections, just like kalshi", whose election waves quote from 1c to 99c). Every other kind keeps 5c to 95c (`mid_band`); the kinds with a band of their own are `bands` in `Config.fair_test()`, by `polymarket_fair.size_kind`. On 1/01, 50 of the 65 markets in the 2028 nominee and winner pools had a middle under 5c. What protects a quote down there is what protects any vote: no bid over Kalshi's middle and no ask under it, half size on the long-shot side, and the limit per person. Later that day the 1c and 99c ends went too (Jack, of nine running mates priced under 1c: "Ok to be under 1c"): both sites quote such a name in tenths of a cent, and a vote is quoted wherever its book has two sides. **To turn it off:** an empty file `election_band_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- **One daily loss halt over the whole bot** (Jack 2027-01-01, evening: "Set overall half at $2k vs 8k on kalshi", read as halt; Kalshi's bot halts its day at a loss of 8,000). `daily_loss` in `test.json` is the dollars: when the ET day's profit and loss, marked to market with deposits left out, is down that much, the bot cancels everything and stays out until midnight New York; a restart does not end it, the watch emails it, and it starts again by itself at midnight. There had been none since that morning (Jack: "Remove the $150 stop"); 0 still means none, and a bot started with 0 ends a halt the stop had set that day. The loss stop per family (`family_loss`) stays 0 (Jack: "Remove 75 loss"), and 0 means none. **To change it:** write the dollars in `test.json` and run `restart_polymarket.ps1`.
- **Nothing at the exchange pulls our orders for us** (read in Polymarket US's own API pages on 2027-01-01). Kalshi cancels an event's order group once 20 contracts fill in 15 seconds; the retail API here has no order groups, no cancel when the connection drops and no timer that cancels everything. Its mass-quote protection (cancel the rest once X contracts trade in Y seconds) is in the institutional FIX pages only, set per account by the exchange. What the retail API gives is an order's own expiry (good till a time, which the bot sets 15 minutes out) and a cancel of all orders by market. So a sweep is cut off by the bot's own pull after it sees the fills, not before.
- **The live bot raises itself to normal priority** when it starts (Jack 2027-01-01: "Yes raise priority"; `normal_priority`), as the Kalshi bot does: Task Scheduler starts a task below normal on CPU, memory and disk. On 1/01, with tests and restarts running on the box, a pass took 29 to 137 seconds against 12 to 16. It only ever raises, and its log says what it raised. **To turn it off:** an empty file `priority_off.txt` in `run-logs\polymarket-imm\fair-test\`, then `restart_polymarket.ps1`.
- **No 10c-a-day floor** (Jack 2027-01-01: "remove 10c a day min"). A market used to be picked only where its quotes would earn 10c a day or more (`min_period_income`). It is now picked wherever they would earn anything; one whose quotes would earn nothing is still left out. The setting is in `Config.fair_test()`.
- **A running mate without a usable Kalshi price** (Jack 2027-01-01: "Ok if no usable kalshi price, use polymarkets book, as long as there are the same risk controls that kalshi says"). Where Kalshi's book for the same name is one-sided, over 3c wide, or holds under 10 contracts at a best price, a running mate used to stay out. It now goes by Polymarket's own price like the other votes in that state: followed 25 minutes first, 3c band, the plain 50 a side, 61 minutes out on the side of a fill, and never a bid over Kalshi's ask or an ask under Kalshi's bid. A name Kalshi does not list stays out: there is nothing of Kalshi's to hold it. **To turn it off:** an empty file `vp_own_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass, no restart.
- **Orders go out up to 20 in a request** (Jack 2027-01-01, of "placing orders in batches of 20 (it places one at a time) and raising its pace from 15 to 20 requests a second": "do it"). A pass queues what it places and sends it when 20 are waiting and when it ends (`place_many`; `POST /v1/orders/batched`), so a full pass of 60 orders is 3 requests, not 60. The answer is one id an order; what the exchange makes of each comes later, as it does for an order sent alone, and one it then refuses is found the same way. A request refused whole goes again order by order, so the wrong one gets its own answer. One that may have arrived without an answer leaves all its orders to be looked for, as for one order. On a 429 nothing is counted as refused: the next pass places them. Cancels went one by one until that afternoon (above). **To turn the batches off:** an empty file `batch_off.txt` in `run-logs\polymarket-imm\fair-test\`; it works at the next pass.
- **No limit on the number of markets, and the books over several connections** (Jack 2027-01-01: "Remove market limit"). `max_markets` was 900 and 58 markets that passed every rule stayed out. The real ceiling was the exchange's stream: a connection takes 10 subscriptions of 100 markets and ends at the 11th ("max subscriptions per connection reached": six times that day, each at the 11th by the selection rows, and at the 11th again on a connection opened to count them). So 900 markets left one subscription, and the second ranking that added a market cost every book about a minute from REST. Now (`polymarket_feed.Lane`):
  - the markets go over as many connections as they need, 1,000 each, plus one more that takes what the rankings add, so the big one is left alone;
  - a connection that has used its 10 connects again and asks for its own markets in full requests; only its books come from REST meanwhile;
  - at most 3 connections (two ran beside the bot's own on 2027-01-01 and it lost nothing; more is untried). What they cannot carry is read from REST and the log says so;
  - `stream.markets.connections` in `status.json` is how many are open; a log line names the second as `/v1/ws/markets#2`.
  A ranking also reads every market that has a price of ours, with no count (Jack the same day: "fix"; `candidate_books` was 1,000, which the 887 with an outside price that day did not reach, and see "Reading them" for those on Polymarket's own price). What a ranking does not read has no price of ours, by a rule: the page's table of unquoted markets says which for each. To put a limit back: `--max-markets 900` on the bot's command line in its launcher, then `restart_polymarket.ps1`.
- **No cap per party direction and none per event** (Jack 2027-01-01: "Remove party limit. Remove $150 event limit."). `party` (200) and `event` (150) left `group_caps` in `test.json`; a kind with no number there has no cap. What still holds a state winner or a ladder: its own position limit, the cap per person, the cap on all resting dollars, and the breakers, which pull an event's side after a sweep as before. To put one back: its number in `group_caps`, then `restart_polymarket.ps1`.
- **The pace stays at 15 requests a second** (`FAIR_TEST_RPS`). 20 was live for three minutes on 2027-01-01: during the first ranking, which reads about 1,400 books as fast as the pace allows, the exchange answered 429 to the open-orders read on three passes in a row (18:08:09 to 18:08:49Z). A fourth failed pass in a row cancels every order (`max_errors`). At 15 the bot had drawn no 429 that day. The documented limit is 25 a second for the address, shared with the ski pass (4) and the page and matching passes (2 each); where the real line sits between 15 and 20 has not been measured.
- **500 a side where Kalshi's bot quotes the same vote and this pays more** (Jack 2027-01-01: "Raise to 500 a side only elections markets that I quote on kalshi but Polymarket has better ROI"; `_raise`, `Config.up` = 5 times the day's size). At every ranking, a vote priced off Kalshi's own book is tested twice:
  - *Kalshi's bot quotes it:* its ticker had orders resting over the newest whole day in the Kalshi dashboard's archive (`polymarket_risk.kalshi_pay`).
  - *This pays more:* the $ a day our quote would earn at 5 times its size, for every $1,000 it rests (both sides counted), is more than what Kalshi's bot earned per $1,000 resting in that vote's event over the newest 7 whole days. Both are estimates, ours uncalibrated until Polymarket's first credits; a vote already at 5 times stays while ours is within 15% of Kalshi's.
  - *What grows with it:* its position limit (500), and the shared bets (person, event, party) count its dollars at one part in five, so they fill at the same number of orders as before, each five times the money. The long-shot side is still half. The cap on all resting dollars counts it whole, the best paid first, and what that cap has no room for stays at 100.
  - *The 2028 nominee and winner count as quoted there* (Jack 2027-01-01, of those: "i quote these normally but there aren't any rewards right now. So that should still count"): the two nominee events, the winner by person and the winner by party (`polymarket_risk.KALSHI_NO_PROGRAM`). Kalshi's bot rests nothing on them while no program pays, so its pay for the dollar there is 0 and ours beats it wherever the bigger quote earns more. The archive has no day since 2026-07-12 on which Kalshi's bot rested on the nominee or the winner by person, so they count on his word, not on a record.
  - *What it leaves alone:* a vote on Polymarket's own price (50 a side), one Kalshi's bot does not rest on and he did not name (on 1/01: the running mates), and every other kind. With the archive missing or more than 2 days old nothing is raised.
  - *Every state winner, since 2027-01-01 15:00 ET* (Jack: "raise state winners to 500"; `Config.up_states`): each of the 2028 state-winner markets rests 500 a side at every hour, whether or not Kalshi's bot rests on it, whatever either venue pays, and on whichever price it is quoted. That includes the ones on Polymarket's own price, which rest 50 a side in every other kind: he was told that day that 34 of the 99 were. The long-shot side is still half (250), the position limit is 500, and nothing else about them changes: the same fair, the same bid and ask limits from Kalshi's book, the same holds. Measured before it, at 100 a side: $18.33 credited for 12/31 and about $1 of trading loss over two days; doubling was modelled at +$14 a day, five times was not modelled. **To put only these back:** an empty file `states_up_off.txt` in the same folder; at the next ranking a state winner is raised only by the rule above.
  - `up` in `status.json` and in the selection rows says which; the page tags them. **To turn it off:** an empty file `size_up_off.txt` in `run-logs\polymarket-imm\fair-test\`; at the next ranking they are back at 100. What they then hold over 100 is only worked off.
- **Three kinds sized by name** (Jack 2027-01-01: "Raise other elections to 150 a side. Central banks to 100, season long sports to 100."; `polymarket_fair.size_name`, `Config.sizes`):
  - *Other elections, 150 a side:* the votes the matching pass paired with Kalshi's by itself (governors, Senate, mayors, votes abroad; 88 quoted that day). Not the primaries, the nominee, the winner or the state winners, which have rules of their own above.
  - *Central banks other than the Fed, 100 a side* (`rdc-` without `rdc-usfed`; 46 quoted that day). The Fed was at 100 already, with U.S. data.
  - *Season-long sport, 100 a side* (`polymarket_sports.bet`; 13 quoted that day).
  - *These hold on Polymarket's own price too* (`levels_own`), where every other kind rests the plain 50: that day 41 of the 46 central banks, 36 of the 88 elections and 9 of the 13 sport markets went by it, so a size that skipped them would have changed little. He was told the split.
  - *What grows with it:* a market whose size is over 100 holds up to that size (150), not 100, so one full fill still ends that side. The long-shot side is still half, the night still multiplies a market on Kalshi's price and not one on Polymarket's own, and the caps on shared bets and on all resting dollars count them as before.
  - **To turn it off:** an empty file `named_sizes_off.txt` in `run-logs\polymarket-imm\fair-test\`; at the next pass each is back at its kind's size (100 for a vote on Kalshi's price, 50 for the rest).
- **Orders** are post-only with a 15-minute expiry, renewed before it. The fair test never falls back to orders without an expiry. Ten refusals in a row stop placing for 5 minutes.
- **A restart keeps the orders** (Jack 2026-12-30: "Restarts should leave orders up to maximize quote time, like on kalshi"). `restart_polymarket.ps1` puts an empty file `RESTART` in the run folder. The bot ends after its next pass and leaves its orders; the new one takes them over from the exchange's own list, and quotes the same markets at its first pass (`resume.json`), before it ranks. A bot that was killed leaves them too, for up to their 15 minutes. If `resume.json` is older than that, or another version wrote it, the bot ranks first (about 100 seconds) with the orders resting. They are cancelled instead after a `HALT` file or a loss stop, or while an empty file `cancel_on_restart.txt` lies in `run-logs\polymarket-imm\fair-test\` (**the way to turn this off**). Before this, a restart had no orders out for about 2.5 minutes.
- **Books come from Polymarket's stream.** The REST book is a public cache and can be 30 seconds old (`Cache-Control: max-age=30`, measured 2026-12-29); the stream is about 0.1 s behind. REST stands in when the stream is down or lacks a change we know of, and every re-rank checks one against the other. The stream is opened again only where REST shows a change it lacks, and never in a connection's first minute: a new one takes every book away for a while. A `NO_STREAM` file in the run folder, read at the start, goes back to REST alone.
- **Our own orders come out of a book as they stood when it was made** (its `transactTime`). Set against today's orders, an old book makes the others look too small after we place and too big after we cancel, and the bot cancels and places again for nothing.
- **A pass comes early**, at least 5 seconds after the last one began, when one of our orders fills, a middle moves 2c, 20 contracts trade in a market we quote, or Kalshi's middle leaves the price we used by 1c. `status.json` counts them (`early`).
- **An order whose answer was lost** is looked for in the exchange's list, and taken on or cancelled.
- **An order the list leaves out** still counts as resting until Polymarket says it is filled, cancelled, refused or expired, or its 15 minutes are over.
- **A mark needs real size on both sides, 10c or closer.** Otherwise the last mark stays, moved only as far as the side that is left says, so an emptied book cannot fake a loss.
- **The loss stop and our positions are on disk** before anything else happens; the bot does not start on a `state.json` it cannot read.
- **A pass that hangs 10 minutes** ends the process; the task starts it again.
- **Paper and live keep separate folders and share one task**, so they never run together.

**The page** (Jack 2026-12-29: "Build an IMM dashboard for Polymarket that's the same as the kalshi and have it on Tailscale too"): `pm_dashboard.py` writes it every 5 minutes (task "KL polymarket dashboard") from the bot's own files, with the Kalshi page's own styles, charts and tables. `imm_dashboard_serve.py` serves it to the tailnet at `/pm_dashboard.html`, beside the Kalshi one.

**Two P&L figures and the bridge** (Jack 2027-01-02: "Do the same for Polymarket dash. Also Polymarket dash doesn't have waterfall chart of performance eg rewards, new fills, carry"). The calculation is the Kalshi page's (Jack 2027-01-02: "Make the P&L calc consistent with kalshi"): every figure, the curve, History and the tables value positions at Polymarket's last trade, split into realized (against the average cost, rebates included) and marks, with the same P&L at the mid-price beside it. A market whose last trade is not known at one end of a window stays at the mid at both ends, and the page says how many do. The daily loss stop, the mark-outs, `polymarket_daily.py` and `polymarket_review.py` stay on the mid. The bot writes the last trade it reads with each book into the `pnl_*.jsonl` rows. For the closes before that, `python polymarket_last_trades.py` fills `last_trades.json` from Polymarket's public trade tape; before 2027-01-02 05:49 ET the curve is exact as each day closes and follows the mid in between. The bridge goes from the modelled rewards over new fills and carry (from a position's price as the window began to its price at the end, to the price it left at, or to what it settled at) to the net, with our positions rebuilt from the `fills` and `settled` rows.

**Its section "Unquoted, new and upcoming"** (Jack 2026-12-30: "Make sure Polymarket dashboard has a section that shows unquoted markets, new markets, upcoming markets"; `polymarket_board.py`). Each time the bot reads the reward list, every half hour, a child process (`polymarket_fair.py board`) looks at every paying market outside sport:
- **Unquoted**, by kind and by event, with the reason: the bot's own word where it has a rule for the market, else what the matcher made of it, or that the kind was decided against or never looked at. The dollars are what 50 a side at the best prices would be paid **by the model, before any loss on fills and with no outside price**: they say where to look, not what to quote. A kind that stays out shows the rule that keeps it out (`OUT`).
- **New**: rewards first seen in the last 7 days (before the first pass: listed by Polymarket). **Upcoming**: a reward period announced and not begun. **Ending**: rewards that stop within 3 days with none listed after them.
- A pass reads up to 500 books at 2 requests a second, never beside the ski or the matching pass; the rest keep their last answer until their turn. Files in the run's `fair\` folder: `board_in.json`, `board.json`, `board_seen.json` (since when), `board.log`.
- `board_<day>.jsonl` there keeps the books that would pay 10c a day or more, and all of the company numbers (`kpic-`). **Kept on purpose, nothing deletes them**: what quotes there would have lost can only be measured on them, and Jack asked about company numbers ("Any other markets worth quoting eg company KPIs?"). Since 2026-12-31 earnings and revenue are quoted at night; guidance and the rest are not.
- **To turn it off:** an empty file `board_off.txt` in the run's `fair\` folder; no restart needed. The page then shows the last list with its age.

**The alerts Kalshi had and Polymarket did not** (Jack 2027-01-01: "Make sure Polymarket has same emails alerts that kalshi does eg calls out new markets I'm not quoting and others"). Four in `polymarket_watch.py`, every 5 minutes, each one email:

- *Back.* After an email said the bot had stopped, one says it quotes again (Kalshi's health alert tells both ways). Not while Polymarket is shut or the bot is halted.
- *Up but not quoting.* Under half the orders it had, on two checks in a row (what Kalshi's code watch calls not quoting). The count it is held to falls 3% a check, so a book that shrinks over hours is no alarm. Not judged while stopped, halted, closed, in the 15 minutes after a start, or in Kalshi's Thursday 3-5am ET maintenance, when everything priced from Kalshi is out. Replayed on the bot's logs of 2026-12-29 to 2027-01-01: one alarm, in that maintenance window, before it was left out. Off: `watch_quiet_off.txt`.
- *Losing fills.* An event whose fills of the ET day are $25 or more down at the price now, once an event a day (the line of Kalshi's wave pick-off alert). It only tells: the bot's own pauses have run by then. A market the bot no longer follows has no price and is left out. Off: `watch_picked_off.txt`.
- *New paying markets not quoted.* Markets listed three hours or more (the bot follows a book for an hour before it quotes on it, and ranks after) that it does not quote for want of a price: no match on Kalshi, a strike or a date Kalshi lacks, too few tight books, no model for that city. A kind (the first word of the market's name, with its reason) is told when its new markets' pools come to $5 a day (Jack 2026-10-07, of Kalshi's: "$5/day is the right threshold"), once, and again after 30 days. Markets a rule keeps out (one person decides, company numbers, prices that move by the second) and kinds Jack has said no to (`RULED` in `polymarket_board.py`: charts) are not asked about, as in Kalshi's overrides email since 2026-12-30. Off: `watch_new_off.txt`.
- *Cash is low* (Jack 2027-01-02: "Polymarket needs a low Cash alert email too at $1k"). The cash free to trade, as the bot reads the account every 5 minutes (`buying_power` in its status: the balance less what is held against positions), is under $1,000 on two checks in a row. It is what the bot holds each market's orders to: a market whose orders need more than the free cash rests only what closes its position. Told once, and again only after the cash has been back over $1,100, so a balance at the line is one email. A reading over 30 minutes old says nothing (a stopped bot has its own email). Another line: `"cash_alert"` in `test.json`. Off: `watch_cash_off.txt`.

The off files are empty files in `run-logs\polymarket-imm\fair-test\`; the next check reads them. And one section in the daily email, every day: the paying markets not quoted by type with the main reason, the new ones of the day (those without a price listed, the rest counted by rule), and the programs that have not started (the Kalshi review's missed markets and the upcoming-wave notice). Off: `daily_unquoted_off.txt` there. Not copied, having nothing to watch here: the leads email (nothing leads on Polymarket), wave trims (no waves) and the payout floor watch. Shard cash is the low-cash email above, and the return to old code is the code watch below.

**The old code comes back when new code stops the quoting** (Jack 2027-01-02: "Yes", to "Want me to build that automatic return to the old code for the Polymarket bot?"): `polymarket_code_watch.py`, task "KL polymarket code-watch" every 2 minutes (`register_polymarket_code_watch.ps1`), what `imm_code_watch.py` is for the Kalshi bot.
- *What it keeps.* Once a run has quoted for 20 minutes, a copy of the code it runs (`last_good_code\` in the test's folder) and its order count. The code is `polymarket_imm.py` and every `polymarket_*.py` it imports, 13 files, each as it stood when the process started. 20 minutes because orders live 15: a run that takes the last run's orders over and cannot place its own never becomes the good code.
- *When it goes back.* A run that is not the good one does not quote (no pass finished in 5 minutes, or under half the orders the good run had, or no process at all), and one of those files on disk is not the good code, for 5 minutes, 8 while its order count still grows. Then the copies go back on disk, `restart_polymarket.ps1` restarts the bot (a bot that does not answer is stopped by its task and started again; its orders stay either way), the watch waits for half the orders, and one email says which it was: "new code did not quote, the old code is back" or "IS NOT QUOTING: new code failed and the old code did not help". While no bot process is up it starts the task at each check, so new code is tried before it is judged.
- *The limits are the bot's own record* (MEASURED on its logs): over its 45 live starts from 12/29 to 1/02 it had half its earlier orders back in 26 seconds at the median and 231 at the worst, 43 at the worst of the 38 since a restart leaves the orders up. Kalshi's watch waits 12 and 18 minutes; here that would outlast the orders.
- *It never goes back for a reason that is not the code:* the run that is the good code is still up, the files on disk are the good code, a HALT or UNWIND_ONLY file, a loss halt, Polymarket closed or unreadable, Kalshi's Thursday closure, a restart asked for in the last 10 minutes, the bot's task Disabled, a landing under way (waited 20 minutes), or the watch itself not running for 10 minutes (the PC asleep).
- *Not covered.* The files the Kalshi bot runs too (`kalshi_reads.py`, the `*_fair.py` the prices come from): putting one back would change the Kalshi bot's code under it, so a change there that stops this bot is only the watch's email above. Code that quotes for 20 minutes and fails later. `test.json` and data files. The watch's, the daily email's and the dashboard's own code.
- *After it went back* the files are uncommitted changes in the live folder: commit the revert or a fix before the next landing. `python polymarket_code_watch.py status` says what it holds; log `code-watch.log`, state `code_watch.json`. Off: an empty file `code_watch_off.txt` in `run-logs\polymarket-imm\fair-test\`.

**The daily email** (Jack 2026-12-29: "Build Daily email on Polymarket performance, similar to the kalshi daily review (but can be much more simple)"): `polymarket_daily.py`. Net of the day and since the start, what Polymarket has paid against the model, Polymarket's share of the gap to the 2x goal (from the Kalshi review's private file), P&L by type of market, the day's fills, what is quoted and held now, trouble only when there is some, the pass bar, 14 days by day. It lists by rule what would add dollars: limits that keep paying markets out, reward programs that are new or end within 3 days, and on Mondays the biggest daily pools the bot has no price for. `--day D --dry` writes the page under `email/` in the test's folder and sends nothing; `--test` sends it marked. `email/sent.json` holds the last day sent and the programs seen. An optional `page` in `test.json` is the link at the bottom.

**It investigates the day and makes suggestions** (Jack 2026-12-31: "Investigate today's Polymarket performance and make suggestions. Daily Polymarket review email should do the same"): `polymarket_review.py`.
- *By code, always:* the losing bets, the markets of one event taken together, each with its pay that day and when the loss came: within half an hour of a fill (someone knew better), on daily weather's own day (it pays nothing then), or drifting while held. Also the hours the rewards were slow, what each limit kept out on average over the day, and the totals by kind since the start.
- *By Claude:* one headless run a day (model `opus`, 8 minutes at most) reads those facts, what was shipped in the last days, this file, the day's fills, `rulings.txt` and what was suggested in the last 14 days. It writes what happened and at most four suggestions numbered `PM-MMDD-n`, each with its numbers, what it is worth and what to test first. Its tools only read, in a temporary folder of its own; it gets no key and no network, and nothing it writes changes the bot. A suggestion is an idea to be tested, never a result.
- *When that run fails* the email goes out with the suggestions by rule, and says so.
- *Files*, none in the repo: `email/review.jsonl` (each day's split) and `email/suggested.jsonl` (what was suggested) stay for as long as the test runs, a few KB a day; `email/unsent.json` holds what was written for an email that has not gone out yet; `rulings.txt` in the test's folder is Jack's decisions, so that they are not suggested again: add to it when he says no.
- *Off:* an empty `claude_off.txt` in `email/`, or `--no-claude` for one run.

**Left out on purpose:** the weather bot (`polymarket_wx.py`) stays untracked, because a key sits in its source.

## Go-live checklist (any other run)

1. **Deposit cash.** It shows as "available soon": tradable, not yet withdrawable.
2. **Read a paper run.** Check `status.json` and `fills_*`: est accrual against paper P&L.
3. **Preflight, then micro-probe.** `--preflight` must show 0 FAIL (10/4: 13/13 validated: bids BUY_LONG -> ORDER_SIDE_BUY, asks BUY_SHORT -> ORDER_SIDE_SELL at the YES price, GTD accepted). Then run `--live` with the defaults (~$200) through one *paid* period. Then compare `--earnings` against the bot's `est_rewards_*`. That ratio validates the pool-split assumption, so don't scale before you have it.
4. **First live minutes:**
   - Watch `orders_*` for rejects.
   - Confirm a resting order shows on the app.
5. **Thursdays 6–8am ET** is maintenance. The exchange cancels every order and returns 503. The bot clears its book, retries each minute and re-quotes when the exchange is back. It does not count as time up.

## Known gaps / unverified
- **Pool split** across an event's markets: even split assumed, by `question` in the fair test (see above).
- **Ask-side orders** use `BUY_SHORT` at the YES price (or `SELL_LONG` when long), and bid-side orders use `BUY_LONG` (or `SELL_SHORT`). Netting of YES vs NO inventory is assumed from the docs ("NO is synthetic").
- **Live fill detection outside the fair test** still uses net-position deltas at our resting price. The trade record does carry the side, order id and price, and the fair test reads them.
- **Order books outside the live fair test** are polled over REST, so they can be 30 seconds old. Paper runs too: a paper fill is judged on such a book.
- **Regulatory risk:** the CFTC 8/12 advisory and a reported probe of incentive programs (memory: polymarket-incentives-and-cftc-probe).
