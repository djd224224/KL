---
name: market-wave
description: >-
  Executable runbook for quoting a wave of newly incentivized Kalshi markets with the IMM (elections, politics, awards, the "after economic events" metals / FX / crypto / S&P 500 ladders, sports props such as the NFL LADDER / ESCALATOR waves, any series) without getting picked off, and for sizing a wave over the $1 payout floor. End to end: detect (wave_detect.py), choose scope, pass the gates (pvd_waves.py preflight), list on the default preset, start the dashboard, verify quoting, watch pick-offs, report and ask what to tune. Use when a wave or batch of programs launches (sports too: NFL / NBA / NHL / MLB / esports props, head-to-heads, MVPs), an upcoming-wave notice arrives or Jack asks what's coming, Jack names series to quote fast, he invokes /market-wave, or the 24/7 wave check reports a wave. Also for a live wave's follow-ups: pacing under $1, "size them up", a share target ("at least 2% of each book"), why a market isn't quoting or is one-sided, "why denied", other makers' walls stepping up, the fair's edge, the wave dashboard's tiles and tables, "am I getting baited", pick-off / dark / relight alerts, new periods, switch files, the post-mortem.
---

# Market wave runbook

What taught it (details and numbers: `history.md` beside this file):

- **9/24-10/20 NFL LADDER / ESCALATOR waves** (before the registry; the bot's sports family): 1,509 player-prop markets over 48 games, $694k listed; we took $7.2k of credits against -$1.1k of fills. A 400-lot bought at 40c against a 5c fair on a dislocated escalator book -> no player props without a fair. The inactives and the contracts' non-participation rules -> the cutoffs. Other makers diluted us within hours, and our bids were the losing side. Type E: section 16 and `sports.md`.
- **11/04 post-vote election wave** and **11/06 2028 election wave** (1,827 programs; ~1,880 markets; first quotes 25 min after the ask).
- **11/07-11/08 pick-offs** (Jack: "the pickoffs yesterday were unacceptable"): baited thin books took ~$2.9k on the House night; 53 adding fills ~$4.3k that day. Section 1.
- **Two auto-listed overnight batches turned off** (w1107-mixed, w1108-mixed): the 5+-event rule, the info-risk screen, the gates.
- **11/11 2028 relight (w1111-elec2028):** 1 of 724 relit markets quoted under the unwind-only lock while the texts said "greenlit". Fixed by stamping, the dark check and registry waves (section 14).
- **11/11 Senate/Gov nominees (w1111-statenom):** auto-listed; 440 of 654 dark at first (not election-family members); the rate fell ~$4.4k -> ~$0.75k/day in a day as other makers crowded in; Jack's six size-ups by cost bucket; the 11/12 cross-event sweep (18 events, -$256 at marks), not bait -> the group breaker.
- **11/13 FX + metals "after economic events" (w1113-fxmetals):** quoted only through the weekend program; no fair at first (84 of 1,002 quotes 5c+ on the wrong side); ticker dates misread; tails screened out; the 8,000-order read doubled 3,462 sides; 76% under the $1 floor until sized up to 5x. Sections 11-12.
- **11/14 known shapes** (Jack: "yes for upcoming new shapes, notify me and it's my call so dont default to turning it on e.g. KXYTVIEWSHIGH. but default to running the wave for elections, after economic events, and things of similar shapes to what's been run on waves so far"): the `NEW` verdict for a shape no wave has run; the after-economic-events waves relight themselves (sections 0.1, 2, 12).
- **11/14 crypto after-events strikes (w1114-cryptoev):** quoting around the crypto fair; listed strikes had to behave like wave books; the size model overpromised (45 of 108); bank early at 1,500 a side took 230 -> 469 of 498 strikes to $1+; dropping banked strikes to 300 cut ~$1.4k -> ~$0.6k/day until Jack kept 1,500; then jump holds and restarts took about a third of its hours. Sections 10-12.
- **11/15 one name across states, and the ladders' protections:** a taker bought Mark Kelly YES state by state (KXDPRESPRIMARY, 7 states in 80 s) -> the candidate breaker and the batched fast pull (736cc94). None of that reached the crypto / FX ladders -> the fair hold pull (a held coin's or pair's orders all at once) and a cross-event group for every wave series (2063782); the $1-floor check reads the bot's own fair (crypto: offs only). Sections 1.2, 11, 12.
- **11/18 FX relight: the wall race** (336 strikes, $17.57/day each, 2 contracts ever traded).
  - 211 were denied "under bar" against 30-230k-contract walls -> `scan_max_mult` (Jack: "1.5-3x the size").
  - The floor check turned 99 off on first-hour reads -> the `held` and `restoring` rules.
  - The walls stepped up four times in four hours -> cheap tiers to 15c.
  - One-sided strikes -> the far-from-fair guard exemption and a 0c FX edge.
  - The dash's one-cycle pacing -> the 15-min mean, the Latest relight row, the One side or both table.
  - Near-fair quoting modelled and declined ("No, stay at walls").
  - Result: 313 of 336 at 2%+ share. Sections 6, 11, 12, 14; `history.md`.
- **11/23 relights start where they ended** (Jack, ahead of the FX relight of two new December events: "also on relights -- size based on where those events ended. update market-wave skill according to that"). Until then every new period started over: a market new to the list at x1, climbing back through the floor check for hours, while its series' last period had ended at a median x4.5-5 (GBP / JPY / MXN 11/22, AUD 11/15). A relit market kept its own multiple but was judged for listing at 1-2x. Now the relight carry (section 11).
- **11/19 S&P 500 after-events ladder (w1119-inx):** Jack "Build a fair, then list". The books were empty at the start, so we were the first maker: 228 strikes listed at 19:04Z, every one judged at $1+ within 30 min, ~$456 banked over the 2.4-day period (modelled), 0 fills. Its fair re-anchors to the S&P's own 5-min bars, not Friday's close. Section 12.
- **11/21 a 2c jump on a 3c book (KXDPRESPRIMARY-28NH-MKEL, -$100):** our bid followed a pumped book up 3 -> 4 -> 5c at 7,692 contracts, a seller filled 6,652 of it at 5c, the book fell back and the unwind sold them at 3.5c. 2c was under the off-usual cut's 3c line -> its 40% line (f748498, Jack "Yes build it"). Three round trips since, all at 300 lots (-$32). Sections 1.2, 1.4, 9.
- **11/12-11/22 alerts that misled:** Kalshi's Thursday pause texted "DARK, WAVE-WIDE" twice; 36 flash emails on the S&P strikes in one night with 0 fills; a relight text counted 228 listed markets twice. Section 14.

Background reading, only when time allows: memories `jack-working-style`, `imm-quoting-triage`, `market-wave-playbook`. Lookup tables (tools, list fields, bot knobs, deploy safety, gotchas): `reference.md` beside this file. Sports (type E): `sports.md` beside this file.

---

## 0. Invocation contract (read this first)

**Speed matters, but nothing lists without passing the gates.** Jack's standing direction: "just start quoting them all first, to start earning. and then let me know what adjustments you want to make". So: quote everything that passes section 1's rules and `preflight`, at the safe default preset, right away, then report. On a short program window add his 11/14 rule: "quoting time is valuable given the incentive window is so short, so prioritize quoting time".

| Step | Target time | Output |
|---|---|---|
| 1. Detect and size up | <= 5 min | `wave_detect.py` table + JSON |
| 2. Choose scope | <= 2 min | series in / out with reasons (FIT / NEAR / FEW / CHECK / SOON / MEMBER), and the wave type (0.1) |
| 3. Preflight (the gate) | <= 1 min | `pvd_waves.py preflight ...`: exit 0, or stop and tell Jack why |
| 4. List and tune | <= 10 min | `pvd_waves.py add` + `run --write` |
| 5. Dashboard | <= 1 min | `pvd_waves.py dash` -> URL |
| 6. Verify the bot is quoting | <= 10 min | reload + selection + `pvd_waves.py whydark NAME` |
| 7. Report and ask | right after | parameters, guards, numbers (`pace`), tune menu, "Want to tune any of these?" |
| 8. Watch | every tune / 15 min | `pvd_waves.py pickoffs` (the relight task's pass 8 runs it with `--act`) |

Keep Jack posted with one line per step. Before the first tool call, say what lit and that you're deploying.

### 0.1 Wave types (pick first; they take different steps)

| Type | Looks like | Steps | Sizing | Seen |
|---|---|---|---|---|
| **A. Long-dated** (elections, politics, awards, entertainment) | programs of a week+, outcomes weeks to months out (NEAR, 1-14 d, is its own group), many events a series | 0-11, 13-15 | default preset; an ELECTION wave also gets the election tiers from the start, 5-15c x4 and 15-30c x2 (Jack 11/26; below); other size-ups are Jack's word, offered after a clean day (he often asks sooner: then say how clean it has been) | w1111-elec2028, w1111-statenom |
| **B. Short-window live-price ladders** | "after economic events" `KX*EVENT` strikes (metals, FX, crypto, yields): 1-2 day programs, thousands of strikes, settle on a feed price at one minute | 0-4, then 12 (the fair and dates BEFORE listing), then 5-11 and 13-15 | a fair is required before anything lists; bank early; the floor protocol | w1113-fxmetals, w1114-cryptoev |
| **C. New period of a registry wave** (a relight) | the same series' programs restart | nothing by hand: pass 7 relists and retunes (section 14) | starts where the last period ended (Jack 11/23): the registry's CURRENT args -- including any size-up Jack made -- and, on a wave with a multiples file, the relight carry (section 11: each market its own multiple, a new event's markets where their series ended); say so in the report | 2028 relight 11/11; FX 11/24 |
| **D. Hand-named one-off** | Jack names a series or market | 0-8 on his word (it overrides FEW / CHECK; report the verdict anyway) | default | w1109-control |
| **E. Sports** (game props, season props, esports) | player-stat ladders / escalators, head-to-heads and game markets listed 1-3 days before a game; season props and MVPs; settle on a box score or a decided round | 2 (detect), then `sports.md` section 4: a sports family quotes it (`MEMBER`) or it is Jack's call (`CHECK`); never on the wave list (the families carry the game clock and the news rules) | the family's own (NFL ladders 400 a side, auto families x3); changing it is Jack's word | NFL LADDER / ESCALATOR 9/24-10/20 (`sports.md` section 5) |

**Known shapes run by default; a new shape is Jack's call** (Jack 2026-11-14: "yes for upcoming new shapes, notify me and it's my call so dont default to turning it on e.g. KXYTVIEWSHIGH. but default to running the wave for elections, after economic events, and things of similar shapes to what's been run on waves so far"):
- **Type A:** auto mode lists the detector's FIT / NEAR series with 5+ events (its NEAR group included), and FIT / NEAR now need a KNOWN SHAPE: a Kalshi category Jack has run as waves and kept (`KNOWN_SHAPES` in `wave_detect.py`: Elections, Politics; the auto waves he turned off, w1107-mixed / w1108-mixed, don't count). Any other category that would be FIT / NEAR is `NEW`: held for him and TEXTED, never auto-listed (KXYTVIEWSHIGH: Entertainment, settles on charts.youtube.com). Adding a shape is his word: add the category to `KNOWN_SHAPES`.
- **Type B relights itself:** the after-economic-events registry waves list each new batch of their own series in pass 7 (the detector calls those series LISTED): w1113-fxmetals with no stop cap, any time its programs run (Jack 11/14: "after-economic events can quote anytime not just when markets are shut, but need a fair value"), on `wave_fair.py`'s fair (its Friday close rolled each weekend; the weekday mode while FX and metals trade, section 12); w1114-cryptoev with no stop cap, gated by the bot's crypto fair. Nothing rests on a strike without a fair. Each relight starts on the wave's current args (bank-early, floor_auto, margins) and at the sizes its markets ended at (the relight carry, section 11). A ladder no registry wave lists (yields, a new asset) is CHECK: Jack's call. Auto mode never creates a type B wave.
- On 11/13 the metals came back FIT (Commodities) and only the auto run's own judgment kept them off a no-fair default listing: since 11/14 every `KX<asset>EVENT` ladder is LISTED (its wave relights it) or CHECK.
- **Type E (sports) is never a known shape.** Sports is a risky category, so a sports series reads `MEMBER` or `CHECK`. `MEMBER`: a sports family in the bot quotes it on its own clock, fair and news rules (the ladder / escalator name pattern, the NFL and league auto families, the MLB MVPs). `CHECK`: Jack's call. Auto mode lists neither, and no sports series goes on the wave list, which has no kickoff clock, news hold or player fair (`sports.md`).

**What the skill may do on its own (manual or auto mode):**
- List FIT series on the `default` preset, and NEAR series as the wave's NEAR group (the 11/04 midterm treatment).
- Start the dashboard, run the tune, verify, run the pick-off watch.
- Stand a picked-off REGISTRY-wave market down at its base size (`pickoffs --act`), and turn off a wave it just added that didn't go live (`pvd_waves.py stop`).
- Exclude SOON / CHECK / NEW / MEMBER / FEW series, and say so.
- Run the read-only `pace`, `whydark`, `darkcheck`, `report`, `resize` WITHOUT `--apply`, and `wave_detect.py --upcoming` WITHOUT `--update-state` (section 2.1), any time.
- **The election tiers on every election wave, manual or auto mode** (Jack 2026-11-26: "4x the 5-15c, 2x the 15-30c on election market wave. save that for future election market waves"). An election wave = a type A wave whose series are Kalshi's Elections category (races, primaries, nominees, control, seat counts). Politics waves (w1111-pol) keep the default.
  - Right after the add, `python pvd_waves.py setarg NAME cheap-tiers 2:10,5:5,15:4,30:2`, then `run --only NAME --write`. The default preset's `2:10,5:5` stays below 5c; 30c+ stays x1.
  - Cost = a bid's price or 100 - an ask's: 5-15c is bids at 5-15c AND asks at 85-95c; 15-30c is bids at 15-30c and asks at 70-85c. Say so in the report.
  - A wave already resting a band above x4 / x2 keeps its own tiers: this never lowers one. Putting 4x / 2x ON TOP of a wave's higher tiers is Jack's word per wave. On 11/26:
    - w1111-w28 and w1109-control (x1 in both bands before) got `2:10,5:5,15:4,30:2`.
    - w1111-elec2028 got it on top (Jack: "Yes, 4x/2x on top", 22:23Z): `2:15,7.5:15,15:6.75,30:3.375` -> `2:15,5:15,7.5:60,15:27,30:6.75` (2-5c stays x15). 121 sides re-sized, every one exactly x4 (49) or x2 (72); cash if every changed side filled $48k -> $133k. DeSantis bids across 49 states took $18k -> $74k of it: one name, so a dropout is one bet (the candidate breaker is the guard).
    - The relight budget doubles with it: elec2028's D primaries (546 on, 51 events, relit 11/27 05:00Z) counted ~$365k at the old tiers vs ~$764k at the new ones (bank max 300 x tier x multiple, last known touches), against ~$373k of room on the $550k budget. Jack: "Yes, $1M" -> `set w1111-elec2028 budget 1000000` (room $823,504). Check the 05:00Z scan's `M over budget` line.
    - w1111-statenom (`2:30,5:15,15:11.25,30:3,...`) was left alone.
  - Preflight then WARNs "cheap tiers ... above the default preset" on that wave: expected. In auto mode `add --auto` runs its gates on the default preset, BEFORE the setarg, so it still passes; the setarg comes after.
  - The budget counts the bigger sides (bank max 300 x 4 = 1,200 a side at 5-15c, 600 at 15-30c): read the scan's `M over budget` after the first pass.
- **The $1-floor protocol (section 11) on a type B wave with a live fair, in MANUAL mode** (Jack 2026-11-14: "Yes, pre-approve"): run it without asking first, then report what it did. Bank early up to 5x the base (`setarg NAME bank-size` / `bank-max`, e.g. 1,500 on a 300 base) until $1.30 is banked; `resize --apply` up to 5x aiming at $1.20; off under $1 only on two reads. Only while the fair is live (FX / metals: a fresh `--fair-file` from `fair_cmd`; crypto strikes: `crypto_event_fair`) and preflight passes. Never in auto mode, never above 5x, never on a market Jack turned off, never on a wave without a fair.

**What needs Jack's yes** (offer it in the report; never do it on your own):
- `--no-halts` or `--halts-on`.
- Any size-up: `--size-mult`, `--series-tier`, `--cheap-tiers` above the default (mid-price tiers included), a bank size above 300, a pin above base, `resize --apply` -- except the $1-floor protocol on a type B wave with a live fair, pre-approved 11/14, and the election tiers (5-15c x4, 15-30c x2) on an election wave, standing since 11/26 (both above). Anything past the election tiers on an election wave is still his word.
- The `2028` preset.
- Extra budget above +$100k (auto mode: never above +$50k).
- Quoting SOON, CHECK, NEW or FEW series, an info-risk title, or a type B ladder outside its registry wave's own relight (a new asset, yields).
- Anything that changes how a sports family quotes (type E): its size, its asks or cash switch, a cutoff, its fair or news gate, enrolling or cutting a series, quoting a `CHECK` sports series.
- Adding a shape to `KNOWN_SHAPES` (a NEW shape he runs and wants by default from then on).
- Lifting a market he turned off mid-period ("Keep them off", FX 11/14: don't re-offer the lift for that wave). At its next relight an off ends by default (12/04); when he says to keep one off for good, put it on the wave's `keep_off`.
- Removing a pick-off stand-down (a market pin or a series pin).
- Editing `run_pvd_scan_waves.cmd` (pass 6's args, e.g. a stand-down pin for a pass-6 market) or another wave's settings.
- Creating, deleting or renaming a switch file (HALT, UNWIND_ONLY*). Section 13.
- Launcher changes (resting-order cap, placement cap, collateral budget): each is a restart.
- Bot code changes, schedules (the 24/7 check's prompt included), money (shard transfers: give him the command), commits.

**Auto mode** (started by the scheduled check `market-wave-overnight-check`, now 24/7; nobody watching):
- Same steps, plus these rules:
  - `preflight --auto` must exit 0 before anything is written.
  - The add is `add --auto --detect ... --budget 50000`, which re-runs the gates (capacity and shard cash included) and writes nothing on a FAIL.
  - If the bot doesn't reload and place within ~10 min, run `pvd_waves.py stop NAME`.
- **Alerts go through `wave_alert.py`, never by hand.** Jack 2026-11-08: "make sure my texts / email alerts on market waves are clear: X # of events greenlit or denied, reasoning, 10 names".
  - Line 1: what happened, plus events greenlit / denied. Then "Greenlit because" / "Denied because", then 10 event names.
  - Commands:
    - `wave_alert.py wave --detect ... --outcome live|not-live|needs-you|error [--wave NAME --listed N --est-day X --report PATH | --why-not "..."] --send`
    - `wave_alert.py relight --relight ... --send`
    - `wave_alert.py pickoff --pickoffs ... --send`
    - `wave_alert.py upcoming --upcoming ... --send` (pass 11 sends it: section 2.1)
  - Without `--send` it only prints a preview.
- **Texts and email are the only routes that reliably reach Jack.** A PushNotification from a scheduled run never reached his phone. Send the PUSH line anyway.
  - Texts go through `sms_alert.py --long` (<= 900 chars), capped 1 per 10 min and 10 a day (exit 2 = capped, fine).
  - It texts for: every quotable wave (exit 3), live or not; an UPCOMING wave that would be greenlit (pass 11, section 2.1); a relight of 100+ markets or a 1,000+ program jump; a pick-off of $25+ new (was $100 until 11/20), a market's round trips netting $25+ lost in 24 h (11/20), a series trip or a stand-down; dark-check and bait-watch alerts (section 14).
  - It emails Jack's inbox (wave_alert.py's ALERT_TO) on every trigger.
- Jack can answer by text (task "KL sms-inbox" / `phone_actions.py`): pause-overnight writes `run-logs/pvd-scan/OVERNIGHT_PAUSED` and the check stops on its own. Never delete that file.
- Then end. Jack tunes later in a normal session.

---

## 1. Pick-off rules (read every time)

### 1.1 What happened (numbers: `history.md`)

- **11/07-11/08:** every wave fill since 11/04 netted -$4,094 (losing fills -$6,033). Baits on thin books (a lone ~200-lot 9-37c off fair, our rung re-anchored to it, a taker of exactly our size, the bait pulled) cost -$3,653 in 19 fills; real repricing -$550; a cross-market sweep of 90c+ sides -$352; a halt-restart rejoin -$89; a one-event auto-listing -$26. Nothing alerted; the halts were not the bait defense.
- **11/12 (w1111-statenom), a sweep, not bait:** one seller took the whole top bid level from every maker in 18 KXSENATENOM markets in 21 min (both parties' favorites, 32-91c). Our 17 full fills + 2,071 @ 9.7c (39% of that level after the 6-15c size-up): -$130 at marks, -$256 by evening. The per-event sweep breaker can't stop a taker that moves to the next event -> the group breaker.
- **11/13-11/14 (type B):** with no fair, 84 of 1,002 FX/metals quotes sat 5c+ on the wrong side (if all filled: -$1,602), and the pick-off watch marked a -$12 fill +$56 off a 26x95 book. The 8,000-order read under a 12,000 cap left 3,462 sides doubled for ~2 h (2 doubled fills, -$34). Crypto: 4 fills in ~27 h (three ETH takes of 11-23 lots; a 1,000-lot SOL bid at 9c in the 11/14 21:58Z selloff, ~1c under the fair, +$44 by the next morning).
- **11/15 (w1111-elec2028), one name across states:** a taker bought Mark Kelly YES at 2c in KXDPRESPRIMARY state by state (AK, CA, CO, CT, HI, IA, ID in 80 s): 1,600 contracts off our asks, about -$24. Every state is its own event; the group breaker tripped on CA 29 s after AK, but its 1,063-order pull ran at 120 cancels a minute in no set order, and five more filled 4-50 s after the trip -> the candidate breaker and the fast pull (736cc94).

### 1.2 The defense stack (live)

| Layer | Where | What it does | Evidence |
|---|---|---|---|
| Close clamp | bot, 340fbe9 + 3032ea8 | The side that REDUCES a position rests no more than 5c past its 6 h usual price toward the taker, or at breakeven or better where that reaches further (Jack 11/08) | Every reducing-side bait fill of 11/07 to 0 |
| Wave unwind | bot, 85a5d8e + 95eef3b | While UNWIND_ONLY_WAVES exists, a HELD market still on the wave list rests one closing order for the whole position at the outside price: never better than the best outside 20+ lot (no lead), at most 5c past its usual price toward the taker or at cost where that's further (the close clamp's bound: no bait), at cost while it has no usual price; its adding side rests 0. A held market whose list stop has passed (its period over, not relit) is closed by the bot's held-wave unwind (`_wave_unwind_manage`) on the whole 1-99c band (12/02 fix: the 2c deep-rung floor had kept a 1c buy-back from resting at all), and `pvd_scan.py` relists a held market whenever its program runs, under the bar or with no quotable side, never charged to the budget (HELD MARKETS RELIST, `PVD_SCAN_HELD_RELIST=0` = off; Jack 12/02 of KXRPRESPRIMARY-28IA-BDON, short 200 at 2c, dark from 05:00Z: "it should have relisted and it should be unwinding"). Its close still never leads: behind a giant wall at the best price it rests and waits. A market stopped by hand (`pvd_waves.py stop`, "stopped") is not unwound: its position rides. Jack 11/12: "unwind, doesnt have to be at breakeven but dont lead", "and make sure unwind positions also dont get baited". Closing orders ride through restarts (11/13: "Yes, keep them"). Back out: `IMM_UNWIND_WAVES_AT_COST=1`. On a live FX / crypto fair the unwind also never sells under the fair (ask >= ceil(fair)). **At market, per market (ebf88f7, Jack 11/19 on T16150: "ok to unwind at worse than breakeven"):** a market named in `run-logs/incentive-mm/UNWIND_AT_MARKET.json` (`{ticker: {"by", "limit_c"}}`, read every cycle; naming a market is Jack's word) joins the best external price with 20+ lots, past its cost, the usual-price bound and the fair; never past its `limit_c`; the join wait still applies | What-if at deploy: -$3.0k realized if all filled, already marked |
| Off-usual size | bot, a0e19ff + f748498 | A listed side resting toward the taker past its 6 h median EXTERNAL touch by 3c, or by 40% of one contract's cost at that usual price where that is less, rests only base size (the 40% line: f748498, Jack 11/21 "Yes build it"; 1.32c on a 3.3c bid, the 3c line from a 7.5c side up; not on the FX / metals / crypto / S&P ladders, whose fair bounds every price; `IMM_PVD_OFF_USUAL_FRAC=0` = the 3c line alone; its log lines add "(over 40% of its cost)"); cold start (under 4 samples, ~1 h) base too (crypto strikes 400, 1f68841). It also holds Jack's size-ups at base while other makers bid the prices up (statenom 11/12: 282 of 365 sides). Exempt since 8281473: a wave side 10c+ (20c until 32bd17c) on the safe side of its live FX / crypto event fair (section 12, the wall race) | $3,041 of the House-night losses. The 40% line, replayed on the 2028 wave's 23 adding fills 11/18-11/21: cuts exactly the two NH-MKEL buys (8,564 of 16,145 contracts) |
| Re-anchor cap | tune, every 15 min | Toward the taker a limit moves <= 5c a run, held a run after a 10c+ jump or an empty side | $3,003 |
| Join wait + rest memory | bot, 4903ecb + a0e19ff | Joining a better price waits 2 s per $ at risk ($50 free), penny and 0.1c books; a side back after a halt starts from its last rest. Exempt since 8281473: a wave side 10c+ on the safe side of its live fair (`IMM_FAR_FROM_FAIR_C`) joins at once | $1,160-2,386; 11/12: 112 better prices pulled before we joined |
| Lone-ref guard (waves) | bot, 3032ea8 | A listed side whose reference is a lone thin top (< 3 x target/5, 20c+ off the rest) our rung jumped to stands aside. At go-live after darkness every single-maker top counts as a jump: 37 KXPRESSTATE sides (11/11), ~500 statenom sides at its listing and ~155 by the afternoon -- expected, leave it | Logged before every House bait |
| Twin check | bot, 6fbad53 | Jack 11/11: "make sure the quotes on each side make sense relative to each other". A bid rests at most 100 - the siblings' bids (+2c); a D/R ask at least the other leg's NO bid (-2c); re-priced, never cancelled. Treats a 2-candidate nominee event as a pair (asks move up only) | $736 of the 2028 losers; 0 re-prices when legs agree |
| Twin block | tune | A D/R pair's same-bet leg rests nothing once one leg holds 200+ | |
| Group breaker | bot, 76d9201 + 25cbd54; wave series groups 2063782 | The 2nd fill of 200+ on the same side in a DIFFERENT event of one group within 10 min holds that side of the whole group 20 min (Jack 11/12-11/13: "after the 3rd fill and hold for 20min", then "on the 2nd fill"). Groups: NFL games, Carbon Arc, corn yields, US general elections, state legislatures; since 11/15 every other wave series is its own group ("wave KXBTCEVENT": a coin's strikes in its other events, an FX pair's, a politics series), but a no-halts series. `IMM_SWEEP_GROUP_MIN_EVENTS=3` backs it out; `IMM_WAVE_GROUPS=off` drops the series groups | The 11/12 sweep: ~$117 of -$130 avoided, ~$10 of rewards a trip. Series groups replayed 11/06-11/15: 0 trips |
| Candidate breaker | bot, 736cc94 | A maker fill of 200+ on a name in a per-state series (KXDPRESPRIMARY-28AK-MKEL) holds that name's side in every state 10 min, pulled at once; the other names, the other side and other series keep quoting. Only the presidential primaries have that shape | Replay of 11/15: 1,300 of the 1,600 Kelly contracts never fill |
| Fast pull | bot, 736cc94 | Breaker pulls and the cycle's cancels go 20 to a batch DELETE, paced to the write tokens; a pull goes most at risk first (the hit name in its series, then its series, the name elsewhere, the rest), at most 20 s. `IMM_PULL_BATCH=1` = one by one | 1,063 orders ~9 s (was ~85 s) |
| Wave breaker + 200+ tape trigger | bot | Two 200+ fills at 90c+ in 10 min hold 90c+ rungs 15 min -- NO-HALTS series only, so it misses default-preset waves | $207 on 11/07 |
| Sweep breaker, tape trigger, toxic halts, bait-fingerprint stop | bot | Pull the event or side after a cleared order, a 100+ burst, two pick-offs, or a whole-rung bait fill | Per event only |
| Fair limits (type B) | bot `fx_event_fair` (FX + metals, 70d05b7 + d736cc4) and `crypto_event_fair`, live every 15 s; tune `--fair-file` underneath | Bids <= fair - margin, asks >= fair + margin, live every cycle (the margin: section 12). A strike stands aside -- rests NOTHING, weekend or weekday -- on a read 180 s old, a jump hold, no kept close or (weekdays) 12 h to its measurement; the weekend's 2c / 98c floor is only for strikes with a fair | 0 of 650 FX quotes wrong-side after |
| Fair hold pull | bot, 2063782 | A coin or FX / metals series in its jump hold or on a stale read has EVERY order on it pulled at the feed's next look (~0.5 s), in batches, and nothing placed or amended on it until it is back. It was strike by strike as the quote loop got there: BTC's 02:05Z 11/15 hold took 95 s for its 128 orders. `IMM_FAIR_HOLD_PULL=off`; log `fair hold pull: crypto BTC (...)`, sink `fair_hold_<date>.jsonl` | Built 11/15 |
| Earn only | bot, 1fd880b (another session, 11/15) | The quote loop's last step: no rung rests that the program's 1,000-contract walk would not pay, except on the side that reduces a position (Jack: "unless purposefully unwinding, no IMM should quote without earning"). `IMM_EARN_ONLY` on / dry / off | 13:49Z 11/15: 273 markets resting earned nothing, 258 of them reduce-only |
| Full-earn size | bot, 44ffefd | Cuts a listed side to the smallest size keeping 95% of its share | Small |
| Pick-off watch | `pvd_waves.py pickoffs`, pass 8 | Adding fills marked to the book with OUR orders out; 5c+ and $25+ = flagged; 3+ in a series = series trip; `--act` pins at base. Round trips opened and closed inside 24 h netting $25+ lost alert too (11/20, alert only) | Texts at $25+ (11/20; was $100) |
| Bait watch | `bait_watch.py`, pass 10 | Texts a bait-fingerprint stop or a 3rd sweep trip in 30 min; emails toxic halts, 2nd sweeps, flashes | 11/11-11/14: 0 texts |
| Heightened bait mode | bot, b41c0d4, DRY | Logs "pulls" (10c+ better, stood 10 s+, our rung followed, then pulled) and "strikes"; protective actions not built; score after 7 days (`imm_heightened_report.py`) | Narrowed 11/14 from ~18,500 trips/day |
| Scope rules | detector + bot | 5+ events a series; info-risk titles -> CHECK; company KPIs frozen | w1107/w1108 would not have listed |
| P&L halts | bot | Daily loss -$8,000 (P&L today marked without our own orders or fills); net halt off; account-value drop -$2,000 | Real prices since 0393404 |

### 1.3 The rules

1. **No listing without `preflight` exit 0** (section 4). Auto mode: `add --auto` enforces it.
2. **Scope:**
   - 5+ events in the series (Jack: "market WAVES autoquoting overnight should only enroll WAVES, meaning 5+ more events in the same family").
   - FIT or NEAR only, which means a known shape (`KNOWN_SHAPES`: Elections, Politics; a `NEW` shape is Jack's call); no company KPIs; nothing on the blocklist.
   - Info-risk titles are Jack's call: personnel, appearances / announcements, counts of reported events, pre-taped TV, company reports.
   - Ask "what moves this price, and can someone see it before our resting order moves?" "Truly far" means the OUTCOME date, not Kalshi's settle date.
   - Live-price ladders (type B) only with a fair (Jack 11/14: "after-economic events can quote anytime not just when markets are shut, but need a fair value"): the bot's live fair every 15 s (FX / metals `fx_event_fair`, crypto `crypto_event_fair`), `wave_fair.py`'s file underneath for FX / metals. A strike the fair stands aside rests nothing, weekend or weekday; the 2c / 98c weekend floor is for strikes with a fair.
3. **Sizes:**
   - The default preset multiplies only sides costing <= 5c: <= 2c x10, <= 5c x5. 0 fills at 1-2c in the first ~28 h of the 2028 wave; the pick-offs sat at 12-80c.
   - Mid-price tiers, `--size-mult`, series tiers and `resize --apply` are Jack's word. Offer them after a clean day (`pickoffs NAME --hours 24`). Jack sized both 11/11 election waves within 6-11 h; when he asks earlier, do it and say how clean the wave has been (fills, $ against, flags).
   - Size-ups on mid-price favorites raise cross-event sweep exposure (11/12: the 6-15c x2.5 made us 39% of a 9.7c level that a sweep took).
   - Never raise a market whose touch is 3c+ off its 6 h usual price; the bot holds it at base anyway.
   - After a restart, no size decisions for ~15 min: reads run low (section 11). After a LONG halt, an hour: the halted bot takes no samples, so every listed side rests base until its usual price rebuilds.
   - A relight starts where the last period ended (the relight carry, Jack 11/23; section 11). That is his standing rule, not a size-up to offer; turning it off for a wave is his word.
4. **Breakers stay on.** `--no-halts` is Jack's word: it removes the sweep breaker, the tape trigger's 100+ pause, toxic halts AND the cross-event group breaker for those series (the wave breaker and the 200+ tape trigger stand in). Dropping `--no-halts` from the args doesn't clear the flag on entries already listed; only `--halts-on` does, and only on LIVE entries: ended entries of the same series keep the series in PVD_NO_HALT_SERIES (11/11: 239 ended entries, cleared by hand under scan.lock). Check the bot's "no halts on N series" line after any halts-on.
5. **Never an uncapped re-anchor** (`--reanchor-step 0` / `--reanchor-jump 0`), and never re-tune by hand to "re-anchor now" on a thin book without checking the 6 h usual price first (the dashboard, or `imm_state.json` `pvd_usual`).
6. **Watch after every change:** `pickoffs NAME` after any size-up or re-tune and in every check-in. A series trip = the series stands down at base; tell Jack.
7. **Judge each fill with the pick-off watch; read "P&L today" as real** (marked without our own orders since 0393404). On wide books (FX / metals) the watch's mark means nothing: mark to the fair.
8. **Switch files are Jack's alone** (section 13).
9. **Turning a wave off leaves its positions riding:** `stop` moves its entries off the list, and the wave unwind (1.2) only works held markets still on the list while UNWIND_ONLY_WAVES exists. To work positions down, keep the markets listed with both sides at 0 (a 0 multiple or a pin 0): the closing order still rests. A stopped market comes back in a LATER program period; only the code blocklist keeps a series off everywhere.
10. **Measure before you promise.** Every projection of a size-up is an upper bound (11/14: "model: enough" held for 45 of 108). Say "measured" or "model", and re-measure after the sizes rest.

### 1.4 Gaps still open (say so when relevant; each is Jack's call to build)

- **Slow walks and long-standing baits get through the re-anchor cap** (~20c an hour after its hold); the off-usual cut carries these.
- **The tune's re-anchor reads Kalshi's touch with our own orders in it.**
- **Real moves at the usual price** are limited only by the size rules.
- **Cheap jumpy books still round-trip, at base size.** The 40% line cuts the size, not the trip. Before it (11/18-11/21) the 2028 primaries made 6 round trips for -$192, NH-MKEL's 6,652 lot -$99.78 of it; since, 3 more, all at 300 lots and all losers: AZ-MKEL 11/21 -$14.10, VA-MKEL 11/22 -$9.00, NM-MKEL 11/24 -$8.70 (each under the $25 alert). 9 of 9 lost; Mark Kelly's state markets were 7 of them. Those books jump between ~3-6c and ~11c with almost no trades in between. Taking the Kelly markets off the wave (offered 11/22) is Jack's call.
- **Whole-order triggers miss partial fills** (sweep breaker, bait stop).
- **No wave-level loss stop, and no event cap on listed events** (`IMM_PVD_EVENT_CAP` 10M).
- **Some guards fail open for one run:** a failed positions read lifts the twin block; a pinned market whose touch read misses loses its side cap.
- **A live fair can still be late:** the bot reprices every 15 s and requotes in ~1.5-2.5 min, so a jump inside that can fill before the limits move; a source that stops stands its series aside (USD/MXN went dark twice 11/14-15 on Bitso's wide book). The jump hold, the fair hold pull (all of the underlying at once, 2063782) and the WS fast cancel are the cover.
- **Jump holds cost quoting time:** a hold re-arms on every read while the price stays 1% off its 5-min range, so a slide holds a coin the whole way down. 11/14-15: at least one coin was held 36% of the time (HYPE 30%, ETH 19%, SOL 18%, BTC 8%: one 1% trigger for every coin, and HYPE moves ~1.9x BTC); hours with 20-48 min of holds banked $5-23 against $50-55 clean. A per-coin trigger is Jack's call; measure what the holds avoided first. 12/04: BTC held 6 times 12:21-14:55Z on real 1.05-1.32% 5-min ranges (Kraken 1-min candles), dark 25 of 31 min from 14:35Z, each 5-min hold running 6-10 min (HYPE 29); the orders came back within ~5-13 s at the size they left at -> Jack "raise the jump threshold to 1.5% and go dark for 3min".
- **One-event news risk isn't detected:** e.g. a pending appointment decides a nominee event (KXSENATENOM-TNR-28 waits on Blackburn's appointee: its 12 markets are pinned at 0 on w1111-statenom since 11/14, Jack's "Yes, do 1-5", until she names someone).
- **A sweep's fills can trip a series stand-down hours later:** the pick-off watch's 6 h lookback flags a fill the first time its mark is 5c+ and $25+ against us, so three of the 11/12 sweep's fills crossing the bar as the books drifted pinned ALL of KXSENATENOM at 200 a side (01:30Z 11/13, a series trip), so his tiers stopped reaching the series until he lifted it on 11/14 ("Yes, do 1-5"; the per-market pins stayed). Removing a stand-down is his word.
- **Heightened bait mode is dry; the wave dashboards' marks include our quotes.**
- **Sports ladders outside the NFL have no fair.** The name pattern admits NBA / NHL / MLB / college ladders and escalators at the NFL size with only safe-join between them and the touch: the 10/03 failure mode. NFL single-game members fail closed while no ladders are listed. The sports families have no pick-off watch (`sports.md` section 7).

---

## 2. Detect and size up

```
python wave_detect.py --since <ISO: 30 min before the first new program, or the state's last check> --json <scratch>/detect.json
```

- **What it reads:** every active LIQUIDITY program that started since `--since`, minus markets already on the list or quoted by the bot.
- **Per series:** markets, events, pool $/day, median horizon, days out, listed / quoted counts, median spread, category, title. Horizon = the EARLIER of `close_time` and `expected_expiration_time`.
- **Verdicts, in order:**
  - `LISTED` / `QUOTED`: already handled. LISTED = on the list, or a series of an ENABLED registry wave whose stop cap hasn't passed (pass 7 lists its new periods; a relight after a gap says so in `why`). A wave Jack turned off no longer counts (its series are judged like any other).
  - `MEMBER`: the bot's own family admits it; its gates decide (triage with `imm-quoting-triage`; the sports families: `sports.md` section 2).
  - `FEW`: fewer than 5 events lit. Never listed or alerted.
  - `CHECK`: Jack's call -- a high-info-risk category (Sports, Crypto, Financials, Climate and Weather, Economics), a mention series, an info-risk title (`INFO_RISK`), a known shape settling on a live feed (the bot's own `SCAN_LIVE_SOURCE_KEYWORDS`; Jack 09/24), an after-economic-events ladder no registry wave lists, or blocklisted. A sports `CHECK`: `sports.md` section 4.
  - `SOON`: settles within a day, or no date. Jack's call.
  - `NEAR`: settles in 1-14 days. Quotable as the NEAR group.
  - `NEW`: would be NEAR / FIT, but its category isn't a known shape (`KNOWN_SHAPES`): Jack's call, texted (its tags and any live-feed source in `why`; `dated` says which it would be), never auto-listed.
  - `FIT`: long-dated (>= 14 d), a known shape, and none of the above.
- **Wave bar:** new FIT + NEAR series with 5+ events each total >= 40 markets or >= $1,000/day of pools. Exit 3 = a wave; 4 = only CHECK / SOON / NEW over the bar (tell Jack; list nothing; `wave_alert.py` texts when the NEW shapes alone clear the bar, `new_shape_over_bar`); 0 = nothing. A series triggers once (state file).
- **Batches:** size up EVERY start since the last scan, not just the batch Jack named.
- **The "after economic events" ladders** (`KXGOLDEVENT`, `KXUSDJPYEVENT`, `KXBTCEVENT`, `KX10YRRATEEVENT` ...: "above X one minute after a release") are type B (section 12). Their registry waves relight them (LISTED); a ladder no registry wave lists (yields, a new asset) is CHECK, Jack's word.
- **A big RELIGHT jump** ("programs 6903 -> 10573 (+3670)") is new programs, not relit ones: say what they are by series family and which the wave check already judged (11/13: 3,169 after-economic-events held for Jack, 501 small series the bot's selection picks up itself).
- **If Jack named the series,** take them as the scope (his word overrides FEW / CHECK), but still run the detector and report each verdict.

### 2.1 Upcoming waves: advance notice (pass 11)

Jack 2026-11-14: "market-wave skill should also scan upcoming rewards markets and callout if a wave would be greenlit so i have advanced notice".

```
python wave_detect.py --upcoming [--horizon-hours 72] [--preflight] [--json OUT]   # read-only; --update-state is pass 11's
```

- **What it reads:** Kalshi lists programs before they start (`GET /incentive_programs?status=upcoming`): mostly the next 05:00Z roll plus odd-minute starts, a few up to ~2 weeks out. Per market only its NEXT program counts (the bot's `upcoming_by_market`); markets not open yet are read by ticker.
- **How it judges:** the live check's verdicts, 5+-event rule and wave bar, per START WINDOW (programs starting within 30 min of the window's first start: what one 20-min check sees together), with settle dates measured from the start. A series the live check alerted in the last 30 days never re-triggers, so it doesn't count (the email lists it under ALERTED BEFORE).
- **Calls:** new FIT / NEAR over the bar = WOULD BE GREENLIT (exit 3): at the start, auto mode lists it if `preflight --auto` passes then. Only CHECK / SOON / NEW over the bar = YOUR CALL (exit 4): a NEW shape (KXYTVIEWSHIGH) is TEXTED, with `preflight` run now as if he said yes; the rest email. A RELIGHT over the bar (exit 5): an active registry wave's series whose markets aren't on the list now (the after-economic-events waves' next batch, a weekly election relight) lists at the start by itself (pass 7, on the wave's current args): email with `preflight NAME` run now, texted only when that FAILs. A renewal of markets listed now is not a relight, but a RENEWAL of 100+ markets (`--renewal-min-markets`) is noticed the same way (exit 5): "UPCOMING RENEWAL ... renews N events", email with `preflight NAME` now, texted only on a FAIL (Jack 12/02: "Yes, both", after "why didnt i get email for relight of the upcoming US elections markets?" -- KXRPRESPRIMARY's 255 markets renewing at 05:00Z 12/02, which had no notice).
- **`--preflight`:** `pvd_waves.py preflight --auto` NOW on each newly noticed wave, so a FAIL (shard cash, resting room, scan budget) shows while it can still be fixed. Moving cash is Jack's: give him the command.
- **Pass 11** (relight task, every 15 min) runs it with `--preflight --update-state`, then `wave_alert.py upcoming --send`: TEXT + email when a wave would be greenlit (line 1 "UPCOMING WAVE Sun 12:00 AM ET (in 11 h): N events would be greenlit, M denied", the reasons, preflight now, names) or a NEW shape would be held for him ("UPCOMING, YOUR CALL (new shape) ..."); email only for any other your-call window and for a relight ("UPCOMING RELIGHT ..."; texted when its preflight FAILs). Each series is noticed once per start (`run-logs/pvd-scan/wave_upcoming_state.json`; the live check's state is only read). At the start the 24/7 check still sends its own WAVE alert.
- **On a notice, in a session:** check the preflight line; read each greenlit series' title for info risk (1.3 rule 2) and its events for one-announcement news (section 3); for type B, build the fair; then tell Jack what lists when, on which preset, and at what size: `pvd_waves.py carry NAME` (read-only) shows where each series ended, which is where a relight starts (section 11, the relight carry). Keeping a series off before its start is his word, and there is no per-series skip yet: his "pause overnight" text stops the check, or `pvd_waves.py stop NAME` right after it lists.
- **Not covered:** a program Kalshi creates at its start never shows as upcoming; renewals the bot already quotes read QUOTED (the bot's own admission of upcoming programs is the 6:45 email's table, `imm_upcoming.py`).
- **First read (11/14 18:53Z):** 1,217 upcoming programs, 1,155 markets in 20 windows over 72 h: no wave. KXYTVIEWSHIGH (YouTube highest daily views: 140 markets, 16 events, $1,000/day, 11/15 16:00Z) was the one FIT; since the known-shapes rule it reads NEW: texted, held for Jack, never auto-listed.

## 3. Choose scope (fixed rules, then report)

- **In:** every FIT series with 5+ events. Series Jack named are in whatever their verdict, but report it.
- **In, as the NEAR group** (`--near`): every NEAR series with 5+ events. Dead 120 / live 80 a side (300 on a decided side), the bot's kind cushions (dead 2c, live 5c off the last trade), band 3-97c, no tiers / multipliers / bank-early. Jack: "near series should have the dead/live book distinction, and 120/80 base contracts like in the midterms".
- **Out:** FEW, CHECK, NEW, SOON, MEMBER, QUOTED and LISTED, with the reason and the $/day left out, so Jack can say "add X".
- **Flag anyway:**
  - NEAR entertainment / TV competitions (pre-taped results leak), and anything that settles on a running count published with a lag (the strait weeklies: the shipping family stands them down 2 days before the week ends, 6e9b248; a wave series on a weekly count wants the same stop).
  - Events one announcement decides (an appointee, a withdrawal): search the news before a size-up and offer an event block (section 1.4).
- **Election-family membership:** a series the wave list alone admits is checked for Kalshi's Elections category and enrolled (`allowed_by_wave_list_only`, 11/11; it was what got statenom's long shots quoted before listed markets quoted their own band, 38f07e9 / 0f12693). The side effect: an UNLISTED market of that series can quote under the election rules at x2 once its event has a verified date. Jack 11/11: "No leave it."
- **Name the wave** `w<MMDD>-<theme>`. Same theme and program end as a registry wave: extend that wave (`set NAME series ...`). Bookkeeping waves (registry homes for relit series, e.g. w1111-w28 / w1111-pol) are not new waves: never call them "today's waves".
- **`--since`** = 30 min before the earliest new program start (the tune's `period_start` floor).

## 4. Preflight (the gate)

```
python pvd_waves.py preflight --series A,B --near C --detect <scratch>/detect.json [--auto] [--budget N] [--legacy]
python pvd_waves.py preflight NAME|all [--detect ...] [--auto]       # an existing wave's args too
```

PASS / WARN / FAIL for every guard a wave relies on; exit 1 on any FAIL:

| Check | FAIL when |
|---|---|
| Switch files | HALT exists; UNWIND_ONLY without UNWIND_ONLY_EXCEPT_WAVES; UNWIND_ONLY_WAVES on a bot without the scoped startup line (else INFO: held wave markets unwind, flat stamped ones quote) |
| Bot state | `halted_until` in the future; no "mkts quoted" line in the last 10 min |
| Bot guards, from its latest startup lines | Join wait (penny + 0.1c books, rest memory), off-usual size, sweep breaker, tape trigger, bait stop, company KPIs OFF, close clamp, lone-ref guard on the wave list; a line older than the latest start = WARN |
| Shard-0 cash | Under $1,000 (`PVD_MIN_CASH0`; $5,000 until Jack 2026-11-19: "Waves stop auto-listing under $1,000 free") |
| **Cash on the wave's other shards** (2026-11-14) | The shard its markets trade on (one market a series read for `exchange_index`; metals and crypto are shard 2) under $1,000 (`PVD_MIN_CASH_OTHER`): FAIL in auto, WARN manual. Only Jack moves money; give him `python kalshi_subaccount.py shard N --from 0 --to 2` |
| **Resting-order room** | Under 500 orders left under `IMM_MAX_TOTAL_RESTING` (12,000): FAIL auto / WARN; under 2,000 WARN. At the cap the bot defers EVERY new placement |
| **Resting-order read** | `RESTING_READ_TRUNCATED` since the bot's start (it can't see all its orders and re-places them): FAIL |
| **Placement queue** | INFO: placements deferred last cycle (the 1,500-a-cycle cap; renewals use most of it) |
| **Collateral budget** | WARN when the modelled ladders + reserve pass 90% of `IMM_COLLATERAL_BUDGET` ($3M) or any market is refused for budget |
| **Event ceiling** | WARN at 95% of `IMM_MAX_MARKETS` (1,000 events) |
| **Recent restarts** | WARN within 15 min of a start (reads run low), INFO within 30 |
| **Scan-budget room** | WARN under $5k of listing room (the larger of the wave's own budget against its own listings, and the shared rule) |
| Wave args | `--no-halts` / `--size-mult` / `--series-tier`, tiers above the default (FAIL auto, WARN manual); re-anchor step or jump 0 (always FAIL); a probe-sized 1-9 cap on 90c+ sides (FAIL auto); no twin block (WARN) |
| Scope (with `--detect`) | Not FIT / NEAR, fewer than 5 events, not in the detector output (FAIL auto, WARN manual); company KPI or blocklisted (always FAIL) |
| INFO only | Lone-ref mode (rest of the bot), external marks, net halt, full-earn line, the no-halts series, the daily-loss halt |

`--no-capacity` skips the capacity rows (to read the rest quickly; never to get past a FAIL -- `add --auto` re-checks capacity anyway). `--legacy` adds the hand-written args of the relight task's pass 6. Manual mode: a FAIL means stop and tell Jack what failed and what it would take. A WARN is said in the report. Never touch a switch file to make a wave pass.

## 5. List and tune

```
python pvd_waves.py add <NAME> [--series A,B,C] [--near D,E [--near-dead 120 --near-live 80]] --since <ISO> --preset default [--budget 100000] [--stop-cap ISO] --note "<what lit>"
python pvd_waves.py run --only <NAME> --write
```

Auto mode adds `--auto --detect <file> --budget 50000`.

- **`add`** writes `run-logs/pvd-scan/waves.json`. The relight task's pass 7 then rescans and retunes every enabled wave every 15 min; pass 0 keeps the dashboard up; pass 8 watches pick-offs; pass 9 the dark check; pass 10 the bait watch. **Never edit `run_pvd_scan_waves.cmd` for a registry wave** (passes 1-5 are retired); pass 6's own args change only on Jack's word (section 9).
- **`run --write`**, per group (main = `--series` on the preset, near = `--near`):
  - `pvd_scan.py` lists every market clearing $1.10 by the stop at `scan_size` (200) a side; a market under the bar is re-scored with its <= 5c sides at the group's tier size.
  - **Budget (2026-11-14):** a market is taken while EVERY wave's live scan adds stay within `PVD_SCAN_BUDGET` ($300k) + the wave's `budget`, OR while the wave's OWN live listings stay within its own `budget`. Before this, $691k of other waves' listings blocked new waves completely (the crypto wave listed 0 at +$100k; an auto wave at +$50k would have too). Collateral counts at the LISTING size: tiers make real exposure several times larger.
  - **Relight carry (2026-11-23, Jack: "also on relights -- size based on where those events ended"):** on a wave with a multiples file the scan starts each relit market at its own multiple and a market new to the list at where its series ended last period, and judges the bar at that size (section 11). Its line: `relight carry: N of M taken start where their events ended (x5 n, ...)`.
  - The fair refresh (`fair_cmd`), then `pvd_wave_tune.py` applies the args.
  - `datefix` adds `event_start_overrides.json` rows for DDMONYY tickers the bot misreads (section 12).
- **Pass lock (2026-11-14):** `run --write` holds `run-logs/pvd-scan/wave_pass_NAME.lock` from reading a wave's args through its tune. `setarg` / `set` / `stop` wait for it (up to 15 min), the pick-off pins (10) and darkcheck's re-tune (5) too, and then write on a fresh registry read; the task's pass skips a wave another pass holds; `run --only NAME` waits (`--wait-lock SECS`). Before it, a pass that started before a setarg wrote the old sizes back (FX 04:02Z 11/14).
- **Read the output:** the scan's `taking N by ROI ... new at risk $X ... over budget M` line and its "this wave's own $X of its $Y (N taken on its own budget)"; any `! /markets batch ... failed twice` line; the tune's `WROTE` line.
- **Preset `default`** (every value is printed in the report):

| Setting | Value | Why |
|---|---|---|
| Listing size | 200 a side | Bank $1.30 early; the scan's $/day is optimistic |
| Band | 1-99c | All prices quotable (a listed market quotes its own band: 38f07e9 + 0f12693) |
| Limits | Follow the book: touch +-3c every run, cushion 0, CAPPED: <= 5c a run toward the taker, held a run after a 10c+ jump or an empty side | Static limits went stale in minutes; uncapped, they followed the baits |
| `--flip-through` | On | After a fill, the reducing side rests size + position |
| Bank early | 200 until $1.30 banked; 300 where 200 won't bank 6 h before the stop; no drop; hold the max | Kalshi pays a period only from $1 |
| Cheap tiers | <= 2c x10, <= 5c x5 (nothing above 5c) | Cash-cheap sides; mid-price tiers fed the 11/07 pick-offs |
| Side cap | none (Jack 11/08: "dont preset that") | `--side-cap ALL:90:0` stays a lever |
| Twin block | 200 | A D/R pair's same-bet leg rests nothing once one leg holds 200+ |
| Breakers | ON | Sweep breaker, tape trigger, toxic halts, bait stop |

- **Preset `near`:** flip-through, the capped re-anchor, twin block 200; no side cap, tiers or multipliers.
- **Preset `2028`** (Jack's word only; `add --auto` refuses it): the 11/07 state (tiers to x45, `--size-mult 1.5`, `--no-halts`). Its premise was disproved by the House-night baits.

## 6. Dashboard

```
python pvd_waves.py dash <NAME>          # starts it detached on the wave's port (8775+), filtered to its series
```

- **URL:** `http://127.0.0.1:<port>/`; the first poll takes a few minutes; `/data` is the JSON the tune's bank step and `pace` read (loopback needs no key).
- **What it shows (11/18 additions, Jack: "clearly show this data for the latest relit wave", "build into the dash how many markets are one sided vs two sided"):**
  - **Latest relight** tile row on top (4d59e4a): the markets on the program periods RUNNING NOW (every period with a market before its stop; once all have ended, the newest), each from its own period's start -- rewards banked this period (+ projected by the stop), trading P&L / fills / cash held on its fills since, rate, quoting (how many we quote on both sides vs one), resting exposure, pacing vs $1.20 (`PVD_WATCH_LATEST_TARGET`) and $1. The page's own tiles below ("Whole wave, every period since go-live") mix every earlier period's rewards, fills and positions (11/18: "$2,774 so far" ran from 11/13; its 2 fills were 11/15-11/17 events). Until d6b19ea it took only the NEWEST period: 11/19 17:01Z 439 new FX strikes (January events) listed on a period of their own, and the row dropped the 336 still running since the 11/18 relight to read $0.02 (Jack: "the P&L looks broken").
  - **This relight / Whole wave toggle** (11/24, Jack on the FX relight: "Yes, filter it"; uncommitted): above By series. It filters By series, Markets and Recent fills to the Latest relight block's markets, and that is the default. "Whole wave" shows every period. The choice is remembered per browser. Filtered, By series sums each market's trading and rewards since go-live (new relit tickers: the same as this period). Recent fills are the wave's last 40, filtered. **Quotes, rewards, fills and cash by price** has its own copy of the toggle (the same setting; 11/25, Jack on :8778: "need to see 'Quotes, rewards, fills and cash by price' section for just the relight"; uncommitted): its relight view is `latest.by_price` in /data, counted like the Latest relight block -- the relight's markets only, quotes now, rewards banked this period, fills since each market's period start and the position those fills left. A position carried in from an earlier period (the unwinding markets) shows only under Whole wave. The tiles, pacing, kinds and sources stay whole-wave or latest as labelled. The page is in `imm_pvd_watch.py`: a dashboard picks it up when it restarts (:8782 restarted 11/24 ~21:28Z without the by-price view; :8778 11/25 ~12:47Z with it; the other wave pages still show the old one).
  - **Trading P&L** (d6b19ea): FIFO on the bot's fills. A decided market is realized at what it paid (the bot's settlement rule: yes 100 / no 0, a finalized scalar's value, a void at cost) and leaves cash held. Open positions are at Kalshi's LAST TRADE, as Kalshi values the account (Jack 11/09 for the IMM dashboard: "conform to last-traded"), even outside the book: T16150's 825 at 17c read -$107.25 at a 4c print on a 7 x 15 book (the bot marks it 11c, -$49.50). Shown both, Jack: "Keep last trade" (11/19); don't re-offer the mid. With no last trade in the read, the bot's `halt_mark_cents` on the touch (mid under 50c wide, else the exit price, else cost); the plain mid of a 17 x 80 book once showed +$259.87 for one read (11/19 11:53Z, restated in the :8782 history).
  - **Pacing this period** ($1.30 with 6 h spare ... under $0.75) and **One side or both** (06421a0): active markets by the sides WE rest (both / bid only / ask only / not quoting), each by $1.20+ / $1-1.20 / under $1. "Scoring both sides" elsewhere means the book's qualifying sides, not ours.
  - **Fills and cash by price band:** by COST per contract (a bid its price, an ask 100 - its price), so a 95c ask is a 5c side; nothing over 50c is normal on a walled ladder (every side we rest is the cheap side of its strike, and the fair keeps the expensive side out).
  - **Shares are the 15-min mean** of the bot's cycle rows since 5265a34 (one cycle swings 0 <-> 9%: at 22:42Z 11/18, 40 of 112 "under $1" were one-cycle dips). `pace` is still the tool for sizing decisions (section 11). Its open P&L marks with our quotes in the book: use `pickoffs`.
- **A wave can reuse a fixed page:** the crypto wave uses `imm_crypto_event_watch.py` on :8783 (a fixed keepalive entry; the registry loop skips a port already served). Give the registry wave that port so bank-early reads its `/data`.
- **Phone:** home Wi-Fi at `http://<the PC's LAN IP>:<port>/?k=<token>` (the IP is in memory `market-wave-playbook`) (the key in `run-logs\pvd-scan\dash_token.txt`; never commit it), or Wave Pocket (skill `wave-pocket`, on request only). Name a new wave there "Today #N · theme". The 2028 (:8773) and political (:8771) "Since 11/06" dashboards were retired 11/14 (their markets are registry waves); the one left (:8774, the 11/04 books + other listings) overlaps newer waves, so never add it to a new wave's total. The page holds 256 KB: its builder trims the older tabs first.
- **Restarting a dashboard:** never run `pvd_watch_keepalive.ps1` from a tool shell (its children hang the call); use `pvd_waves.py dash` or `Start-ScheduledTask "KL pvd-scan waves"`.

## 7. Verify the bot is quoting (the exchange is the truth)

1. **Reload:** the bot log (`run-logs/incentive-mm/incentive-mm-<its start date>.log`: read the newest) shows `post-vote dead books: N market(s) ... (k changed)` within 1-3 min.
2. **Selection:** at the next universe refresh (<= 10 min), `selection_events_<UTC date>.jsonl` has the tickers `selected`. Listed is not selected: the bot's screens still apply (cutoffs, payout floor, hopeless, event top-N, budget).
3. **Orders:** `placed / amended <ticker> BID|ASK -> Nx @ Pc` lines (faster than the cycle log, which lands in batches).
4. **Counts and reasons:** `pvd_waves.py whydark NAME` (read-only, ~15 s): two-sided / one-sided / dark on Kalshi, and for every side not resting the first reason that holds -- on purpose (wave off, paused, sized 0, a 0 multiple, a pin 0), closed on Kalshi, held (only the closing side rests), a breaker hold, the bot's selection decision, a bot guard, the bot log's per-side lines (crypto stand-aside, lone-ref, pvd guard limits), the book past the side's limit (fair clamp or the capped re-anchor), wanted but queued, sized 0 by the bot. A dark side is safer than a side chasing a bait: check the touch and the 6 h usual BEFORE re-running a tune.
5. **What can bind right after a big listing** (preflight shows the numbers):
   - **The placement queue:** at most 1,500 placements a cycle (`IMM_MAX_PLACEMENTS_PER_CYCLE`, e403df0), and renewals (each order every ~25 min) use most of it at ~9,000 resting. Dark sides go first (60c237d); a deferred same-price size-up keeps its old order resting (53c816d). A 2,000-market listing takes several cycles.
   - **The resting-order cap** 12,000 (`IMM_MAX_TOTAL_RESTING`) and the bot's own-orders read (1,000 a page, 40,000; 757614b). Keep the read far above the cap: at 40 x 200 under a 12,000 cap the bot re-placed 3,462 sides it couldn't see.
   - **The collateral budget** $3M (`IMM_COLLATERAL_BUDGET`, ea5e796): it charges every SELECTED market a standard ladder whatever its list size, and selected markets stay selected, so turning list markets off frees nothing. At $1M on 11/14 it refused 150 other markets.
   - **The event ceiling** (`IMM_MAX_MARKETS`, 1,000 events) and event top-N families.
   - **Restarts:** each one re-queues the book; other sessions' deploys made 8 in one night (11/14). Reads within ~15 min run low.
   - A position at its side size (that side goes dark until it unwinds).
6. **First pick-off check:** `pvd_waves.py pickoffs <NAME> --hours 1`.
7. **Expect competition:** every wave's rate fell after the first hours as other makers found the pools -- statenom ~$4.4k -> ~$0.75k/day in 26 h (long-shot bids pushed 1c -> 3-6c by makers resting 7,499 @ 3.1c, 129,765 @ 2.8c); elec2028 $761 -> $452; FX $3.5k -> $2.5k (others added ~25M contracts, ~5 for each of ours); crypto makers moved their walls in around the fair. Report the first-hour rate as a ceiling and re-read at +2 h and +6 h.

## 8. Report and ask

```
python pvd_waves.py report <NAME> --detect <scratch>/detect.json --out <scratch>/report.md [--email [--test]]
python pvd_waves.py pace <NAME>               # the under-$1 numbers
```

The report carries the preflight table, the pick-offs since go-live and the "Every parameter" table. `--email` sends it through the bot's alert mailer.

Then answer Jack with:

1. **What lit:** programs, series, markets, pools, settle dates, the program end; the wave type (0.1).
2. **What's in** (FIT on the preset, NEAR on the midterm treatment) **and what's out with the reason** (FEW / CHECK / SOON / MEMBER), plus the $/day left out.
3. **Guards:** preflight PASS / WARN (capacity and shard rows included), and anything in section 1.4 that applies.
4. **Numbers:**
   - Listed / quoting / two-sided (`whydark`), and why the rest isn't.
   - Est $/day: the bot's estimate, labelled a ceiling (competition, section 7). From `pace`: how many project $1+, and the under-$1 count by the multiple each needs.
   - $ if every resting order filled; positions; pick-offs so far.
   - Cash on every shard the wave trades on (fills lock it until settlement).
5. **Every parameter, as a table** (Jack 11/08: "make sure to provide a table of the presets of all the parameters to tune, be thorough"). Put the report's "Every parameter" table itself in the answer: scope and listing; every tune lever of each group, set or not, its `setarg` command and who decides; the bot's guards from its startup lines; halts and switches. Values in cash terms and multiples of the base ("2c sides rest 10x the 200").
6. **Assumptions:** who knows first; the outcome date and cash lock-up; the scan's optimism (11/04 ~2x, 11/06 ~2.7x); competition; weak per-contract scaling of cheap sides.
7. **The tune menu, then "Want to tune any of these?"**
   - Type B with a live fair: what the $1-floor protocol did (pre-approved, section 11). Any other wave pacing under $1: the protocol as option 1, with `pace`'s numbers.
   - Size: tiers by cost bucket / `--size-mult`, gated by a clean day.
   - Breakers: `--no-halts`. Cash: the side-cap level. Scope: add a CHECK / FEW series, move NEAR to main, stop a market. Band and limits.

In auto mode, email the same report (wave_alert attaches it) and don't wait for an answer.

## 9. Watch: pick-offs, stand-downs, "am I getting baited?"

```
python pvd_waves.py pickoffs [NAME|all] [--hours 6] [--min-c 5] [--min-usd 25] [--series-trip 3] [--act] [--update-state] [--json OUT]
python wave_alert.py pickoff --pickoffs run-logs/pvd-scan/pickoffs_last.json [--send]
```

- **What it reads:** every fill on a wave market in the window; only fills that OPENED or ADDED to a position count.
- **Mark:** each market's Kalshi book with OUR resting orders taken out (our orders prop up thin mids). On wide books with a fair (FX / metals) that mark is meaningless: judge against the fair.
- **Flags:** 5c+ and $25+ against us = flagged; 3+ flagged markets in a series = a series trip; exit 3 = something new.
- **Round trips** (Jack 11/20: "Yes, add it"; `--rt-hours 24 --rt-usd 25`, `--rt-usd 0` or `PVD_RT_USD=0` = off): the mark above judges only the ADDING fill, so a market that keeps buying and selling back lower never flags -- KXDPRESPRIMARY-28AZ-MKEL lost ~$79 in four trips 11/19-11/20 on adds of 4.6c / ~$9 against us. A wave market whose positions opened AND closed again inside 24 h net -$25 or worse alerts (text + email, the `r1.` lines): each closing fill matched to the newest open lot (LIFO) at our fill prices, before fees; a lot held from before the window never counts (closing old inventory at a loss is an unwind, not a round trip). Again only after another $25 or a day. Alert only: turning it off (`--pin TICKER:0`) is Jack's word. Backtest 11/14-11/20 at the 15-min cadence: one alert, AZ Kelly 11/19 05:45Z (-$60, bought 750 @12, sold @5.2).
- **`--act`:** pins a flagged REGISTRY-wave market at the wave's base (`--pin TICKER:200`: no tiers, multipliers or bank step), a tripped series with `--pin-series SERIES:200`, on a fresh registry read under the wave's pass lock, and re-tunes now. It never sells a position. Jack's precedent: "too active, scale it down to base contract sizes". Markets outside the registry (pass 6: the 11/04 post-vote books and other listings) are only reported: their stand-down is a `--pin` on pass 6's line in `run_pvd_scan_waves.cmd`, Jack's word -- edit the line, grep it back (the Edit tool can drop a trailing space: "70:2.25--bank-size" broke a pass once), then run that pass by hand with `--write`.
- **Where it runs:** pass 8, every 15 min, 24/7, then `wave_alert.py pickoff --send` on exit 3 (text at $25+ new -- Jack 11/20 "lower pick-off watch alert size to $25", was $100 -- a series trip or a stand-down; email otherwise).
- **Late alerts are not delays:** the 6 h lookback alerts a fill the first time its mark crosses the bar, so a fill from hours earlier alerts when the book drifts (11/12: sweep fills from 3:08 PM alerted at 5:31 and 7:02 PM). Each line now carries the fill time ("filled 3:08 PM ET (4h 22m ago)"). A series trip can come the same way (section 1.4).
- **"Am I getting baited?"** Read the public tape (`/markets/trades` by ticker, +-2 h) before anything else:
  - Whole levels taken from every maker across many events, a market every 20-60 s = a SWEEP (11/12). The group breaker is the guard; marks drift for hours after.
  - A better price flashed and pulled, then a taker of exactly our size takes our whole rung = BAIT (the LoL / Paris recipe). The bait stop, join wait and lone-ref guard are the guards.
  - A thin cheap book that jumps with no trades in between, our bid following it up, a seller filling us up there, then the book falling back and our close selling lower = a PUMP ROUND TRIP. KXDPRESPRIMARY-28NH-MKEL 11/21: a ~8k buy at 3.3c (06:46Z) took the book from 3x4 to 7x8; our bid walked 3 -> 4 -> 5c at 7,692; at 06:55:40Z a seller hit the 7.5 / 5.2 / 5.1c bids and 6,652.05 of ours at 5c; the book was 3x4 again, and at 06:58:14Z a buyer took exactly 6,652 off our 3.5c unwind (-$99.78; the round-trip alert went at 07:03Z). The 40% off-usual line (1.2) now holds such a bid at base; the round-trip alert reports what is left (1.4).
  - A FLASH on a fair-gated ladder strike (FX / metals / crypto / S&P) that reads "the join wait kept us out each time" is other makers re-pricing around the fair, not bait: 11/21 17:18Z - 11/22 05:02Z, 36 emails and 95 flashes on the S&P strikes, 0 fills all period (11/14: 25 emails on FX / metals).
  - Both parties' favorites hit at once = a liquidation or a fade of favorites, not news.
  - Then check the news for the one event that moved (e.g. an appointment pending).
- **Undo one stand-down:** `pvd_waves.py setarg NAME pin TICKER:200 --unset` (with a value, only that pin). Jack's word.
- **Stronger stand-downs** (Jack's word): `--side-cap SERIES:1:0` (every side off; only closing orders rest), `--pause-at SERIES:C`, `pvd_waves.py stop NAME` (disable + live entries to "stopped"; positions ride, unworked: rule 9).

## 10. Tuning a live wave (after Jack answers)

**Every change goes through the registry, so it persists and relights inherit it:**

```
python pvd_waves.py setarg <NAME> cheap-tiers 2:10,5:5,15:2        # replace a flag
python pvd_waves.py setarg <NAME> pin-series KXFOO:300             # repeatable flags add
python pvd_waves.py setarg <NAME> pin KXFOO-X:200 --unset          # remove one value (no value = all)
python pvd_waves.py setarg <NAME> no-halts                         # a switch (Jack's yes); halts-on reverses it on live entries
python pvd_waves.py setarg <NAME> side-cap ALL:90:0 --group near   # the NEAR group's own args
python pvd_waves.py set <NAME> near KXA,KXB | scan_size 300 | budget 150000 | enabled false
python pvd_waves.py run --only <NAME> --write                      # apply now (waits for a running pass)
```

**Jack's size commands, read this way** (11/11-11/12, statenom and elec2028):
- Cost = what one filled contract ties up: the bid's price, or 100 - the ask's. "<= 15c" covers bids at 15c or under AND asks at 85c or over; say so, and offer to leave the asks out.
- "Nx on <= Yc" multiplies the CURRENT tier of every side in that range ("1.5x everything <= 15c": 2:10,5:5 -> 2:15,5:7.5,15:1.5).
- "A-Bc" = above the A tier through B ("5-30c" leaves the <= 5c tier alone, the 11/07 "5 to 15" convention).
- "Instead of" replaces the last step ("Actually 2x instead of 1.5x" re-bases from before the 1.5x).
- A neighbouring range stays as it is unless he says: ask ("Should I double the <= 2c too?" -> "Yes, double them").
- "Nx" alone is an absolute multiple: check the current size first.

**Every size-up reply gives:** the tier spec before -> after; sides changed; cash if every changed side filled, before -> after; how many rest the new size now vs held at base by the off-usual guard (they step up as the 6 h usual catches up, often overnight); when the rest lands (a step of ~25% or less sits at the edge of the 20% amend tolerance, `IMM_ATREF_COUNT_TOL`: resting orders keep the old size until their next re-placement, ~20-25 min); fills and flags since; and the undo command.

**Check every change:**
1. Snapshot the list before (the scratchpad).
2. Diff after, against the expected multiple per side.
3. Confirm the bot's reload line ("N changed") and its `mkts quoted / resting / amend / cancel / place` lines.
4. Big re-sizes hit the per-cycle amend and placement caps: resting dips for minutes; the dashboard rate lags a re-size ~25 min.
5. `pickoffs NAME --hours 2` 30-60 min later.

**Off means both side sizes 0.** The bot reads `"size": 0` alone as its default size (PVD_SIZE, 40 a side): the 341 FX markets "turned off" that way kept 40-80 a side until the tune wrote `bid_size`/`ask_size` 0 (fixed 11/14: a 0 pin or a 0 multiple now writes both). A listed crypto strike goes off like any other: a 0 multiple keeps it listed at 0 a side (how `floor_auto` stops it). Moving its entry to "stopped" instead UNLISTS it, and an unlisted strike falls back to the family's own quoting: to keep one off for good, `crypto_event_stop.json` too (e4dd1f4, by hand; it covers strikes the wave never listed).

**A decided side** (last trade >= 90 / <= 10) ignores the band AND the limits: to stop such a market, `--pause-at SERIES:0` plus `--side-cap SERIES:0:0` (KXJEFFRIESFIRST 11/11). Keep it listed: delisted, its family could quote it.

### Levers (`pvd_wave_tune.py --help` lists every flag)

| Lever | Flag | Notes |
|---|---|---|
| Bank early | `--bank-size 200 --bank-max 300 --bank-by-hrs 6 --bank-usd 1.30 --bank-url <dash>/data --no-drop --hold-max [--base-size N]` | Needs the wave dashboard; sizes only ratchet UP within a period; the bank step waits 25 min after a re-size. Short windows: bank big early and KEEP it: `--base-size` = the bank size (crypto 1,500 / 1,500 since Jack 11/14 "Yes, keep 1,500"). A retune of the bank args must keep `--no-drop` or that base: dropping 1,500 -> 300 after $1.30 cut each strike's share ~85-95% (crypto ~$1.4k -> ~$0.6k/day, 11/14 14-18Z) |
| $ cap | `--cap-usd 1000 [--cap-usd-release 1.10]` (on every enabled wave since Jack 12/02: "If any market quoting more than $500 worth of contracts and pacing above early bank payout threshold, move it down to $500"; raised to $1,000 at 13:50Z the same day, Jack: "Yes, $1,000", after the comparison below) | LAST step. A market whose dashboard row paces at `--bank-usd` or more (the bot's own estimate) and that RESTS more than $X on Kalshi now (every resting order, all shards: a bid's YES price x count, an ask's NO price x count; the contracts closing a held position left out) has its LISTED sizes cut to $X by the touch (a bid's price x its size + an ask's 100 - price x its size; a side at 0 is not counted), both sides in proportion. The listing alone is not the test: the bot often rests far less than it lists (12/02: KXRPRESPRIMARY-28IN-TCAR 39,375 listed, 750 resting; 97 markets were cut by the listing alone 04:37-06:31Z, then undone). It holds for the period: the entry's `usd_cap` keeps the sizes from before the cut, they come back at the start of each run, every step works on them, and the cut is made again at that run's touch. Released (its sizes back) when the market paces under `--cap-usd-release` 30+ min after the cut, and judged afresh `--cap-usd-recut-min` (60) min after the release: cut again when it qualifies as a new cut does, as often as it flips (Jack 12/02: "yes recut, 1 hour after their release, and allow it to flip back and forth"; until then a release held for the period, and at 14:25Z 151 released markets rested $356k over $1,000). Dashboard down: no new cuts, the old ones stand. A position's closing order rides on top. Off: `pvd_waves.py setarg NAME cap-usd --unset` (cuts undone on the next run). A cut on a wall book costs MORE than in proportion (FX 11/19: a 4x cut lost ~10x the share), so measure the pace before and after the cut, don't model it. 12/02 measured: the $500 cut kept x0.55 of the rate for x0.47 of the resting $ (240 markets, 04:26 vs 11:55Z). Cash binds (12/02: $9k free of $1.04M resting; every shard-cash-fit order an election bid), so the cash a cut frees goes to the wave's OTHER bids: the capped markets earned $0.58/day per $1k resting, the giant 3-7c bids that took the cash $0.15. Modelled vs $500: $750 +$19-26/day, $1,000 +$26-38/day, off +$44-62/day; $1,000 kept as the per-market sweep limit. Before changing the level, compare the yields again. PER MARKET (12/04): `--cap-usd-file F` ({TICKER or SERIES: $X}, re-read each run) gives a market its own level (w1111-elec2028: 32 D primaries at $1,500, Jack "Yes, size up the 32"); `--cap-usd-file-hard` cuts every market in that file to its $ by the LISTING on every run, at any pace, whatever it rests, never released (Jack "Yes, list at $1.5k"). Why the hard cap: a RELEASED giant listing $4-15k pushed its candidate over the bot's $75k name bid cap, which keeps the best reward per $ and so rested NOTHING on it; the paced cap tests what RESTS, so it never cut it back (DC/MT/SD-PBUT, DE-ABES 14:09Z; Buttigieg and Beshear clear of the name cap at 14:23Z). Check `name bid cap` log lines when a released giant rests 0. STEP UP (`--cap-usd-step 500 --cap-usd-step-max 2500`, Jack 12/04 "can go up to $2.5k if needed"): a market in the hard file pacing under $1.00 (bot estimate) while resting half its level, 30+ min after its level was set (the clock restarts when its file $ changes, the run it goes on the file included: a market held since a $1k cut must not step on a pace measured at $1k), steps up $500 from what it lists now (sized UP if it listed under its cap), to $2,500 at most; held if its name's resting bids + the step pass $95k (the bot's name bid cap is $100k since 12/04, Jack "increase from $75k to $100k"; the room key is the ticker's series + last part, so a KXPRESSTATE ...-R market counts every -R bid); level `lvl` carries into the next period; only goes up; `setarg NAME cap-usd-step --unset` drops the levels. A just-relisted market reads low for ~15 min (the dash's rate is a 15-min mean): 12/04 DC-PBUT read $0.71 at 14:31Z, $1.38 at 14:42Z. FLIP -> STEP (12/04, Jack "Yes, all three"): with `--cap-usd-step` on, a PACED cut (not on the file) pacing under `--cap-usd-release` ($1.10) 30+ min after its cut or last step steps its level +$500 (to `--cap-usd-step-max`), still cut, instead of being released to full size; released (the old flip) only at the max, 30+ min there; the level (`lvl`) holds for the period and through a release, so a re-cut starts at it; never sized past its own listing; a step needs it resting half its level and holds on the name room. Why: at 17:02Z 29 of the 2028 wave's and all 37 of crypto's under-$1 markets were flipping every ~2 h between full size ($1.30+) and the $1k cut ($0.64-0.98), and the dashboard caught them at the cut. The same day: the 49 (29 flippers + 20 resting ~$900 at $0.75-1) went on the 2028 file at $1,500, and crypto got its own file at the SERIES level (`cap_usd_w1114-cryptoev.json`, 4 series at $1,500, hard + step) so each relight's new strikes are covered. Measured before: the morning's 42 flippers on the file paced $1.00-1.31 (none under $1), the 13 -> 9 over $1. OWN-SIZE STEP (12/04, Jack "Yes, extend it"): `--cap-usd-step-own 0.75 --cap-usd-step-own-skip KXRPRESPRIMARY` (w1111-elec2028): a market NEITHER cap holds (not on the file, not cut this period), quoting to earn (as the pace-off reads it), pacing from $0.75 to under $1.00 at its OWN size starts a clock (`usd_cap` `own`); 30+ min later, still in that band and resting half what it lists, its level steps +$500 from what it lists now (to `--cap-usd-step-max`), and it is listed AT its level (sized up; cut to it if the touch moves its own size above it); the name room holds a step as above; only up, for the period; a new period starts it at its own size; pacing $1+ before its first step drops the clock (the paced cap judges it as before). Under $0.75 it stays the pace-off's (5 of 205 recovered); R primaries are skipped (14 of 15 at $0.75-1 reach $1 alone). The pace-off judges it as any market, except in the 30 min after a step. Off: `setarg NAME cap-usd-step-own --unset` or PVD_CAP_STEP_OWN=0 (steps undone on the next run). Why: at 19:12Z 6 of the 2028 wave's 30 under-$1 markets had never been cut (listing ~$1k at their own size), so neither step reached them. Dry run 19:30Z: 4 on the clock (SC-RCOO $45, IL-KHAR $496, MT-WMOO $1,249, MI-MKEL $1,260), all 4 step 30 min on; the 12 pacing under $0.75 (11 bids resting $141-350 at $0.14-0.37, AK-MKEL $871 at $0.67) are left to the pace-off. TAKEOVER + R PRIMARIES + PRESIDENTIAL WAVES (12/05, Jack "Yes but also for republican primaries and any presidential election waves too"): a PACED cut whose level no longer binds (its own listing by the touch at or under its level -- the record's `why` says "nothing to cut") pacing $0.75 to under $1.00 is handed to the own-size step on a FRESH 30-min clock (`usd_cap` `own` + `paced`, the cut's record); it then steps +$500 from its own listing, sized past it, like any own-size market. The cut record comes back if the clock is dropped ($1+ before a step, the step off, the series out of scope). Why: 12/05 03:35Z, 7 D primaries cut to $1k and stepped to $1.5-2k sat at their own $1.2-1.5k pacing $0.93-0.99 -- the flip -> step never sizes past a market's own listing and the own-size step skipped any cut record. The R-primary skip was dropped the same day (Jack's word over the 14-of-15 replay). `--cap-usd-step-own-only SERIES,...` limits the step to those series: w1111-w28 has it on its 11 presidential series only (its dashboard 8779 is off by dash_off.txt, so it is inert until that page runs again). DEFAULT for any future presidential election wave: `--cap-usd-step 500 --cap-usd-step-max 2500 --cap-usd-step-own 0.75` (with `--cap-usd`), and `--cap-usd-step-own-only` on a mixed wave. Sandbox replay 11:07Z: 6 taken over + OK/MA-TMAS on new clocks; 31 min on, all 8 step (e.g. RI-WMOO $1,323 -> $1,823), 0 held by the name room. |
| Pace off under $0.75 | `--pace-off 0.75 [--pace-off-after-h 19 --pace-off-reads 2 --pace-off-gap-min 10]` (w1111-elec2028 since 12/03 00:41Z, Jack: "Standing rule" -- his 11/27 "measure again, if <.75 then turn off" made automatic) | Nothing else stops a wave market pacing under $1: the bot exempts wave-listed markets from its payout floor and hopeless exit, the floor check (`floor_auto`) runs only on FX, and the scan re-judges only at the relight. A market quoting to earn (its dashboard row this period: active, an order resting, not unwinding, the bot's own estimate) pacing under $X on 2 reads 10+ min apart, 19+ h after its period started (or it was listed, if later), rests 0 a side for the rest of the period (a held position's close still rests). Its sizes are kept in the entry's `pace_off` and come back at the start of each run; the off is made again LAST, after the $ cap; the relight's new period drops it, so the market starts its next period at its own size. Dashboard down: no new reads, offs stand. A pinned market is left alone. Off: `pvd_waves.py setarg NAME pace-off --unset` or PVD_PACE_OFF=0 (offs undone on the next run). Why: replay of 5 weekly periods (the bot's hourly estimate, a model): 5 of 205 markets under $0.75 at hour 19 finished over $1; R primaries at $0.75-1 at hour 19 reached $1 alone 14 of 15 (so don't size those up). A size-up rarely rescues an under-$0.75 market: the 11/27 x2 on D bids raised share only x1.45. NOT JUDGED while the $ cap holds it (12/04, Jack "Yes, all three"): a live paced cut, a hard market with steps left, or a market released in the last 30 min, or in the 30 min after the own-size step sized it up, since its pace is the cut's (12/04 17:02Z: VT-RWAR read $0.73 at its $1k cut while averaging $1.12 for the week; two such reads from hour 19 would have turned it off for the week). The summary says `N under the line not judged while the $ cap holds them` (only markets that would otherwise have been judged count; until 12/04 19:45Z it counted every market the cap held, 509) |
| Cost-per-contract tiers | `--cheap-tiers C:X,...` | First fit wins. Above 5c: Jack's word |
| Series tiers | `--series-tier SERIES:bid\|ask:C:X` | Checked first; REPLACES the general tiers below its first bound. Jack's word |
| Cost multiple | `--cost-mult SERIES:bid\|ask:C:M` (repeatable) | While that side's touch costs <= C c, it rests as if its market's own multiple were M (x M / its multiple on its tier; never lower); back to its own size once the touch leaves C. Price-bound, unlike a per-market multiple, which keeps the size at every price. Jack 11/26, after Kalshi's Thursday pause dropped the 2028 R-primary long shots to a ~1.1M-contract 1c wall: "5x only on 1c though" = `KXRPRESPRIMARY:bid:1:5` on w1111-elec2028 (29 bids at 1c -> ~21,350 each). Many books had a bid at 1.2-1.9c (0.1c ticks under 10c), past 1c, so then "Yes, up to 2c" = `KXRPRESPRIMARY:bid:2:5` (48 bids, $6.4k if every added contract filled). `PVD_COST_MULT=0` = off. Jack's word |
| Scale everything | `--size-mult X` | Once per entry. Jack's word |
| Per-market multiples | `--size-mult-file PATH` | `{ticker: X}`, x the size like `--size-mult`; X = 0 is OFF (both sides 0, sizes kept in `pre_off` and restored when lifted). Written by `resize` (section 11), the scan's size-up to the bar, and the relight carry |
| Relight carry | `pvd_waves.py set NAME relight_carry on\|off` (registry, not a tune flag); `PVD_SCAN_CARRY=0` stops it on every wave | On by default wherever the wave has a multiples file (Jack 11/23). A new period starts where the last ended: section 11. Off = a relight starts at x1 again (relit markets still keep their own multiple at the tune, but are judged for listing at 1-2x). Read-only preview: `pvd_waves.py carry NAME` |
| Pin | `--pin TICKER:N[:flat]`, `--pin-series SERIES:N[:flat]` | Flat N a side, no tiers or multipliers; the side cap still applies |
| Cash cap per side | `--side-cap ALL\|SERIES:C:N` | A side tying up >= C c rests N; N = 0 off (only a closing order) |
| Twin block | `--twin-block 200` | Multi-candidate events are not twins |
| Market pause | `--pause-at SERIES:C` | At C c+ (bid or last) a market quotes nothing, or only its unwinding side; resumes under C-2 |
| Breakers | `--no-halts` / `--halts-on` | Jack's word, both ways |
| Limits | `--follow-book --reanchor 3 --reanchor-step 5 --reanchor-jump 10 --cushion 0`, `--room`, `--price-min/max` | Never 0 on step / jump |
| Fair limits | `--fair-file PATH [--fair-margin 3 --fair-vol-err 0.25 --fair-floor 2]` | Bid <= fair - margin, ask >= fair + margin (margin = base + vol-error term); no fair / stale = floor sides only (the bot's live fair, when on, stands such a strike aside entirely). Put the margin in the fair file's "margin" so a pass started earlier can't revert it. Registry `fair_cmd` refreshes it before each tune |

### Measured (use for advice; details in `history.md`)

- **Per contract, cheap sides scale weakly:** Kalshi scores a side within its 1,000-contract window from the best price. 2028 elasticity of rewards to contracts 0.06-0.09 on <= 2c raises, ~0.3 on 2-70c; contracts 15x -> $ at risk 2.7x -> est $/day 1.5x.
- **Per dollar:** ~$4-7/day per extra $1k at risk on the 2028 wave; 90c+ sides were the worst.
- **The what-if** `pvd_marginal.py` (~12 min): raises realized 55-75% of its prediction. **The size model** (s' = r s / (1 + (r - 1) s), 65% counted) held for 45 of 108 crypto pins: still an upper bound.
- **Other makers answer:** ~5 contracts for each of ours on FX within 2 h of a size-up; the share it bought fell back.
- **Near-term markets** (outcome within ~6 months) move on news: pin them at a flat base. **Correlated tails:** a 10x on one candidate's 1-2c bids across 50 states is one bet on a dropout.
- **In-play markets:** once one has banked $1.15+ this period, stop it (11/05: "Stop the 27").

### Symptom -> lever

| Symptom | Check | Lever |
|---|---|---|
| Dark or one-sided after listing | `whydark NAME` | Wait for the queue; re-tune by hand only off a real move |
| One side dark, book moved off an old trade | last vs touch | `follow_book` (preset default) |
| Asks / bids behind the book on a wave with a fair | `whydark` "past its limit (re-anchor)" | Fair limits replace the 5c walk (crypto 28837b4) |
| Pacing under $1 | `pace NAME` | Section 11 |
| Under-$1 count jumps on a type B wave | the touch vs the cheap tiers (did the walls step up?) | The wall race, section 12. With `floor_tier` on (FX: to 25c), the floor check reaches past the tier for the markets that need it. Extending the wave's tier itself is Jack's word, and each step drew the next one on 11/18 |
| One-sided / dark on a fair-gated wave | `whydark` + the bot log's `earn-only` / `join wait` / `off-usual size` lines | "Fair clamp": leave it if the missing side would trade at or through the fair. Guard lines on sides 10c+ from the fair: the far-from-fair exemption (8281473; 10c since 32bd17c) covers them |
| Markets go off right after a tier / size change | the pass order: scan -> resize -> tune | Lift their 0s after that pass (section 11, "the pass order") |
| Total rate dropped | restart / re-size times; others' size at our levels | Restarts and re-sizes read low ~15-25 min; competition: re-read, size by measured share |
| Fills cluster / a pick-off | `pickoffs NAME`, the tape | Pin at base (`--act` does it); a series trip = tell Jack |

## 11. Size to the $1 floor

Kalshi pays a market's period only from $1; under it the period's share is lost. Jack, 11/14 on both short waves: "size them up", "go up to 5x every market, to get them over the $1 threshold", "after these increases, stop quoting markets still pacing <$1", "like prior market-waves, bank as much size early to be safe", "quoting time is valuable ... so prioritize quoting time"; and 11/11: "in general as a rule of thumb when sizing to hit threshold, aim for $1.2". The bot's own floor boosts keep their $1.10 re-aim trigger (Jack 11/11: "Keep the $1.10 trigger").

```
python pvd_waves.py pace NAME [--aim 1.20] [--window-min 60] [--json OUT]       # read-only
python pvd_waves.py resize NAME [--aim 1.20] [--max-mult 5] [--keep-within 0.05] # dry run: the plan
python pvd_waves.py resize NAME ... --apply                                      # Jack's word
python pvd_waves.py set NAME floor_auto on|off                                    # the same, every 15-min pass (Jack's word per wave; adds --size-mult-file)
python pvd_waves.py set NAME floor_max_mult 1                                     # the check only turns markets off (a wave already at 5x)
python pvd_waves.py set NAME scan_max_mult 2                                      # size-up to the bar at LISTING (Jack's word per wave; needs --size-mult-file)
python pvd_waves.py set NAME floor_trim on|off                                    # the check also TRIMS a market over its target (OFF: over-cut on FX 11/19)
python pvd_waves.py set NAME floor_tier 25|off                                    # a market the multiple can't take to the aim gets the last cheap tier out to 25c (ON for FX 11/19)
```

**Size-up to the bar at listing (`scan_max_mult`, Jack 2026-11-18 on w1113-fxmetals: "1.5-3x the size"):** the scan judges a market still under the $1.10 bar after the cheap tiers again at the wave's bank size (`--bank-max`, where the tune's bank step rests every market that can't bank at the flat size), then quarter steps up to `scan_max_mult` x that; the first that clears lists it and goes into `size_mult_NAME.json` (never lowering one, never lifting an off). The relight alert says how many listed only sized up, and what the denied ones were judged at. Set on w1113-fxmetals at 2 (11/18): 1,500-3,000 a side at 3-5c, 3,000-6,000 at 1-2c. 1 = off; at most 5.

**Relights start where the last period ended: the relight carry (`relight_carry`, Jack 2026-11-23, ahead of the FX relight of two new December events: "also on relights -- size based on where those events ended. update market-wave skill according to that").** Before it, a market new to the list started at x1 and took hours to climb back through the bank step and the floor check, while its series' last period had ended at a median x4.5-5. A relit market kept its multiple at the tune but was judged for listing at 1-2x.

How it works (`pvd_scan.py` CARRY, on wherever the wave has a `--size-mult-file`):
- **A market the multiples file holds above x1** (relit: the same ticker) starts at its own multiple, where it ended.
- **A market new to the list** (a new event of a listed series) starts where its SERIES' markets ended: the median multiple of the series' last ended period on this list. Only markets on at its end count (an off or a pinned market doesn't). The median is matched on the cost of the market's cheaper quotable side, in buckets at the wave's cheap-tier edges and the 25c tier reach, so bank max x tier x multiple carries the size a side of that cost ended at. A bucket with fewer than 5 ended markets uses the series median. Never above x5 (the floor check's cap).
- **A market that ended at x1** starts as it ended.
- **A market that ended OFF (a 0) starts afresh at x1** (Jack 2026-12-04: "i thought every new wave is fresh", then "Yes, do both"). Its 0 ends when it is listed for a new period, relit or new to the list; the same program running past its stop doesn't count. The scan then sizes it up to the bar like any x1 market, and the relit entry drops the old 0 sides.
  - Before 12/04 an off carried forever. 46 D primaries sat dark through several relights on 0s nobody could trace.
  - **To keep a market off through relights** (Jack's "keep them off" for good): `pvd_waves.py set NAME keep_off TICKER,SERIES` (`remove:TICKER` / `none`).
  - The pace-off is per period anyway.
  - The scan logs `offs end at the relight: N market(s) start afresh at x1 ...`, and each such entry keeps an `off_ended` note.
- **The scan judges the $1.10 bar AT the carried size** (bank max x tier x carry), whether or not a smaller size would clear it. If it is still under, it steps up to `scan_max_mult` above the carry. Then it writes the multiple into `size_mult_NAME.json` (never lowering one; an off is ended first, above, unless kept). The bank step, the floor check (`floor_auto`) and the tier reach go on from there.
- **Not carried:** the tier reach (dropped when a market leaves the list; the floor check grants it again where the multiple falls short), and the bot's own first hour on a market (sides within 10c of the fair rest base until its usual price builds; sides 10c+ from a live fair rest full size at once).
- **Read before the relight:** `pvd_waves.py carry NAME` prints each series' ended period and its medians by bucket. The scan's log says `relight carry: N of M taken start where their events ended (x5 n, ...)`, and each carried entry keeps a `relight_carry` note.
- **The budget counts the carried size (11/25, w1111-elec2028).** A carried market's collateral is counted at bank max x cheap tier x its multiple, not the flat listing size. At the 11/25 05:00Z elections relight, 162 of 256 fit the wave's own $100k ($99,549) and the shared $400k was already full ($441k), so 94 sat out as "over budget" for 8 hours. The same $100k had taken all 975 the week before, counted at 200 flat. The scan log says `N over budget` and the dashboard simply lists fewer markets: nothing alerts. Before a relight, compare the wave's room (`pvd_waves.py list`: budget, live own) with what it ended the last period resting. After it, read the scan's `taking N ... M over budget` line. Raising the budget is Jack's word above +$100k (he took elec2028 to $200k 11/25: "raise to 200k"; 49 relisted, $47,255 new at risk if filled).
- **Under the bar at the carried size (11/25, elec2028):** the 45 left out after the budget raise all cleared $1.10 at x1-x2.5 of the bank max in a dry run (a scratch copy of pvd_scan.py with its own OUT_DIR, so its lock can't make a live pass skip; `PVD_SCAN_MAX_MULT=10`, `--report`). Without `scan_max_mult` a market under the bar is judged at the flat listing size (200), not even at the bank max it would rest at. Jack: "Yes, up to x2.5" -> `set w1111-elec2028 scan_max_mult 2.5` (a size-up: his word); all 44 listed at 13:40Z, 26 multiples written. 16 of them were offs (x0 since the 11/18 12:48Z resize): listed but kept at 0, those holding a position rest only the closing order. Each projects only $1.11-1.35 for the week, right at the $1 floor.
- **The scan now sizes as the tune rests (11/25, uncommitted; Jack: "yes fix the scan"):** an hour after the bank step, 14 of those 26 judged size-ups projected under $1 ($0.64-0.97). The scan had modelled each 92-99c YES ask at 375-750 (bank max x multiple) while the wave's `--side-cap ALL:90.01:300` rests it at 300, and two 5.1-5.4c bids at the <= 5c tier (x15) because the book it reads is floored to the cent, while the tune tiers on the /markets touch to 0.1c (x6.75). Now `pvd_scan.py` applies the group's side caps (`PVD_SCAN_SIDE_CAPS`, from scan_cmd; the first match, as the tune; a side capped at 0 earns nothing) and tiers on the touch to 0.1c (`touch_costs`). Back-test on the same 26: the new model kept the current multiple on 10 (all 10 measured $1+) and wanted more on 16 (14 measured under $1); the old one said all 26 cleared. It changes FUTURE scans only: a listed market is not re-judged mid-period. Waves with caps: elec2028 (ALL 90.01:300; Jeffries 0:0, now never listed) and w1111-w28 (KXTRUMPNOMNUM 0:0); the touch tiers apply to every wave with `--cheap-tiers`.
  - **Applied to the 14 under $1 (Jack: "Yes, apply it", 11/25 15:42Z):** by hand in `size_mult_w1111-elec2028.json` under the wave's pass lock, then `run --only w1111-elec2028 --write`. Raised to the new model's multiple, within his x2.5: IA-ITRU x2.5, AZ-TCAR x2.25, IA-MGRE x2.5, ME-TCAR x2, ND-TMAS x1.5. Off (0) because the new model needs x3.25-5.75: RI/MN/IL/NC-TCAR, MN/WA/AR/IL/NC-TMAS (no positions, no fills; resting nothing by 15:47Z). An off stays off at later relights (the scan never lifts an off); lifting one is Jack's word. The file before: scratch `size_mult_w1111-elec2028.before_apply.json`.
  - **Why 87 still sat under $1 (11/25 ~16:00Z) and the x2.5 resize (Jack: "yes apply it"):** 33 were bid-only because the bot's NATIONAL NOMINEE FLOOR (11/16) lifts a state YES ask to the national nomination bid (Rubio: KXPRESNOMR-28-MR bid 23c vs state asks 20-21c), and at 23c, behind 1,000+ contracts, EARN ONLY rests nothing (whydark says "the bot sizes it 0 this cycle"; the reason is in the bot log: `national nominee floor ... ask: 21c -> 23c` then `earn-only ... not resting ask`). The other 54 were 5-7c long shots in a size race (YES side ~210k contracts vs our ~3,800; asks capped at 300 on 90c+). `resize --max-mult 2.5 --apply`: 74+5 up, then 45 off on the second read (30 Rubio, 11 Massie, 4 Carlson; all flat). **Two-read timing:** the second read must come 5-90 min after the first, and ANY resize run (read-only too) rewrites the state's `at` -- a run inside 5 min resets the clock (it took three runs, 16:09 / 16:10 / 16:16Z). Wait 5+ min after the last read.
  - **Nominee floor slack 1.5c + re-judge everything (Jack 11/25: "1.5c + re-judge everything"):** `IMM_NATNOM_FLOOR_ADJ_C=-1.5` in run_incentive_mm.ps1's $ProbeEnv (uncommitted; a `restart_imm.ps1 -Task` in the :50-:05 window). The bot's rungs on the state primaries are whole cents and `pvd_clamp_at` rounds an ask AWAY from the taker, so national bid - 1.5c rests at the next cent up: 23c -> 22c, i.e. 1c in practice (frees 10 of 44 floored asks on 11/25's books; 2c would free 33 but reopens the 11/16 DeSantis case, national 15c vs state asks taken at 13c). Every off in the relight (83: 42 from the 16:16Z resize and 9 by hand at 15:42Z back at their prior multiple, 32 older at x1; 22 of them hold positions and stay closing-only) was lifted by hand under the pass lock at 16:26Z, then re-judged with two `resize --max-mult 2.5 --apply` reads once the sizes landed and the new floor was live. Lifting writes the multiple back; the tune restores `pre_off`.
    - **Result (17:03 + 17:08Z reads):** 54 off (49 of the 83 lifted: 25 Rubio, 20 Massie, 9 Carlson; 5 that were on), 20 up; all 54 flat and resting nothing by 17:12Z. Rubio IN/NY/PA/SD now rest a 22c ask at the 22c touch, two-sided, ~$1.62 projected; VT (touch 21c) is still bid-only. 34 lifted stayed on, mostly unjudged (22 closing-only with positions, 8 with no rows yet); with no `floor_auto` on this wave nothing re-judges them unless a resize is run. Relight then: 152 earning $1+, 15 earning under $1, 35 unwinding, 54 off, Jeffries paused.
    - **A restart voids the reads, and a stale read can act as the first:** a synced deploy relaunched the bot at 16:47Z; the 17:00Z `--apply` was refused ("within 15 min of a restart"), and the state still held the 16:16Z read from BEFORE the lift, which it would have used as the first of two (35 off at once). After a lift or a restart, run a read-only `resize` first (15+ min after the restart) to record a fresh first read, then `--apply` 5+ min later.
    - **The floor is 21.5c; Kalshi's tick makes the order 22c (11/25, Jack: "dont round, the floor should be 21.5"):** the bot's floor IS national bid - 1.5c exactly (natnom_floor_DATE.jsonl: `floor` 21.5, `to` 22). The state primaries are `tapered_deci_cent`: 0.1c steps only for 0-10c and 90-100c, whole cents for 10-90c (`price_ranges` on /markets). So no order can rest at 21.5c; 22c is the lowest legal ask at or above the floor. Resting at 21c (where 23 Rubio states' touches are) needs a floor at or under 21c: slack 2c. Under 10c a sub-penny floor would be legal, but `pvd_clamp_at` still rounds a whole-cent rung up to the cent; no such floor occurred on 11/25.
  - **x15 cheap tier to 7.5c (Jack 11/25: "apply the <5c size up to 7.5c"):** `setarg w1111-elec2028 cheap-tiers 2:15,7.5:15,15:6.75,30:3.375` (was 5:15), 17:35Z; 33 sides re-sized. The scan judges with the same tiers (scan_cmd passes them).
- **The bot keeps a relisted market's OLD cutoff for a cycle or two:** its selection log (`selection_events_DATE.jsonl`) read `cutoff` with last period's stop (2026-11-25T05:00Z) for 26 of them for ~10 min, and whydark said "the bot's cutoff (no verified date, or past it)"; then `selected` with the new stop. Wait one dashboard read before chasing it.
- **A reader's lock on a swapped file (fixed 11/25, uncommitted):** `PermissionError: [WinError 5]` on `os.replace(... post_vote_dead_books.json)` meant another process (the bot, a dashboard) had the file open at the swap, and that wave's step wrote nothing until the next pass: 40 in the task log by 11/25 (39 in a tune, 3 in a scan, 1 in datefix, plus 3 on last_scan.json). Jack 2026-11-25: "Yes, add the retry" -> `replace_retry.py` (retries a PermissionError 40 x 0.25 s, then raises as before) at all 12 swaps in pvd_scan / pvd_waves / pvd_wave_tune / pvd_wave_pace; `test_replace_retry.py` holds a real reader open. wave_fair.py's fair-file swaps still use plain os.replace (no failures seen). If the error shows again, the reader held the file 10 s+: look for a stuck process.
- **Off:** `pvd_waves.py set NAME relight_carry off` (Jack's word), or `PVD_SCAN_CARRY=0` for every wave. A wave with no multiples file (the type A election waves) carries its size-ups through its args alone (section 14).
- **First use, the 11/24 FX relight** (KXAUDUSDEVENT-21DEC262030 + KXGBPUSDEVENT-16DEC260300, 42 strikes; dry run on 11/23's books):
  - AUD: all 21 at x5, from AUD's last period, which ended 11/15 (72 of 254 strikes were on at its end).
  - GBP (its period ended 11/22): 14 at x5, 3 at x2.25 (8-14c sides), 2 at x3.75 (3-5c), 2 at x4.5 (1-2c). Six far-OTM strikes had no YES bid yet, so the scan skips them until the walls arrive.
  - Contracts: x5 is 1,500 a side past 25c, 7,500 at 3-15c, 15,000 at 1-2c (300 x tier x multiple).

**Don't overquote: trim to the target -- built, measured, and OFF (`floor_trim`, ae46e39).** Jack 2026-11-18 on w1113-fxmetals: "dont overquote if unneeded to hit the target threshold". Then, shown what it cost, Jack 11/19: "Leave it off".

How it works: with `set NAME floor_trim on` (it needs `floor_auto`), the floor check also brings a market DOWN to the smallest multiple that still projects $1.50 (1.25 x the aim) with 2.25% of the pool (Jack's "at least 2% share of each book" plus a cushion).
- A cut needs two reads at the same multiple and must be 20% or more. One step leaves at least a quarter of the multiple, never under 0.2.
- Each trimmed market's earlier multiple waits in `trim_NAME.json`. It comes back at a relight, when the market leaves the list, or at the next pass after `set NAME floor_trim off`.

What it did on FX on 11/19 (on 02:50Z, 186 cuts at 03:16Z, off at 03:26Z, all given back at 03:31Z):
- Wave rewards went $241 -> $151/day (-37%) and resting collateral $162k -> $79k.
- **The share model is wrong for wall books.** It counted the whole share loss, others standing still, and expected a 4x cut to lose ~4x the share. It lost ~10x: USD/JPY 12/16 T16050 7.7% -> 0.7%, MXN 11/25 T190000 8.2% -> 0.55%. 74 of the 186 fell under 2% share, and 21 projected under $1.
- **Even where it held, the excess size was good money.** The 112 that stayed at 2%+ gave up $59/day to free $35k: ~0.17%/day, ~60% a year, on that collateral.

Don't re-offer it on FX. Elsewhere, offer it only when collateral is binding, and rebuild it first as step-and-measure: at most a halving a step, and a strike that falls under 2% gets its size back at once. The crypto wave keeps 1,500 a side (Jack 11/15), and the default `--no-drop` stands everywhere. Exception since 12/02: the $ cap (`--cap-usd`, $1,000 since 12/02 13:50Z; levers table, Jack's rule) cuts any market pacing at the bank line to the cap, crypto strikes included.

**The cheap tier past its edge, only where needed: the tier reach (`floor_tier`, 5e2f061).** Jack 2026-11-19, with the FX walls at 16-25c, past the 15c tier: "Up to 25c on cheap tier multiplier if needed". A blanket 25c tier would have put ~$415k more on the books (5x the 463 sides at 16-25c), while 305 of 305 judged strikes already projected $1+. So it goes a market at a time. Shown both, Jack chose "Per strike" (11/19); don't re-offer the wave-wide tier.
- The multiple goes first: a quarter step raises the cheap side too, and that is the cheaper share. A market gets the reach only when its multiple can't take it to the aim: at the 5x cap still short of $1.20, or under $1 even at the cap. The reach comes INSTEAD of an off.
- The reach = the last cheap tier's multiple (FX: x5) on a side costing past that tier, up to the reach (25c a contract; the code refuses more). One per market a period. A market still under $1 at the cap with it goes off on two reads, as before, and stays off.
- A market the check turned off, with a side now inside the reach, comes back at 1x with it. The next reads size it like any other.
- Files: `tier_NAME.json` (the tune's `--tier-file`). A relight or leaving the list drops a market's reach; `set NAME floor_tier off` drops them all at the next tune. Preflight WARNs while it is on.
- First use (FX, on at 12:24Z 11/19). The 12:22Z read-only plan gave no judged strike the reach: all 311 cleared the aim. It brought back 15 USD/MXN strikes, off since 03:46-04:31Z, at 1x with x5 on their bid. They are deep in the money (fair 87-99.99c), so the fair keeps their asks out, and their bids sat at 20-25c walls. The other 7 offs stay off: walls past 25c, or at the money.

**Walls move: the cheap tier's edge is a cliff.** A side past the wave's last cheap tier falls back to the base size. When other makers step their walls over that edge, a whole batch drops under $1 at once. The 11/18 relight's sequence, and what was done each time, is section 12's **wall race**.

**The share target (Jack 11/18: "let's try to get at least 2% share of each book and hit that $1 threshold"):** a 2% share of a $17.57/day pool is ~$1.14 over 3.25 days, so the floor check's $1.20 aim is roughly 2.1% with ~77 h left. Check it on the 15-min MEAN of the bot's `est_frac` per strike (cycle log rows since the last restart or size change), never one cycle, and classify every strike under it:
- off (multiple 0);
- one side only (the fair clamp on the other: say whether that side would trade at or through the fair);
- held at base by the off-usual cut (a side under `IMM_FAR_FROM_FAIR_C` from its fair);
- past the last cheap tier;
- landing.

11/18-19 on the 336-strike FX relight: 306 at 2%+ at 23:35Z (median 3.8%); 313 at 00:41Z (median 4.2%). The 23 under were 2 off, 2 one-sided UK GDP strikes, and 19 with a side within 20c of its fair or past the 15c tier.

On those numbers the far-from-fair threshold went to 10c (32bd17c, "Yes, 10c"). But before it went live, 328 were already at 2%+ (01:41-01:56Z): the off-usual cut had let most of the held sides go once its 6 h median caught up with the walls. Over 02:04-02:18Z, 333 were at 2%+ (median 4.2%). Only 2 of the 73 sides 10-20c from their fair got bigger. The 5 that crossed 2% did it on the books: an ask wall thinned 44.9k -> 27.2k, and three deep MXN strikes sit near 2% at full size. The 3 under were UK GDP 12/11 strikes turned off. **Re-measure a held strike just before proposing a guard change:** the off-usual cut releases on its own once its 6 h median catches up, about 3 h after a step-up.

**The pass order (11/18):** pass 7 runs scan -> fair -> resize (the floor check) -> tune. A tier or size change set before a pass lands only at that pass's TUNE, so its resize still judges the markets at the old size and can turn them off. 11/18 this happened twice: 99 strikes off at 19:48Z on first-hour reads, and 20 off at 21:01Z just before the 10c tier applied. To lift them:
1. Compute each one's needed multiple on the current book: the scan's model, at the bank max x the tier x quarter steps up to 2.
2. Write it into `size_mult_NAME.json` under the wave's pass lock: 1 = drop the key, else the multiple. Lift only sides whose bad read came from a size mismatch -- cheap-tier sides, where the base differs from the listed size. A live book rests its base on both sides, so its read was fair.
3. The next tune restores `pre_off`. Until it does, `pace` reads the market as "restoring" (3317216), so no read turns it off again.

**How `pace` measures** (`pvd_wave_pace.py`):
- Projection = banked this period (the dashboard's `period_est`) + the AVERAGE rate since the market's size landed x the hours left. Not one cycle: the bot's per-cycle share swings ~2% <-> 9% on wide books and reads 0 for a cycle after a stand-down (FX 13:45Z 11/14). A cycle resting nothing counts 0, so the rate is uptime-weighted.
- Rows from 10 min after the bot's last start; a market resting under 90% of what the bot wants is "landing" and not judged. Within 15 min of a restart reads run low (crypto 11/14: 160 at $1+ seven minutes after one, 230-286 before): `pace` warns, `resize --apply` refuses without `--force`.
- **Held = not judged (c30a81f):** a market where the bot WANTS under 90% of the list's size on a side it quotes -- its first hour on a market (the off-usual cold start, under 4 touch samples 15 min apart, rests the entry's base: not the cheap tiers, not the multiple) or its off-usual cut -- is "held"; only rows after the latest held row count. 11/18: the 19:33Z and 19:48Z reads judged 99 new FX strikes at the 300 a side the bot rested in its first hour, against 1,500 listed (the floor check's "5x" there is 7,500), and turned them all off; one it sized up instead went 0.48% -> 2.35% at 1,500. A live book's sides rest the base itself, so its first-hour reads are fair.
- **Only cycles since the last size change (3317216):** a market's rows start at its list entry's `scaled_at` / `unpinned` stamp, and an entry still pinned with its `pre_off` sizes while the multiples file says non-zero is "restoring" (not judged). 11/18 20:16:39Z: the 99 strikes just lifted from a 0 were judged on the half hour they rested nothing while pinned off, 3 s before the pass's tune restored them.
- Under-$1 tables: by the multiple each needs for the aim (the model above: an upper bound), with one-sided counts and the cash added if every added contract filled; by side cost (1-2c, 3-5c, 6-10c, 11-20c, 21-35c, 36-50c, 51c+: what Jack asked for 11/14); by series.

**The protocol:**
1. **Bank early, as big as the window needs: pre-approved up to 5x the base on a type B wave with a live fair (Jack 11/14: "Yes, pre-approve"); elsewhere a bank size above 300 is Jack's word.** On a 1-2 day window the most size from the start paid (crypto: 1,500 a side from the start took 230 -> 469 of 498 strikes to $1+; keep that size after banking: section 10's bank-early row). Cold starts cost quoting time: crypto strikes rest 400 instead of base while they have no usual price (1f68841).
2. **Read `pace`** once sizes have rested and 15+ min after the last restart.
3. **`resize` dry run, then `--apply`** (pre-approved on a type B wave with a live fair; elsewhere Jack's word): the smallest quarter-step multiple up to 5x that projects $1.20 (or 5x if that still reaches $1); never lowers a multiple (the trim would, but it is off: Jack 11/19 "Leave it off"); an off market stays off.
4. **Two reads before an off:** a market that can't reach $1 even at 5x goes to 0 only when the previous `resize` read, 5-90 min earlier, judged it the same way. One read right after a restart would have stopped 258 strikes (11/14). A market projecting $0.95-1.00 is kept (estimate noise; it keeps its banked share).
   - **Every pass (`floor_auto`):** Jack 2026-11-14 on w1113-fxmetals, "Yes, every 15 min". With `set NAME floor_auto on`, pass 7 runs `resize --apply` (minus its own wave run) after the fair refresh and before the tune, so a market goes off on its 2nd pass in a row under $1 even at 5x. It needs a live fair -- a fresh `--fair-file`, or with none the bot's own (`crypto_event_fair.json` / `fx_event_fair.json` written within 5 min and listing the wave's series, 11/15) -- and a `--size-mult-file` (`set NAME floor_auto on` adds it); it skips within 15 min of a restart and on a stale dashboard read; never above 5x or the wave's `floor_max_mult`. w1114-cryptoev runs it since 11/15 with `floor_max_mult 1`: it banks at 1,500 = 5x its 300 base already, so only offs. An off stays off into later periods (Jack's "Keep them off" on FX): clear its 0 in `size_mult_NAME.json` to bring it back. `set NAME floor_auto off` stops it.
5. **Re-measure ~25 min after the sizes rest, and again at +2 h:** other makers answer with size (FX 11/14: within 2 h of the 5x size-up they added ~25M contracts against our 5M; median share 8.8% -> 6.3%, the rate $3.5k -> $2.5k/day; the 12:50Z re-read turned 523 more markets off).
6. **Say what it costs:** the cash if every added contract filled, by cost bucket; the expensive sides (21-50c) carry most of it.

What a 10x lift would buy, and what turning markets off frees, are not the same question: turning list markets off frees no collateral budget (section 7). Once Jack says "Keep them off", don't re-offer the lift for that wave.

## 12. Short-window live-price ladders (type B)

Kalshi's "after economic events" series: will gold / silver / copper, USD/JPY, EUR/USD, AUD/USD, USD/MXN, USD/CAD, GBP/USD, BTC / ETH / SOL / HYPE, the S&P 500, or the 2/5/10/30-year yields be above X one minute after a release (the S&P: at 10:14:59 AM ET, or 2:15 / 2:45 PM ET on FOMC days). Thousands of strikes, $20 a strike, ~1-2 day programs (11/13 batch: 3,670 programs, $52.7k/day of pools, programs to Sat midnight ET).

**The decision (Jack 11/13 "Do it" on this rule):**
- **FX + metals: any time, with a fair** (Jack 11/14: "after-economic events can quote anytime not just when markets are shut, but need a fair value"; it replaced the 11/13 weekend-only rule). w1113-fxmetals has no window and no stop cap: it lists whenever its programs run.
  - **The fair:** the BOT prices every strike every 15 s (`fx_event_fair.py`, thread "fx-event-fair", 70d05b7 + d736cc4, Jack 11/14 "Yes, build it"): wave_fair.py's lognormal on the kept Friday close, moved by the 24/7 sources; `fx_event_gate` + `pvd_limits` set each listed strike's limits every cycle. The tune's 15-min `--fair-file` limits stay underneath (`IMM_FX_EVENT_FAIR=0` falls back to them). Status `run-logs/incentive-mm/fx_event_fair.json`; log lines "fx-event fair (...)", "fx-event stand-aside" / "fx-event resume" (`whydark` names them).
  - **The margin (what sets the limits): 0c since 13ffefe, 11/19 00:21Z** (Jack 11/18, on one-sided strikes: "also 1c of edge is enough", then "0c edge is ok"). Bid <= floor(fair), ask >= ceil(fair) -- `fx_event_fair.EDGE_C`, env `IMM_FX_EVENT_EDGE_C` in cents.
    - `=off` restores the 11/14 margin: the 2c base + the vol-error cushion (100 x 0.25 x phi(z) x |z|) + on weekdays the requote term (2 sd of the fair's move over a 3-min requote), ~5-6c at the median. That margin was "kept" on 11/15 ("Yes, keep it") and superseded on 11/18: don't re-offer a margin above 0c on this wave.
    - A wave book never leads its book, so 0c only lets in walls that sit at or past the fair on OUR side of it (11/18: a 96c ask on a 95.4c fair). A wall that would trade THROUGH the fair still stays out: on 11/19 the UK GDP 12/11 bids were 9-13c over it and the MXN tail asks 4-9c under it. Those strikes stay one-sided, by design.
    - Give the whole gap on each side, never just the base (11/15: "wdym?").
  - **Standing aside (cancel; rests nothing):** a source read 180 s old (USD/MXN went dark twice 11/14-15 when Bitso's book went wide: d736cc4 refuses a wide book's mid), a jump hold (the source moved 0.35 daily sigma inside 5 min: 5 min out; the fair hold pull takes every order of the series at once), no kept close, a weekday strike within 12 h of its measurement (the release it settles on outweighs the model inside that), a strike the model doesn't price.
  - **Weekend vs weekday:** the weekend (Fri 5 PM - Sun 5 PM ET) keeps 2c / 98c floor sides on strikes with a fair; weekdays have no floor and add the requote term. Weekday mode starts Sunday 5 PM ET.
  - **The weekday FX anchor (2026-11-23, Jack "Yes, build it"; `wave_fair.fx_anchors`):** while FX trades, every wave_fair.py run re-anchors each FX pair.
    - The anchor is the median venue / Yahoo ratio over the pair's last 6 complete Yahoo 5-min bars and the venue's bars at the same minutes. At least 3 must match, none starting in the daily roll (4:55-5:15 PM ET, Sunday's open too), and the ratio is refused past 0.5% as the Friday close is.
    - It is kept as the week's "close" (Yahoo's last bar) and "venue_ref" in `wave_fair_closes.json`, with the Friday values under "friday". The bot's `fx_event_fair` reloads the file when it changes (no restart): spot = the venue now / the ratio.
    - A refused or failed anchor keeps the week's last one. Metals keep Kalshi's weekly settlement, and the S&P keeps its session anchor. Off: `PVD_FX_ANCHOR=0`.
    - Why: on 11/20 Kraken's USD/CAD book fell apart as FX shut (1.431 -> 1.270 by 4 PM ET -> 1.043 by 6 PM ET). Its close sat 3.04% off Yahoo's and was refused, so USD/CAD had no fair all week, 296 strikes dark, while Kraken traded normally again from Sunday. AUD's kept venue close was 0.146% off, so its weekday spot read ~1c high at the money.
    - First live run (22:19Z 11/23): bases AUD -0.057%, EUR +0.003%, GBP +0.031%, CAD -0.022%, JPY -0.036%, MXN -0.016%. The bot went from 3,547 to 3,843 of 3,843 strikes priced.
    - Bars around the roll run 0.05-0.1% off (AUD -0.127%, MXN +0.104% at 22:05Z), and Hyperliquid's GBP perp skips untraded bars: hence 6 bars and the roll gap.
  - **The fallback file** (`wave_fair.py OUT --live`, the wave's `fair_cmd`): while FX and metals trade (Sun 5 PM - Fri 5 PM ET) `wave_fair.py` runs its WEEKDAY mode: the same model priced from now with its own staleness margin per strike (2 sd of the fair's move over the ~18 min between refreshes: ~8c at the money a day out, ~3c a week out -- the file's, not the bot's), nothing within 12 h of a measurement, "floor": 0 and a 20-min life. A simulated Wednesday on 11/14's books: 2,097 fairs, 393 strikes inside 12 h standing aside, staleness median 1.7c (max 8.3c). The margin lives in the file AND `fx_event_fair.MARGIN`; a test keeps them in step.
  - Like the crypto strikes, these series skip the lone-ref guard (a fair-gated series). `set NAME window fx-shut` brings the weekend-only rule back.
- **Crypto:** 24/7, so only with the bot's live crypto fair (`crypto_event_fair`, 1442295: the crypto fleet's GBM on Kraken spot, every 15 s; stale > 180 s = stand aside). THE JUMP HOLD: a 1.5% move inside 5 min holds the coin 3 min (Jack 12/04 "raise the jump threshold to 1.5% and go dark for 3min"; 1% / 5 min from fa0c63c, Jack 11/14 "Stay down for 5min"), re-armed on every read while it stays 1.5% off its 5-min range, then ~1-3 min to re-place; the fair hold pull takes all of the coin's orders at once. $0/day on the page during a selloff = holds, not a fault (`whydark` says "jump hold"). After a drop the books widen and our asks sit behind the new touch; the join wait walks them back a step a pass, so the rate takes ~10 min to recover. Touch markets ("hit by", early close) stay NO-only.
  - **PER-STRIKE HOLD (59190f7, Jack 2026-12-05 "Yes, build it", on "why go dark at all if fair reprices in realtime?"):** the fair re-reads spot every 15 s, but the cycle reaches each strike only every ~42 s (58 s p90): the hold covers that gap. Now, in a coin's hold, a strike stands aside only if a further 3% move either way would shift its fair 2c+; the rest keep quoting off the fresh read. The gate, `fair_held` and the fair hold pull make the same call; a stale spot or an unpriced strike still takes the whole coin off. Why: 12/05 BTC slid $43.3k -> $41.4k and its holds kept all 85 listed strikes ($55-78k, fairs under 2c) dark 37% of the time from 10:30Z with no 2c one-minute fair move on any (Kraken 1-min replay); the replay from 10:30Z: dark strike-minutes 20,057 -> 9,534 (BTC -100%, ETH -53%, SOL -66%, HYPE -14%). Log `fair hold: crypto BTC (...) -- per strike: N quoted strike(s) held, M keep quoting`. `IMM_CRYPTO_EVENT_STRIKE_HOLD=0` (whole coin, as before); `_MOVE` 0.03, `_CENTS` 2.0.
- **S&P 500 (w1119-inx, 11/19; Jack: "Build a fair, then list", then "use the FX size-ups on INX too, if necessary"):** KXINXEVENT, 15 events x 17 strikes (`greater_or_equal`), $16.56/day a strike. It runs on the FX rules: the bot's `fx_event_fair` prices it every 15 s (2d23c19 put `KXINXEVENT` in `FX_EVENT_SERIES`, so the gate, the fair hold pull and the far-from-fair exemption all cover it), 0c edge, 12 h stand-aside before the measurement, `floor_auto` on, FX's `scan_max_mult 2` and cheap tiers `2:10,5:5,15:5`.
  - **The fair:** wave_fair's lognormal on trade.xyz's `xyz:SP500` perp (~$315M/day), vol 1.25% a day (VIX ~24.6 on 11/19).
  - **The session anchor** (`wave_fair.session_anchors`), not Friday's close: each run keeps the latest complete regular-hours ^GSPC 5-min bar (Yahoo) and the perp's bar at the same start, checked within 0.5%. The perp's gap to the index at the 4 PM close ran -0.149% to +0.056% over 11/13-11/18, too much to carry for a week.
  - **First period (11/19 19:01Z - 11/22 05:00Z):** the books were empty (1x99), so we were the first maker. 228 listed at 19:04Z (the scan's model: ~11.8%/day at base), 10 more at 19:18Z once their books had a side; 197 of 197 judged at $1+ by 19:33Z. The rate (modelled) ran ~$195/day in the first hour and $123-145/day on 11/20-21; ~$456 banked by the end. The floor check raised 2 strikes to 1.25x and turned none off; 0 fills. Being first on empty books paid at base, the opposite of the FX wall race.
  - **Crude oil (KXEIACRUDEW) was declined the same day:** "dont quote, realtime pickoff risk?". Don't re-offer it without a live-feed fair.
- **The weekend programs end Sunday 00:00 ET (05:00Z)** (11/15, 11/22): the list entries stop with them, and the cycle log has no FX rows after 04:59Z. A Sunday drop in rewards (11/22 on the IMM Pocket: Econ & rates $1,128 on Saturday -> $22 by 10:35 AM ET Sunday) is the programs ending, not a dark bot: check `/incentive_programs` (active + upcoming) before digging.
- **Yields:** skip (tiny pools).

**Setup:**
1. **Fair first.** FX / metals: `wave_fair.py OUT --live` (lognormal on Friday's 5 PM ET close -- metals = Kalshi's weekly settlements KXGOLDW / KXSILVERW / KXCOPPERW, FX = Yahoo -- moved by 24/7 venues: Hyperliquid trade.xyz perps for GOLD / SILVER / COPPER / JPY / EUR / GBP, Kraken for AUD/USD and USD/CAD, Bitso for USD/MXN), in the wave's `fair_cmd`, read by `--fair-file`; valid 45 min after each refresh (a failed source reuses its last price under 45 min old; stale = floor sides only). **The weekend rolls by itself (11/14):** `fx_shut_window` gives the close and the reopen; each weekend's closes are fetched once (metals: Kalshi's weekly settlement, ~80 min after the close; FX: Yahoo's last 5-min bar) into `run-logs/pvd-scan/wave_fair_closes.json`, and used only within 0.5% of the 24/7 source's own price at the close (11/13: all nine within 0.1%; 11/06: copper 1.06% off, refused). A close not out yet or refused = no fair for that series until a later pass gets it: its strikes rest nothing. Each 24/7 source's own price at the close is kept there too (Kraken serves 5-min bars only ~60 h back). Weekdays: section 12's decision above; the tune reads the file's "floor" and per-strike "margin_extra" (pvd_wave_tune.py, 11/14), and the wave's `--fair-floor 0` keeps an unreadable file at nothing. The 11/13 weekend keeps the closes entered by hand (Kalshi and Yahoo reproduce them within 0.03%). The margin: the decision above (copper 6c until Jack 11/14: "make copper and all metals/fx at the 2c margin"). Crypto: the bot's gate, nothing to add.
2. **Dates:** these tickers are DDMONYYHHMM (KXGOLDEVENT-17NOV261100 = Nov 17 2026 11:00 ET); the bot reads YYMONDD and drops them (27 of 807 got in on 11/13). `run --write` runs `datefix`, which writes `event_start_overrides.json` rows (hot-reloaded); check its output after the first pass.
3. **Wave books:** a listed crypto strike quotes like any wave book -- no fair lead, the wave's reference on both sides (20aca4e; Jack 11/14: "it should function like the other market-wave books") -- and its limits come from the live fair every cycle, not the 5c-a-run walk (28837b4).
   - **ONE SIDE (Jack 12/04: "Yes, build it"):** when the book fights the fair on ONE side, only that side stands aside. The other keeps quoting, 1c from the fighting touch (2c until 12/05, f4f9eab, Jack "Yes, build change 1": on a 1c-wide book the kept side now joins the best price on its side instead of resting 1c behind it, where nothing is paid; 27 of 40 far strikes under $1 cleared it at listed sizes, modelled). `IMM_CRYPTO_EVENT_ONE_SIDE_TOL_CENTS=2` restores 2c.
     - Typical case: a far upside strike where other makers bid 3-6c YES over a 0-2c fair. The bid is out; the ask (~80c) quotes.
     - Before this, both sides stood aside: 45 strikes were dark at 13:10Z on 12/04.
     - The bot logs `crypto-event one side T: ...`. whydark shows the out side as "wave limits keep it out".
     - Both sides fighting, a jump hold (on a strike the coin's move can reprice: PER-STRIKE HOLD, 12/05), a stale spot and an unpriced strike still take the whole market off.
     - `IMM_CRYPTO_EVENT_ONE_SIDE=0` is the off switch (a launcher env change, so Jack's word).
4. **Cash:** metals and crypto trade on shard 2 (shared with the crypto bots); FX and yields on shard 0. Preflight checks both. Only Jack moves money.
5. **Capacity:** 2,000+ markets means the placement queue, the resting cap and the collateral budget (section 7) bind within the first hour.
6. **Size for the floor from the start** (section 11), pre-approved while the fair is live: bank early up to 5x the base at go-live; `pace` / `resize` once the sizes rest; two-read offs; `set NAME floor_auto on` at go-live (pre-approved on a type B wave with a live fair; the bot's own fair counts), with `set NAME floor_max_mult 1` when the bank size is already 5x the base; `crypto_event_stop.json` (by hand) for strikes the wave never listed (Jack 11/14 "Stop them early").
7. **Deploys:** batch bot deploys during the window: each restart pulls every coin ~1 min, re-queues the book and reads low ~15 min (8 restarts the night of 11/14; 6 more 21:52-02:12Z 11/14-15, several of them FX fair deploys).
8. **Check a fair change** (after a margin or model deploy): margins by series from the status file (`fx_event_fair.json` / `crypto_event_fair.json`: each market's `margin`, `bid_max`, `ask_min`); resting strikes by series from the newest COMPLETE cycle of the cycle log (`own_bid_ct + own_ask_ct > 0`; its `quoted` column reads 0 on every row); our tops (`own_bid_top`, `own_ask_top`) against the new limits, and `place` rows in `orders_<date>.jsonl` since the restart outside them: 0 expected. The bot loads a change only at its restart (reference.md, deploy safety).

**The wall race (11/18 relight, w1113-fxmetals: 336 FX strikes, $17.57/day each, 19:01Z -> 11/22 05:00Z).** The books are pure reward farms: these strikes had traded 2 contracts EVER. Other makers wall both sides with 30-230k contracts at the touch, sized in DOLLARS and pegged to the best price, and they step their walls toward the middle whenever our size takes share.

| When (11/18 Z) | The walls | What it did | What was done |
|---|---|---|---|
| 19:18 relight | 3-5c / 95-97c | 211 of 336 under the $1.10 bar at 1,000 a side (~1.2% share) | Jack "1.5-3x the size": `scan_max_mult 2` (section 11); 201 listed at 20:02 |
| ~20:30 | 6-8c / 93-94c | 43 strikes past the <=5c tier -> base -> under $1 | Jack "yes, extend to 10c": `cheap-tiers 2:10,5:5,10:5` |
| ~22:40 | 10-13c / 87-89c | rate $260 -> $155/day; 75 under $1 on the 15-min mean | Jack "Yes, extend to 15c" (told each extension had drawn the next step) |
| ~23:10 | 12-15c / 84-91c | 99 one-sided, 43 dark: the one-sided loop below | Jack "Yes, build it": the far-from-fair exemption (8281473) |
| 11/19 02:53-03:15 | 16-17c / 83-84c | 324 of 336 with a side past the 15c tier; tier sides fell ~7,000 -> ~1,400 a side at the 03:01Z / 03:16Z tunes; 239 at 2%+ (median 2.7%) at 03:33-03:37Z | No tier change (Jack 11/18: "dont overquote if unneeded to hit the target threshold"): the floor check sizes the strikes under $1.20 up, to that aim |
| 11/19 by 12:00 | 16-25c / 75-84c (463 sides at 16-25c, 35 past 25c; every strike has a side past 15c) | 305 of 305 judged project $1+ on the floor check's raises ($265/day, 1.05M contracts); 66 under 2% on the 15-min mean; 22 off, 15 of them MXN deep in the money (asks fair-clamped, bids at 20-25c) | Jack "Up to 25c on cheap tier multiplier if needed": the per-market tier reach (5e2f061, `floor_tier 25`; section 11), not a blanket 25c tier (~$415k more on the books) |

- **The one-sided loop on a step-up:** the join wait (2 s per $ at risk past $50: 100-270 s here) holds our side at the old price behind the new wall. Earn-only pulls it, because 1,000+ contracts sit in front, past the walk. When it rejoins, the off-usual cut holds it at base, because the price is 3c+ past its 6 h usual. 23:05-23:19Z: 465 of the 499 sides those guards held sat 20c+ from their live fair, where no bait can hurt.
- **Far-from-fair exemption (8281473):** a wave side `IMM_FAR_FROM_FAIR_C` (10c since 32bd17c, Jack 11/18: "Yes, 10c"; built at 20c) or more on the safe side of its LIVE FX / crypto event fair -- a bid that far under, an ask that far over -- skips the join wait and the off-usual cut. Every other guard stands: the lone-ref and alone-front guards, the bait-fingerprint stop, every breaker, the fair hold pull, the close clamp, the twin check, earn-only. Jack: "Make sure bait guards are up" -- after a deploy, list them from the startup lines. `=0` turns it off.
- **Then the 0c edge (13ffefe):** above.
- **Result:** 23:03Z 264 two-sided / 70 one-sided, then 23:35Z 296 / 38. Guard lines on far sides went from 449 to 1 per window. 313 of 336 at 2%+ share by 00:41Z.
- **Near-fair quoting (modelled 11/18, `fx_nearfair_model.py`):**
  - $4,819/day at 300 a side if we quote alone, against $208 at the walls -- but only $156-475/day once the walls match. They matched 37% of our new bests within 15 min (11/17), and stepped up within ~45 min here. 1% pair jumps inside a refresh cost $0.5-2.8k a pair at 300.
  - Jack: **"No, stay at walls."** Don't re-offer it, or a near-fair pilot, unless the walls stop following.

**What it earned:** FX + metals ~$1.1k/day at first (budget-capped, tails screened, dates misread) -> ~$3.5k/day sized up -> ~$2.2-2.5k after other makers answered; 1 fill in ~20 h. Crypto ~$110 -> ~$1,350/day with fair limits and bank-early; ~$600/day while banked strikes dropped to 300; ~$1.25-1.4k/day back at 1,500 (19-20Z 11/14); then jump holds and restarts: $940 banked for the period (to 05:00Z 11/15), 4 fills (+$42 at the next morning's fair). The bot's first estimate (~$9k for FX + metals over 30 h) is a ceiling.

## 13. Cash, sweeps and the switch files

- **Sweeps:** 11/07 a taker worked the House districts (~1/min, 20 min): 6,450 of our contracts, ~$7k of cash locked to 2029, prices didn't move. 11/12 a seller cleared the top bid of 18 Senate-nominee events in 21 min (section 1.1). The group breaker (2nd fill of 200+ in another event of the group within 10 min -> that side of the group held 20 min) is the standing cross-event protection; the per-event sweep breaker can't stop a taker that moves on. 11/15 a taker went state by state on one name (Mark Kelly, 7 states in 80 s): the candidate breaker now holds a name in every state after its first 200+ fill, and every breaker pull is batched, most at risk first (736cc94). Every wave series with no group is its own since 2063782.
- **If Jack sees a sweep:** pause with the tune (`--pause-at`, or a lower `--side-cap`) and run it now, keeping the unwinding sides open; watch `ws_tape_<date>.jsonl` "burst" events with a Monitor; reopen in steps; show fills by price band and the cash tied.
- **Shard cash funds the bot.** Shard 0 funds most of it; shard 2 funds metals and crypto; shard 3 baseball / basketball / tennis. When a shard runs out, orders there are rejected (404 insufficient_shard_balance). Kalshi holds no cash for resting orders: only fills draw it. Only Jack moves money (`python kalshi_subaccount.py shard <$> --from 0 --to N`, it asks for `MOVE`); transfers need whole cents.

**The switch files** (`run-logs/incentive-mm`, read every cycle). **Only Jack creates, deletes or renames them.** Rename to `.off-<stamp>` to keep a record.

| File | While it exists |
|---|---|
| `HALT` | Everything cancelled; the bot idles |
| `UNWIND_ONLY` | Every market quotes only its reducing side, the whole position as one order at the better of its price and the external touch (listed markets never past usual -/+ 3c) |
| `UNWIND_ONLY_EXCEPT_WAVES` | With UNWIND_ONLY: listed wave markets quote as usual. Alone: inert |
| `UNWIND_ONLY_WAVES` (since 11/08) | Every HELD market on the wave list only unwinds (the wave unwind, 1.2: the outside price, at most 5c past usual or at cost where further, never leading; held listed markets the selection left out too -- not markets moved off the list); a flat market of a STAMPED wave (`wave_added` after the switch) quotes as usual; an unstamped entry stays dark until a tune stamps it (every pass does, within a run). `IMM_UNWIND_WAVES_HELD`, `IMM_UNWIND_WAVES_EXEMPT_NEW` |

**P&L halts:** daily loss `IMM_DAILY_LOSS_LIMIT` $8,000 (P&L today, realized + marked without our own orders, carried across restarts; halts to the 5am-CT roll); net halt off; account-value drop $2,000. To lift a halt early, clear only `halted_until` in `imm_state.json` with the bot stopped (never `--clear-halt`). Jack's word.

## 14. Overnight, relights and the 24/7 check

- **Relight task "KL pvd-scan waves"** (every 15 min at :00/:15/:30/:45 local):

| Pass | What it does |
|---|---|
| 0 | Dashboard keepalive (registry waves + fixed pages such as :8783) |
| 1-5 | RETIRED 11/11: the 2028 and political series are registry waves (w1111-elec2028, w1111-w28, w1111-pol) |
| 6 | The 11/04 post-vote books and other listings outside the registry: 200 floor, stamped |
| 7 | `pvd_waves.py run --write`: every enabled registry wave, scan + fair + tune + datefix, under each wave's pass lock; the after-economic-events waves' relights included |
| 8 | Pick-off watch + alert |
| 9 | `darkcheck --act` + `wave_alert.py dark`: listed vs resting on Kalshi |
| 10 | `bait_watch.py` + `wave_alert.py bait` |
| 11 | `wave_detect.py --upcoming --preflight` + `wave_alert.py upcoming`: advance notice of a wave that would be greenlit at its start, a NEW shape held for Jack, a registry relight (section 2.1) |

- **A new period (type C):** the scanner rebuilds each relit entry from scratch and the tune applies the registry's CURRENT args. So a relit market starts with every size-up Jack made last period (as of 11/14: statenom `2:30,5:15,15:11.25,30:3,70:1.25`, with Tennessee's 12 Senate-nominee markets pinned at 0 and three nominee markets at 200; elec2028 `2:15,5:15,15:3,30:1.5`, i.e. x15 to 5c, x3 to 15c, x1.5 to 30c). Say so in the relight report. Jack 11/14 on the nominee wave: keep the size-ups into its next period ("Yes, do 1-5"). Jack 11/23 made that the rule for every wave: "on relights -- size based on where those events ended". The args carry the size-ups, and on a wave with a multiples file the relight carry starts each market at its own multiple, and a new event's markets where their series ended (section 11). Don't ask whether a new period starts at the default; report where it starts (`pvd_waves.py carry NAME`). A relit market with no fresh usual price rests base for ~1 h (cold start) before its tiers apply.
- **The 11/11 miss** (history.md): relit 2028 markets listed under the old-wave lock rested nothing while the texts said "greenlit"; nothing compared the list with Kalshi. Now: every listing is stamped within a run; relight alerts say "listed", never "greenlit"; the dark check verifies.
- **darkcheck** (pass 9; the 24/7 check's STEP 0b re-runs it if pass 9 goes 40+ min stale): every live entry 20+ min into its listing is two-sided / one-sided / dark on Kalshi, each dark one with a reason (on purpose, held, the old-wave lock, the bot's own, unexplained). It ALERTS only on darkness seen at two checks 10-45 min apart: a market still under the old-wave lock after `--act`'s try, or WAVE-WIDE (100+ markets and a quarter of those checked). Jack 11/11: "stop false alarming". `--act` re-tunes a lock series' wave or adopts it into `w<MMDD>-adopt` after the auto preflight. For one-sided markets and per-side reasons, use `whydark`.
- **Kalshi's Thursday pause sets the dark check off.** Kalshi stops trading every Thursday 3-5 AM ET (08:00-10:00Z since DST ended; `GET /exchange/schedule`), and the bot logs each pause in `run-logs/incentive-mm/exchange_pauses_<date>.jsonl` (shard 0, `trading_is_paused`). The dark check doesn't read it, so it TEXTED "DARK, WAVE-WIDE" on 11/12 08:46Z (1,676 markets) and 11/19 08:47Z (1,204), and again 11/19 10:02Z (21 strikes still re-placing after the 10:00:48Z reopen). A wave-wide dark text on a Thursday 08:00-10:30Z is the pause: check that file and say so. Holding the check through a pause and ~30 min after is a tool change, offered 11/24 (Jack's word); the next pause is Thu 11/26.
- **Bait watch** (pass 10; Jack 11/11: "Be extremely careful for baiters, notify me when something suspicious occurs", "Just cover market wave"): TEXT + email on a bait-fingerprint stop or a 3rd sweep trip in 30 min in one event; EMAIL on a toxic halt, a 2nd sweep trip, or a flash (a better price shown and pulled 3+ times in 60 min on one side). A flash on a fair-gated ladder strike is noise (section 9): 11/21-22, 36 emails on the S&P strikes, 0 fills. Dropping those or rolling them into a daily line is a tool change, offered 11/24.
- **A program jump that is a new wave the check listed:** the relight head reads "= new wave NAME, N mkts listed" and sends no second text.
- **Held over budget (12/02, Jack "Yes, both"):** the scan takes relit markets by ROI up to its budget and holds the rest ("N over budget"). On 11/25 05:00Z the R primaries' relight listed 162 and held 94 (budget $400k), the alert said "0 mkts denied", and the passes that held them again ("taking 0 ... 94 over budget") were never read: 50 listed only after a hand budget raise ~8 h later. Now relight_watch keeps each wave's latest held count (state `held`), the head says ", N held over budget" (or "N mkts held over budget, none listed"), a "Held because" line names the budget, and a held count that changes to a nonzero number alerts once even with nothing listed (texted at 100+). The fix: `pvd_waves.py set NAME budget N` (Jack's word), or wait for an ending period to free room.
- **The relight alert's wording (beb9966; Jack 11/18, "why denied" -> "reword the alert"):**
  - The head reads "RELIGHT: N events (M mkts) listed (~$X/day), D mkts denied". The $/day is the LISTED markets'; before, it sat after "denied" and read as the denied ones' value.
  - "Listed because" says the bar is $1.10 by the period end, not "/day", and how many listed only sized up.
  - Each denial reads in words: "under the $1.10 bar: their share of the pool at the wave's size (or even sized up to Nx its bank size) projects under $1.10 by the period end (Kalshi pays nothing under $1 a market per period)". `relight_watch.py` reads the bar and the size-up count from the scan's line.
  - When Jack asks "why denied", read the strikes' books: the walls, our share at the wave's size, and the size that would clear.
  - **"split unknown N" re-counts an earlier pass (cause not traced):** 11/19 19:27Z texted "238 markets listed" when 10 were new, with "(+228 mkts no longer on the list)" while all 228 were still listed; also 11/18 21:48Z (12) and 11/22 05:28Z (3). Those N are still on the list: check `waves-task.log`'s `taking` and `WROTE` lines. The suspect is `relight_watch.py`'s unsplit path (a `WROTE` with no `taking` line under its label). A fix was offered 11/24.
- **The 24/7 check** `market-wave-overnight-check` (every 20 min, around the clock since 11/11; Jack: "run throughout the day"): pause file -> `relight_watch.py` (+ alert) -> darkcheck freshness -> `wave_detect.py --update-state`; exit 3 runs this skill in auto mode (sections 0-8); exit 4 or an error notifies only.
- **"KL pvd-scan"** (:07/:22/:37/:52): the election-mode scan (no wave budget; unchanged by the per-wave budget).
- **Before Jack sleeps:** what stops when; what may be added; cash on each shard; which switch files are on; what protects the waves (1.2, passes 8-10); how to turn one off (`pvd_waves.py stop NAME`).

## 15. Post-mortem (next morning, or at a short wave's end)

- **Pick-offs:** `pvd_waves.py pickoffs all --hours 30 --json <out>`; ET day 05:00Z-05:00Z; adding fills only; marked with our orders out (to the fair on type B); the tape +-2 h around each fill: bait, sweep, news, or a restart rejoin.
- **Net by series:** est x 1.15 + trading, at the last trade and settled where decided.
- **Pacing:** `pace NAME --json`: how many paid ($1+), how many ended under $1 at what size; the measured share vs the model's at each multiple.
- **Competition:** our share and others' contracts at our levels before vs after each size-up.
- **Scaling:** own contracts and est $/day per 5 min from the cycle logs; each change's median 30 min before vs 15-45 min after.
- **Fills and cash by price band;** open P&L by fill time.
- **Update** the wave's memory file, `history.md`, and this runbook.

## 16. Sports (type E)

The playbook, the shapes, the bot's sports families and the worked example (the NFL LADDER / ESCALATOR waves, 9/24-10/20) are in `sports.md` beside this file. In brief:

1. **A family or Jack, never the list.** A sports series reads `MEMBER`: its family's rules quote it, and you check that the family is fit for the batch (`sports.md` section 4). Or it reads `CHECK`: Jack's call, with the checklist there. Nothing sports goes on the wave list.
2. **No fair, no player props.** The 10/03 Robinson escalator (6c to 45c overnight; 400 bought at 40c against a 5c fair) is what following the bare touch does on a prop book. NFL props have quoted inside `nfl_prop_fair`'s band since 10/04. No other league has a fair.
3. **The clock is the league's schedule.**
   - Cut off at the scheduled start, read from ESPN: Kalshi's dates run hours past kickoff.
   - Out 90 min early where a player who never plays pays $0 (the fantasy ladder; the inactives post then).
   - Season props are out while their league plays, and out for good once their round is decided.
   - Nothing rests in-game.
4. **News holds the whole team for 15 min, and a missing read stands the market aside.**
5. **Cash comes before size.** A ladder ask locks ~95c a contract, so the family's asks follow shard 0's free cash ($3,500 on, $1,500 off). Baseball, basketball and tennis need shard-3 cash: without it the MLB MVPs rested nothing for two days.
6. **Report each slate:** credits against fills at settlement value (props settle scalar), our share of Kalshi's pool, and paid against the estimate (escalators paid 1.6-1.7x the estimate). Expect other makers to dilute us within hours, and programs to stop without notice.

---

## Talking to Jack

- **Cash per contract, by side:** "sides tying up 90c+". **Multiples against the base:** "20x -> 30x".
- **Margins and limits:** give the whole gap on each side -- the base + the vol cushion + the weekday term, e.g. "bid <= 48c / ask >= 54c on a 51c fair" -- never just the base (11/15: "wdym?").
- **Options:** numbered, with $/day and $ at risk, the recommended one first. Short replies approve exactly what was offered.
- **Measured vs model:** say which every number is. Never "model: enough" (11/14: Jack: "you said there should be 270+57+33+11+11 strikes over $1").
- **First-hour rates are ceilings;** other makers arrive. Name the wave by date and theme ("11/11 · Senate/Gov nominees"), never a bookkeeping wave as a new one.
- **Pick-offs:** in $ marked to the book with our orders out, each with its mechanism (bait, sweep, real move, restart).
- **Commits:** only on "commit". Quote him in commit messages and list notes.
- **"What's coming?" / "any waves tomorrow?":** `wave_detect.py --upcoming --preflight` (no `--update-state`), then each window: when (ET), what would be greenlit, held for him (a NEW shape: say so) or relit, preflight now. Kalshi usually lists a start about a day ahead.
- **"Check that all N pace above $X / hold X% share":**
  - Answer on the 15-min mean (the dash since 5265a34, `pace`, or the cycle log's `est_frac` averaged), never one cycle -- he pasted a one-cycle "25/93 under $1" on 11/18 and asked "is this accurate".
  - Give the count that meets it, then every miss by class with an example and what would fix it.
  - If he names a time ("check again at 21:45"), schedule it and report at that time.
  - Right after a size or tier change, say the sizes are still landing and when the read is fair (~25 min).
- **"Why did the rewards drop?":** on a Sunday, the weekend programs ended at 00:00 ET (section 12); on a Thursday morning, Kalshi's pause (section 14). Check those before the bot.
- **"Didn't I fix this?":** check `git log` for the fix before saying a gap is open. On 11/24 the NH-MKEL round trip was first described as unguarded, but f748498 (the 40% line) had shipped three days earlier.
- **"Why denied / why one-sided / why isn't X quoting":**
  - Classify every side by its first reason, with the numbers: `whydark`, plus the bot log's `earn-only` / `join wait` / `off-usual size` lines, plus the fair and the walls.
  - Say which reasons protect him (the fair clamp: the side would trade through the fair) and which are friction (a guard on a side 10c+ from the fair).
  - His follow-ups are short and literal ("0c edge is ok", "extend to 15c"): build exactly that, with a kill switch.

## Open questions for Jack (as of 11/24; closed ones in `history.md`)

1. 1c bid / 99c ask edges for crypto tail strikes worth under 1c (offered 11/14); ranking dark sides by $/day in the placement queue (offered 11/14).
2. A wave-level loss stop (e.g. -$500 in an hour of pick-offs) in the bot.
3. The clamp on every side always (+$263 replayed, lags real moves ~3 h).
4. Hard-cap crowded cheap sides at the 1,000 target; roll back the <= 5c doubling on 2028.
5. A per-series skip for a noticed upcoming wave, so it stays off at its start (today: the "pause overnight" text, or `stop` right after it lists)? (offered 11/14)
6. The 24/7 check's prompt still says its needs-you alert "emails, never texts": since 11/14 `wave_alert.py` texts a NEW shape (it decides; the prompt's note is stale but harmless). Updating the prompt is Jack's word.
7. KXYTVIEWSHIGH (YouTube highest daily views, 140 markets, $1,000/day, from 11/15 16:00Z): NEW, held; recommended off.
8. USD/MXN's dark spells (Bitso's wide book refused twice 11/14-15): a second source, or accept them.
9. A per-coin jump-hold trigger (HYPE held 30% of 11/14-15, BTC 8%): measure what the holds avoided first (offered 11/15).
10. Non-NFL sports ladders / escalators (NBA, NHL, MLB, college) are admitted by name with no fair. Block those leagues until a fair exists? (`sports.md` section 7, gap 1)
11. If the NFL ladder programs return: pull escalators 60 min before single-game kickoffs, put the sniper's data-gap guards into the IMM's gate, and lower the bid cap on reward-inflated books (`sports.md` section 5.4).
12. NFL single-game members (H2H, auto game families) need the ladders' ESPN roster read, so with no ladders listed they rest nothing. Give them their own read? (`sports.md` section 7, gap 2)
13. Hold the dark check through Kalshi's Thursday pause and ~30 min after (offered 11/24; next pause Thu 11/26 08:00Z).
14. Drop the bait watch's FLASH emails on fair-gated ladder strikes, or roll them into one daily line (offered 11/24).
15. Fix the relight text's "split unknown" re-count (offered 11/24).
16. Take the Mark Kelly state markets off the 2028 wave (offered 11/22): 3 base-size round trips since the 40% line, -$31.80.