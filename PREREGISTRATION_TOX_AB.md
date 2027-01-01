# Preregistration: the toxic-fill live A/Bs (pause and halving)

Written 2026-12-15, before switch-on, and committed with the code that switches
them on. Jack 2026-12-15, on the test plan of the 12/14-15 toxic-fill study:
"Yes, build it". Any change after switch-on is a dated amendment at the end of
this file, with its reason. The bot is `incentive_mm.py` (`TOX_PAUSE`,
`TOX_HALVE`), the scorer `imm_tox_ab_report.py`, the precedent the tape
trigger's live A/B (11/02, `tape_replay_long/PREREGISTRATION_LIVE_AB.md`).

## 1. What is tested

Two independent coin-flip tests on the live book. Each **unit** draws its own
arm; the control half is logged and left alone.

**PAUSE** (`IMM_TOX_PAUSE=ab`), families AI & tech, Politics & approval,
Weather & quakes (`series_family`):
- Unit: one of our maker fills on a side (bid / ask) of a market in those
  families, with no window open on that side. Not a taker fill, not a pad, not
  a lock leg. A fill that arrives after its window would have ended opens
  nothing.
- Window: from fill + 60 s to fill + 60 s + 60 min. A fill on the side in the
  first 60 s runs the window on from that fill. A fill inside the window opens
  nothing, in either arm.
- PAUSE arm: the side quotes nothing (rungs and pads) during the window, from
  the bot's first full cycle at or after its start. The other side quotes on.
- CONTROL arm: the same window, logged only.

**HALVE** (`IMM_TOX_HALVE=ab`), every family, waves included:
- Each market's external mid, (best external bid + ask) / 2, is recorded on
  every read the quote loop makes of it (on a change, and at least every 60 s).
- A side **moved** when d < -0.5c or d >= 2c. Here d = (mid now - the last mid
  read at or before now - 5 min, at most 15 min older than that moment), signed
  + away from the side: + up for a bid, + down for an ask. With no mid now, or no
  read old enough, it has not moved.
- Unit (episode): a side that moved, with no episode open on it. It ends 5 min
  after the move ends; a move inside those 5 min runs the same episode on.
  Markets the loop does not read in a cycle are judged on their last read.
- HALVE arm: the side's non-pad quotes rest x0.5 (rounded, at least 1
  contract) from the cycle the episode opens until it closes. The cut is an
  amend down, which keeps the queue place. The way back is an amend up, to the
  back of the line. Pads rest as built.
- CONTROL arm: logged only.

**The draw.** u = the first 13 hex digits of sha256("<key>|<salt>") /
16^13; treated when u < 0.5 (`IMM_TOX_AB_FRAC`).
- Pause: key = "<ticker>|<side>|<trade id>", salt "tox-pause-2026-12-15".
- Halving: key = "<ticker>|<side>|<start, ms>", salt "tox-halve-2026-12-15".
- The two salts make the tests independent, so their overlap is measured
  directly.

**Held units.** A unit whose side another rule already holds when it opens
(toxic halt, bait stop, sweep, group or candidate breaker, wave hold, fair
hold, the mid-move circuit breaker, another pause) gets its arm all the same, with the hold
named in its `held` field.

## 2. The record

Every unit writes an `open` line and a `close` line (reason `end` or `off`) to
`run-logs/incentive-mm/tox_ab_<UTC date>.jsonl`. A pause also writes an
`extend` line for each lead-in fill. Every bot start writes a `boot` line.
- Open pause windows are saved with the bot's state and ride a restart.
- Open halving episodes end at a restart. Their close is the next `boot`
  line: the bot restarted, and the episode ended there.
- Each close carries the bot's live reward estimate integrated over the unit:
  `rate_usd`, the market's share x pool, from the resting book.
- A pause close carries `pull_ts`, the first full cycle that pulled the side.
- A halving close carries `cut_at`, the first cycle that cut.

## 3. The value of a unit

**Fills.** Our maker, non-pad fills on the unit's market and side, once per
fill id, from the fills sink.
- A pause counts fills from fill + 60 s to 30 min after its window. Spans may
  overlap the side's next window, because the first fill after a window opens
  the next one. A cut there would leave every "30 min after" empty.
- The fill that opened the window is not in it.
- A halving counts fills from its start to its close.

**Mark-outs.** At 5 min, 30 min and 4 h: (mark - our price) x contracts / 100,
x -1 on an ask (+ = the fill made money).
- The mark is the first `mark_cents` in the bot's marks sink 5-15 min, 30-45
  min, or 4h-4h15 after the fill: the study's windows.
- There is no order-log fallback (2.5% of the study's fills used one). A fill
  with no mark in a window adds $0 there and is counted as unmarked, per arm.

**Forgone reward.** Treated units only. This is the bot's model, x1.25 so the
test leans against the rule:
- Pause: est $/day of the market at the open / 2 (one side) x dark time /
  86,400. Dark time runs from `pull_ts` (else the window's start) to the close
  (else the window's end).
- Halving: est $/day / 2 x (1 - 0.5^0.55) x (close - `cut_at`) / 86,400.
  Reward ~ size^0.55 (the 12/06 size test).

**Value** = the sum of the unit's mark-outs - its forgone reward. One value per
horizon.

## 4. The effect and its range

Per test and horizon:
- **effect** = (mean value of treated units - mean value of controls) x
  units per day. That is what treating every unit would add a day.
- Days run from the test's first unit through yesterday (UTC). A day with no
  unit counts.
- **90% CI:** bootstrap over UTC days, 2,000 resamples, seed 20261215.
- **4 h is primary; 30 min secondary.**
- **Shortfall** (the stop line's number) = (mean treated - mean control) at
  4 h x treated units: what the treated units made or lost against controls so
  far.

## 5. Verdicts (each test on its own; no early GO)

**STOP** (any day): the treated units trail the controls by more than $150 at
4 h (shortfall < -$150);
- or, from day 7, the reward given up runs above 1.25x the model, with the
  lower end of its 90% CI above 1.25 too. Measured = mean control `rate_usd` -
  mean treated `rate_usd`. Model = mean treated model, unscaled;
- or, from day 21 (the harm check), the 4 h effect's 90% CI lies wholly
  below $0.

STOP is a flag for Jack. The bot does not switch itself off.

**RUNNING** before the read day: day 28 for the pause, day 42 for the halving.

At and after the read day:
- **GO**: the 4 h effect > 0, its 90% CI's lower end > 0, and the 30 min
  effect >= 0. Treating every unit (`=on`) is Jack's call.
- **NO-GO**: the 4 h effect <= 0. Off is Jack's call.
- **INCONCLUSIVE**: otherwise. Jack decides: run on (the halving to day 56
  at most) or drop it.

## 6. Also read (never the verdict)

- The 4 h effect without the 5 events that add most to it and the 5 that take
  most from it.
- The units not held by another rule at the open, alone. This is the plan's
  "held gets no arm" reading. The draw ignores holds, so this subset is still
  randomized.
- Contracts filled per unit, treated / control: how much less we are filled
  when halved, or paused.
- The 30 min after a pause window, per arm (part of the value).
- The 30 min after a halving episode, per arm. This is the restore at the
  back of the line, NOT in the value.
- The reward given up, measured against the model, and per family.
- **Checks:** the treated share against 50%; every draw recomputed from its
  key and salt; units in mode `on` (outside the A/B); units with no close
  line; units with no reward estimate; unmarked fills per arm.

## 7. Expected, from the study (modelled, not measured)

Replay 11/16-12/14, the shipped rules on archived data:
- Pause at 60 min, three families: +$8.3/day at 30 min, +$13.3 at 4 h, all
  folds. About break-even without each family's top 5 events.
- Halving with its 5 min tail, every family: +$16.0 / +$48.8 a day; +$0.1 /
  +$20.8 without its top 10 events. With no tail: +$11.6 / +$29.4.
- Both together: +$20.9 / +$56.5.

Power (the study's model, the replay's effect taken as true), the chance of GO:
- Pause at 4 h: 62% at 4 weeks.
- Halving at 4 h: 85% at 6 weeks, 94% at 8.
- If the real effect is half the replay's, both mostly end INCONCLUSIVE.
- The test gives up about half the modelled gain while it runs.

## 8. Built differently from the plan as stated (reasons)

1. **Held units get an arm,** where the plan said a held trigger gets none.
   A breaker the fill itself trips holds about 20 min, while the pause runs
   60, so the pause still acts after the hold. "On" would treat these units,
   and the replay counted their fills. The plan's reading is §6's held-out
   subset.
2. **The halving's way back is an amend up** (back of the line), not a second
   order for the missing half.
   - The bot's BACK OF THE LINE rule (10/17) already moves front orders to
     the back.
   - LIP rewards are pro-rata on size, not queue place.
   - A second order would break the diff's one-quote, one-order match.
   - The cut itself is an amend down, which keeps the place (a sub-penny
     price is cancel and replace).
3. **"Moved toward" is more than 0.5c** (d < -0.5), as replayed, where the plan
   said "at least 0.5c". On whole-cent books that is 1c+.
4. **The reward given up is measured by the bot's live share estimate**
   (frac x pool on the resting book, integrated per unit, both arms), not the
   order log, which is 477 MB a day. It is modelled reward, not Kalshi's
   credit.
5. **The reward stop is checked from day 7, on its CI's lower end,** where the
   plan said "any day". A one-day bootstrap is the point itself. The measured
   gap is a difference of two noisy means (reward per unit varies 100x across
   markets), so a raw daily check would flag STOP on noise. The card shows the
   ratio from day 1.
6. **The harm check is a rule:** from day 21, a 4 h CI wholly below $0 is
   STOP. The plan said a 3-week check looks only for harm.
7. **Mark-outs come from the marks sink only,** with no order-log fallback.
8. **Pads rest as built** in a halved side (pad fills were outside the study).
   The halving's cut comes after every sizing rule but the hard order cap,
   which stays last; the cap is off on the primary, so it halves what would
   rest.
9. **The code default is armed** (`ab`); the launcher is unchanged.

## 9. Known limits (what this does not test)

- The pause pulls at the next full cycle, about 35-70 s after its start; fast
  ticks do not pull non-fast markets. A fill in that gap counts in both arms
  (intent to treat).
- The halving reads the mid every cycle, where the replay sampled at order-log
  rows. Live episodes may be more frequent and shorter than replayed.
- After a halving episode the side is at the back of the line. Its fills in
  the 30 min after are read (§6) but not scored.
- A halving episode open at a restart ends there (both arms alike). The mid
  record rebuilds over 5 min after a start, so no episode opens then.
- `whydark` / `imm_why` do not know the pause: a paused side reads as not
  explained there. The tox_ab sink names it.
- A paused side's closing orders come down too (the plan: "that side's
  orders"), so a position on it can wait up to an hour longer to close. Its
  cost shows only through the fills after the window.
- The value counts trading and modelled reward. Inventory carried past 4 h,
  and a market the pause keeps one-sided (Kalshi's two-sided rule may then pay
  nobody), show only through the measured reward check.

## 10. Back out

- No restart: `tox_pause_off.txt` / `tox_halve_off.txt` in
  `run-logs/incentive-mm` (read within 30 s). Every open unit closes, reason
  `off`.
- Or `IMM_TOX_PAUSE=off` / `IMM_TOX_HALVE=off` in the launcher, then
  `restart_imm.ps1 -Task`.

## Amendments

- **2027-01-01, BOTH TESTS ENDED BY JACK BEFORE THEIR READ DAYS** ("End the toxic fill pause AB and
  Book-move halving AB test and turn both on 100%"). The code default of `IMM_TOX_PAUSE` and
  `IMM_TOX_HALVE` is `on`: every fill in the three families pauses its side, every move halves its
  side, on both accounts, and there are no controls from then on. The rules themselves (families,
  windows, move bars, the half) are unchanged.
  - **No verdict was reached.** The last score, through 12/31 UTC (day 17 of 28 and 17 of 42;
    treated against control, net of the modelled reward given up):

    | | Pause | Halving |
    |---|---|---|
    | Units treated / control | 662 / 720 | 106,395 / 106,023 |
    | Every unit treated, a day at 4 h | +$14.05 (90% -$2.70 to +$33.16) | +$26.18 (90% -$38.64 to +$94.31) |
    | Every unit treated, a day at 30 min | -$1.93 | +$2.91 |
    | The same at 4 h without the 5 largest events each way | -$0.93 | +$10.59 |
    | Reward given up against the model (stop above 1.25x) | 0.90x | 1.15x |

  - 2027-01-01 UTC is the last day with a coin flip and a part day: `imm_tox_ab_report.py` scores
    through it at most (`ENDED`), verdict ENDED. The review's 1c rows and the digest's cards stop there.
  - A control window open at the switch ran out by itself (an hour at most). Lines after the switch
    carry `mode: "on"` and `u: null`; they are not a comparison of anything.
  - The cash pick-off halt (`IMM_TOXIC_PICKOFF_USD`), left out of the three pause families while the
    coin flip ran, covers them again.
