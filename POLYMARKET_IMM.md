# Polymarket US incentive market maker (`polymarket_imm.py`)

The Kalshi IMM's strategy (INCENTIVE_MM_STRATEGY.md) pointed at Polymarket US's
Liquidity Incentive Program. Built 2026-10-04. **Paper by default; live is Jack's call.**

| File | What |
|---|---|
| `polymarket_us_client.py` | Signed REST client (Ed25519). Reads go to the signed host: the public gateway is Cloudflare-throttled (429 after ~5 requests). |
| `polymarket_imm.py` | The bot: universe, scoring, selection, quoting, paper fills, risk, logs. |
| `test_polymarket_imm.py` | `python -m unittest test_polymarket_imm`. Covers the docs' worked scoring examples, Max Spread, quoting, diffing, paper fills, P&L, signing. |
| `run_polymarket_imm.ps1` | Restart-forever launcher (`-Live` for real orders). Not registered as a task. |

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
```

Logs: `run-logs\polymarket-imm\{paper,live}\`. Files there:
- `status.json`: heartbeat, markets, orders, positions, estimated accrual.
- `cycle_*.jsonl`: per market per cycle: touch, depth, our share, est $/day.
- `selection_*`, `orders_*`, `fills_*`, `toxic_halts_*`, `daily_*`.
- `order_journal.jsonl`: live order ids, used for crash cleanup.

Drop a `HALT` file in `run-logs\polymarket-imm\` to cancel everything and idle.

## The program, as the bot models it

Source: docs.polymarket.us/incentives/liquidity.md and polymarket.us/rewards.

**Scoring.** Each second the exchange takes a random snapshot.
- Each order scores `discountFactor^(ticks from its side's best) × size`.
- The walk goes out from the best one whole level at a time until `targetSize`. The level that crosses the target scores in full; deeper levels score zero.
- A side that never reaches the target pays nobody.
- Each qualifying side normalizes to 1.0. One-sided quotes are allowed.
- This is Kalshi's **pre-2026-07-30** rule: there's no target/5 reference price and no both-sides requirement.

**Max Spread** (optional; no live program used it as of 9/15).
- Both sides must reach the target, and each side's size-adjusted price (where its walk lands) must be within maxSpread of the two prices' midpoint.
- Otherwise nobody is paid for that second.

**Pools.** `rewardPool` is per time period and **shared across the program's markets for an event**.
- The bot splits it evenly over the event's markets in the program. It groups an event by the slug through its date (`event_key`).
- That's conservative if non-qualifying markets don't dilute the pool. **Not verified until a real payout.**

**Periods.**

| Period | Window |
|---|---|
| `early` | listing → 6h before the event |
| `day_of` | 6h before → start |
| `live` | start → settlement (**off by default**) |
| `daily_event` | midnight–midnight ET |

**Payout.** Calculated within 5 business days after the period ends, then credited within 2 business days. Amounts under $1 are forfeited. `--earnings` reads the ledger.

**Fees.** Takers pay 0.0695·C·p(1−p). Makers get a 0.0125·C·p(1−p) rebate on each fill.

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
| `PMIMM_PERIODS` | `daily_event,daily` | game-day `early,day_of` opt-in (paper 10/4: an ITF match's bid swept 3x in 35 min); `live` at your peril |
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
- Halve the long-shot side when mid ≤ 20¢ or ≥ 80¢.
- Orders are GTD with a 15-minute expiry, so a dead bot's quotes die. If the exchange refuses the GTD format, the bot falls back to GTC on its own.

**Selection.** Rank by estimated $/day ÷ reserved $, then fill the budget.

**The reward estimate.** Our share is computed from the live book with our quotes overlaid:
`(bid share + ask share) / 2 × the market's pool slice`.

**Paper fills.** These are pessimistic: an order counts as filled when the other side reaches its price, or when trades print through it and its level vanishes. Fills are a pure cost in this strategy, so it's better to overcount them.

## Go-live checklist

1. **Deposit cash.** It shows as "available soon": tradable, not yet withdrawable.
2. **Read a paper run.** Check `status.json` and `fills_*`: est accrual against paper P&L.
3. **Preflight, then micro-probe.** `--preflight` must show 0 FAIL (10/4: 13/13 validated: bids BUY_LONG -> ORDER_SIDE_BUY, asks BUY_SHORT -> ORDER_SIDE_SELL at the YES price, GTD accepted). Then run `--live` with the defaults (~$200) through one *paid* period. Then compare `--earnings` against the bot's `est_rewards_*`. That ratio validates the pool-split assumption, so don't scale before you have it.
4. **First live minutes:**
   - Watch `orders_*` for rejects. The GTD format, intents and post-only crosses are unverified, because Retail has no sandbox.
   - Confirm a resting order shows on the app.
5. **Thursdays 6–8am ET** is maintenance. The exchange cancels every order and returns 503. The bot clears its book, retries each minute and re-quotes when the exchange is back.

## Known gaps / unverified
- **Pool split** across an event's markets: even split assumed (see above).
- **Ask-side orders** use `BUY_SHORT` at the YES price (or `SELL_LONG` when long), and bid-side orders use `BUY_LONG` (or `SELL_SHORT`). Netting of YES vs NO inventory is assumed from the docs ("NO is synthetic").
- **Live fill detection** uses net-position deltas (the trade activity record has no side field), and the fill price is assumed to be our resting price.
- **Order books are polled over REST**, not streamed. The WebSocket market channel (100 markets/subscription) would cut latency.
- **Regulatory risk:** the CFTC 8/12 advisory and a reported probe of incentive programs (memory: polymarket-incentives-and-cftc-probe).
