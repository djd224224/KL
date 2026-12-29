# Market wave history

What each wave taught, with the numbers behind the runbook's rules (`SKILL.md` beside this file). Newest last. Memories with more detail: `imm-pickoffs-1107`, `market-wave-playbook`, `imm-statenom-sweep-1112`, `imm-fxmetals-wave-1113`, `imm-crypto-event-fair`, `imm-restart-diagnosis`.

## 9/24-10/20: the NFL LADDER / ESCALATOR waves (before the registry)

- **What:** Kalshi's per-game player props (ladders, escalators, fantasy ladders): 1,509 markets over 48 games of NFL Weeks 3-6, with $694k listed. The bot quoted them as a code family, allowlisted by name on 9/24, and Jack sized it up slate by slate (family x2 -> x5, then the hour part x3 -> x4, every hour).
- **Result:** $7,248 of credits (escalators $4,280, ladders $2,188, fantasy $780) against -$1,148 of fills at settlement value (173,111 contracts). Net ~+$6.1k, about 1.0% of the pool. By slate (credits / fills): Week 4 (10/1-10/5) $4,146 / -$394; Week 5 (10/8-10/12) $2,801 / -$777.
- **What it taught:**
  - No player props without a fair: on 10/03 the Robinson escalator bid followed a dislocated book, and 400 were bought at 40c against a 5c fair (-$160).
  - The contracts' non-participation clauses set the cutoffs.
  - Other makers diluted our share within hours (10/06).
  - Our bids lost 2.1c a contract while our asks made 0.3c.
  - The last hour before a single prime-time game lost.
  - The programs stopped without notice after 10/12.

  Full account: `sports.md` section 5.

## 11/04-11/06: the first waves

- **11/04 post-vote election wave:** ~5,300 programs, ~480 markets quoted (memory `imm-post-vote-dead-books`).
- **11/06 2028 election wave:** 1,827 programs, ~$64k/day of pools; first quotes 25 min after Jack's ask; ~1,880 markets over the night; est ~$1.6k -> ~$6.7k/day after tuning. The 11/07 House sweep tied up ~$7k of cash in 20 min (memory `imm-2028-election-wave-1106`).

## 11/07-11/08: the pick-offs (Jack: "the pickoffs yesterday were unacceptable")

**Every wave fill since 11/04** (forensics 11/08 15:16Z, marked to the external book or settlement): 379 fills, 106,056 contracts, net -$4,094; the losing fills alone -$6,033. By wave: 2028 election 201 fills -$4,561; 11/04 election 164 fills +$553; political 11/06 13 fills -$60; w1108-mixed (KXCCLA) -$26.

| Mechanism | Fills | Cost | Example |
|---|---|---|---|
| Jumped or walked thin book (BAIT) | 19 | -$3,653 | The House night 11/07 22:00Z - 11/08 04:00Z: 94 fills, -$3,818. AZ08-R ask 1,819 @61 (-$550), IL16-D bid 1,783 @33 (-$509), IN04-D bid 1,274 @40 (-$459), AR03-D bid 4,667 @12 (-$371) ... |
| Real repricing at the usual price | 71 | -$550 | ACA subsidies 2,025 @87, Medicaid work 1,519 @50: cheap-tier multiples before a pin |
| Cross-market sweep of 90c+ sides | 32 | -$352 | 11/07 16:18-16:32Z: 21 markets, 6,900 of our contracts |
| Halt-restart rejoin | 7 | -$89 | OH08-D bought 5,452 @14 (usual 8-9) at 03:34Z |
| One-event auto-listing | 1 | -$26 | KXCCLA-28JANALBD: an x3 cheap tier rested 600 @ 8c, 580 filled, marked ~3c |

- Outside the waves the same day: Grammy nominees (BPDGP-SHE 300 @68 over a 20c bid, $114) and the strait weeklies ($274, YES bids as the counts fell; the toxic rule caught one step of a slow slide).
- 30-minute mark-outs MISLEAD on these books: AR03-D read +$840 at +30 min and -$371 later.
- **The bait recipe:** (1) a 690-5,000-lot taker sweeps our capped 1-lot side (the PROBE: 11 of the 24 worst fills had it 8-56 min before); (2) a ~200-lot appears 9-37c off fair or walks 1c at a time; (3) our closing rung followed the touch outside the limits; (4) the next tune's uncapped re-anchor + flip-through made it full size at the bait price (1,000-3,700 contracts; AR03-D 7,595); (5) a taker trades almost exactly our size, the bait is pulled, the book reverts.
- **Nothing alerted.** Found because Jack asked for a dashboard refresh at 02:28Z; the $2k loss halt fired at 02:54Z after 11 of 13 fills; rewards over those hours ~$630.
- **Halts were not the bait defense:** on the 13 baited markets the sweep breaker would have stopped 1, the toxic halts 0; the 11/07 "at most about 3c a contract" estimate was wrong.
- **The defenses built, replayed on the $6,033 of losing fills:** close clamp (+$348 on top), off-usual size ($3,041), re-anchor cap ($3,003), join wait on penny and 0.1c books ($1,160 + $1,226 borderline), lone-ref guard on waves (logged "would stand aside" before every House bait), together $4,619 of $6,033 with the clamp. "Off means zero" (1b58188): no side rests a 1-lot probe. No preset 90c+ cap (Jack: "dont preset that").
- **Two auto-listed overnight batches were turned off:** w1107-mixed ("Turn off the wave you just greenlit"), w1108-mixed ("turn off KXCCLA and anything like it") -> the 5+-event rule, the info-risk screen, the gates.
- **Switch files that night:** HALT 04:07Z 11/08 ("Turn off bot"); bot-wide UNWIND_ONLY 04:27Z, waves exempted 05:01Z; UNWIND_ONLY off 14:07Z ("unwind only was meant for the 'market-wave', not IMM bot"); UNWIND_ONLY_WAVES 14:27Z ("wave unwind-only but at breakeven or better").
- **Daily-loss halt** $2k -> $4k -> $5k -> $6k -> $7k -> $8k over 11/08 (6e9b248). Net halt off (aa46d3b) after it tripped on marks that included our own quotes; P&L today marks without our orders since 0393404.

## Measured on the 2028 wave (11/06-11/08)

- Elasticity of rewards to contracts: 0.06-0.09 on <= 2c raises, ~0.3 on 2-70c, 0.87 on "everything x1.5". The <= 5c doubling realized ~$0.3-0.7 per $1k against $3.66 predicted. Overall: contracts 15x, $ at risk 2.7x, est $/day 1.5x.
- ~$4-7/day per extra $1k at risk; over-90c sides the worst ($3.65/1k) and held nearly all fills and cash.
- 0 fills at 1-2c in ~28 h; the pick-offs were all at 12-80c.
- `pvd_marginal.py` matched the bot on 91-98% of markets; raises realized 55-75% of its prediction (10-20% at <= 5c).
- Near-term markets (outcome within ~6 months) produced the largest positions: 11/07, 14 pinned at 300.

## Closed gaps (from the 11/08 list)

- The closing-rung exemption (the reducing side followed the bait at any price): closed by the close clamp (340fbe9).
- The 1-lot probe: closed by off-means-zero (1b58188). Of the 90 wave fills of 5 or fewer since 11/04, 75 were 90c+ 1-lots.
- The lone-ref guard (dry): ON for the waves (3032ea8).
- Legacy pass 4's 11/07 settings on a relight: passes 1-5 retired 11/11 (registry waves on the default preset).
- The marks bug for the halts: closed by 0393404.
- UNWIND_ONLY_WAVES disqualifying new waves: scoped to existing waves (3032ea8), then held-only (470df6c).

## 11/09: w1109-control (a hand-named one-off)

KXCONTROLS + KXCONTROLH 2030 (4 markets) were quoting 120 as Elections members; Jack: "Yes, 200 a side". The wave check would never list it (FEW, MEMBER): a hand listing on Jack's word.

## 11/11: the 2028 relight (w1111-elec2028)

- **The miss:** the 2028 programs relit at 05:00Z for a week; passes 2-4 re-listed 724 markets with no `wave_added`, so UNWIND_ONLY_WAVES kept every flat one dark (1 of 724 quoting); the overnight texts said "247 / 209 / 199 markets greenlit"; wave_detect called the series LISTED, so the skill never ran; nothing compared the list with Kalshi. Jack: "ELI5 why market-wave didnt autoquote last night" -> "yes build all 3. make no mistakes, this is serious. if the 2028 previously quoted markets get relit, they should be quoted. if new 2028 markets come online, they should be quoted. only the markets with positions should be on unwind mode."
- **Fixes:** the registry wave w1111-elec2028 (12:13Z, "Yes, at 200 a side"; 722 of 723 resting by 12:17Z); `UNWIND_WAVES_HELD` (470df6c); passes 1-5 retired into w1111-w28 / w1111-pol; darkcheck (pass 9); relight alerts say "listed".
- **Found on the way:** 239 ended entries still carried no-halts, keeping the series in PVD_NO_HALT_SERIES (cleared by hand). The scan's old 3-97c test had dropped every 1-2c side, so 191 previously quoted primary markets relit unlisted; the scan now judges a market at the wave's own tiers ("should quote larger size if <=5c, otherwise if still under the $1.1 bar then yes dont quote it").
- **Pacing at go-live:** 130 of 723 short of $1.30, 129 of them crowded 5-50c primary candidates at ~1.4% share -> bank max 300 (Jack "yes"; 192 markets raised). 37 KXPRESSTATE sides one-sided under the lone-ref guard (a single maker at the touch on both legs, the rest 20-90c away).
- **The twin check** (Jack 12:35Z: "make sure the quotes on each side make sense relative to each other. that should also help prevent baiting"): built, replayed ($736 of the 2028 losers re-priced; the House-night baits moved both legs together, so most got past it), deployed 6fbad53.
- **KXJEFFRIESFIRST stop:** a pause alone left the 92c bid up (a decided side ignores the band): pause + side cap 0.
- **The dark check's false alarms:** 17 settled markets (fixed: Kalshi status), a sweep breaker's 10-min hold (fixed: the bot's holds), then "stop false alarming": only darkness seen at two checks.
- **Held positions:** 145 of 246 held wave markets had no closing order, nearly all by design (decided midterm markets ride; 1-4 lots); 3 small shorts had no valid price (Jack: "Leave them").
- **Rate:** ~$326 -> ~$779 -> ~$452/day over the next day (competition).

## 11/11: the Senate/Gov nominees (w1111-statenom)

- **Auto-listed** by the 24/7 check at 16:08Z: 9 FIT 2028 series (Senate / governor nominees, state row offices), 654 markets, ~$27k/day of pools.
- **440 of 654 dark at first:** the 9 series weren't election-family members, so the bot's entry screen dropped 225 long shots (`extreme_mid`) and wouldn't bid 1-4c; `enroll_new_series` had skipped them because the list made them "allowed". Fixed: merged into election_extra_series.json (16:31Z), then `allowed_by_wave_list_only()` enrolls Elections series a wave lists. Side effect: unlisted markets of those series can quote at x2 once dated (Jack: "No leave it").
- **The relight email said "+803 programs, 0 listed":** that was this wave; relight_watch now names new waves.
- **Size-ups (Jack's words -> tiers):**

| Time (Z) | Jack | Tiers after | Note |
|---|---|---|---|
| 11/11 22:06 | "1.5x everything <=15c on the 2nd wave today" | 2:15,5:7.5,15:1.5 | "<= 15c" covers asks at 85c+; 630 sides; cash ceiling $16.9k -> $25.3k |
| 11/11 23:23 | "1.5x size <=30c on first wave, 1.5x size 5-30c on second wave" | 2:15,5:7.5,15:2.25,30:1.5 | "5-30c" = above the 5c tier (the 11/07 "5 to 15" convention) |
| 11/12 02:05 | "1.5x size 2-30c on 2nd wave" | 2:15,5:11.25,15:3.375,30:2.25 | 65 sides held at base by off-usual |
| 11/12 02:13 | "Actually 2x instead of 1.5x on <=30 on 2nd wave" | 2:15,5:15,15:4.5,30:3 | replaced the step; asked about <= 2c |
| 11/12 02:34 | "Yes, double them" | 2:30,5:15,15:4.5,30:3 | 41 bid sides 3,000 -> 6,000 |
| 11/12 02:58 | "2.5x the 5-15c on 2nd wave" | 2:30,5:15,15:11.25,30:3 | 282 of 365 sides held at base by off-usual (long-shot bids rose 1-4c -> 6-9c); "why only avg 556" = that; ~2,150 by morning |
| 11/12 12:57 | "1.25x 30-70c size on2nd wave" | 2:30,5:15,15:11.25,30:3,70:1.25 | +25% sits inside the 20% amend tolerance: lands at re-placement |

- **Competition, not bait:** the rate fell ~$4.4k -> $1.3k -> ~$0.75k/day; other makers bid the long shots above or with us (7,499 @ 3.1c, 129,765 @ 2.8c).
- **The 11/12 sweep** (Jack: "Am I getting baited? A bunch of fills just happened"): 3:08-3:29 PM ET (+3:44) one seller took the whole top bid level from every maker in 18 KXSENATENOM markets, a state every 20-60 s (15,655 @ 35c TN, 8,596 @ 85c NV, 7,741 @ 82c KS). Our 17 full fills of 200-300 + 2,071 @ 9.7c PA: 6,321 contracts long, ~$3.3k, -$130 at 4 PM, -$256 by 5:37 PM as more selling came. The per-event sweep breaker fired on every fill but the taker moved on; the dry group breaker saw it after the 2nd fill (+$117 if on). Jack: "Yes, after the 3rd fill and hold for 20min" (76d9201), then 11/13 "change the 20min pause to be on the 2nd fill" (25cbd54).
- **Late pick-off emails** ("Why are these emails coming? are they delayed?"): sweep fills crossing the bar hours later in the 6 h lookback; the fill time is now in each line. Three of them tripped the series: KXSENATENOM pinned at 200 a side at 01:30Z 11/13.
- **News risk:** KXSENATENOM-TNR-28 waits on Blackburn's Senate appointee; one announcement moves 12 markets; blocking the event was offered, unanswered.
- **Unwind policy:** "are you trying to unwind all positions across waves? is it only at breakeven or better?" -> "unwind, doesnt have to be at breakeven but dont lead" (85a5d8e: the outside price, at most 5c past usual or at cost where further, never leading; what-if -$3.0k realized, already marked). Closing orders dropped for ~16 min at a slow restart (13:05Z 11/13) -> "Yes, keep them" (95eef3b).

## 11/13-11/14: FX + metals after economic events (w1113-fxmetals)

- **What lit:** 3,670 programs at 18:01Z 11/13 to 05:00Z 11/15 (3,169 after-economic-events: metals, six FX pairs, crypto, yields). The wave check had called metals NOT LIVE, FX / crypto CHECK. Jack: "should i quote the 'after economic events'?" -> the weekend-only rule -> "Do it".
- **At go-live:** +$100k budget listed 807 of ~2,469; 27 selected (the DDMONYY date misread; 146 `event_start_overrides` rows fixed it, then `datefix`); 174 tails screened out (fixed 38f07e9 + 0f12693); the resting cap 7,128 of 8,000.
- **No fair:** "Are there Fair value calculated on these markets?" -> 84 of 1,002 orders 5c+ wrong side ($1,602 if all filled); the one fill (sold 180 @93 on USD/JPY > 156, worth ~99c) marked +$56 by the pick-off watch. -> `wave_fair.py` from Friday's close, then "Can you get the 24/7 prices on these markets to calculate fair?" -> Hyperliquid / Kraken / Bitso moves. 0 of 650 wrong-side after.
- **Capacity:** resting cap 8,000 -> 12,000 (38f07e9); the bot's own-orders read stayed at 8,000 and doubled 3,462 sides for ~2 h (757614b fixed it: 1,000 a page); placement cap 1,000 -> 1,500 (e403df0, Jack "Yes, 1,500") after "placement cap isnt for refreshing orders right?" (it is: renewals use most of it); dark sides first (60c237d); a deferred size-up keeps its order (53c816d).
- **The $1 floor:** "what % of market wave is pacing below $1 threshold" -> 76% (1,500 of 1,985) at 03:51Z. "size them up and report back" -> multiples via `--size-mult-file`; the 04:00Z pass started before the change and wrote the old sizes back at 04:02Z (-> the pass lock). "tighten to 2c. and then 2x any falling short of $1, and then stop quoting the rest" -> "actually go up to 5x every market" -> "and like prior market-waves, bank as much size early to be safe". 05:21Z: 82% of quoting markets projected $1+, ~$3.3k/day.
- **The off that wasn't:** the 341 markets set to 0 kept resting 40-80 a side (`"size": 0` = the bot's default 40); fixed in the tune (both sides 0).
- **Collateral:** at $1M the standard-ladder model refused 150 other markets (offs free nothing) -> "Raise budget from $1M to $3M, make sure don't lose quoting time" (ea5e796; 8,640 orders adopted in 54 s).
- **Competition:** others added ~25M contracts 05:30-07:00Z against our 5M (5:1); median share 8.8% -> 6.3%; rate $3.5k -> $2.5k/day. A 10x lift for the 864 off markets was costed by cost bucket -> "Keep them off".
- **Single-cycle shares mislead:** "some pacing <$1, if true then those should stop quoting" (13:42Z) -> judged on the average share since the size landed, uptime-weighted: 326 more off (1,190 total), 13 topped up, ~7 borderline kept; 1,228 quoting at ~$2.2k/day.
- **Result to 13:51Z:** ~$1,224 banked, 1 fill.

## 11/13-11/14: crypto after-events strikes (w1114-cryptoev)

- **Before the wave:** non-fleet crypto series quote NO only at 5x (c4c6bff, "besides the markets the crypto bot quotes, all other crypto markets are fair game"); a cash cap built on the wrong premise was removed ("kalshi doesn't hold cash for resting orders"; c725418). "you can quote both sides on these, built around fair value" -> `crypto_event_fair` (1442295); narrowed after other makers moved their walls in around the fair (6449598, "Yes, narrow it").
- **The wave:** "allow it to quote like market-wave" -> w1114-cryptoev at 02:47Z on :8783 (the crypto page). At +$100k it listed 0: $611k of other waves' scan adds were live (the shared budget) -> +$400k with Jack's yes; 224 of 544 listed.
- **Wave books:** "why is it leading on one side and sitting outside of rewrd earning range on the other side? it should function like the other market-wave books" -> 20aca4e (no fair lead on listed strikes). Asks lagged behind the 5c-a-run limit walk -> "yes, use the fair" -> 28837b4 (limits from the live fair every cycle): two-sided 277 -> 483.
- **Sizing:** "double size on the markets that would get them to the $1 threshold" -> 2x pins; "dont rest base size for the first hour, allow them to go up to 400" (1f68841); "go up to 3x" -> "actually change the 3x to 5x"; "after these increases, stop quoting markets still pacing <$1" (e4dd1f4, the stop file). Measured at 04:55Z: 45 of 108 pinned strikes at $1+ ("you said there should be 270+57+33+11+11 strikes over $1"): the model ignored the 1,000-contract scoring window and other makers' size; the stop was changed to two reads. "like prior market-waves, bank as much size early to be safe" -> 1,500 a side until $1.30: 469 of 498 at $1+. The 38 never-listed strikes under $1 -> "Stop them early".
- **Restarts:** 8 in one night from other sessions' deploys; reads within ~15 min of each ran low.
- **Shard 2:** $1,140 free while the wave's "if everything filled" was far above it; Jack moved $1.5k from shard 0 (02:58Z).
- **Result 12:50Z 11/14:** ~$405 banked, ~$1,356/day, every quoting strike pacing $1+, 57 stopped, 0 fills.

## 11/14: the upcoming-wave notice (pass 11)

- Jack: "market-wave skill should also scan upcoming rewards markets and callout if a wave would be greenlit so i have advanced notice". `wave_detect.py --upcoming` + `wave_alert.py upcoming`, pass 11 of the relight task.
- First read 18:53Z: 1,217 upcoming programs (1,155 markets starting within 72 h, 20 start windows; 824 of the 1,206 upcoming markets were next periods of markets paying now): no wave. KXYTVIEWSHIGH (FIT, 140 markets, 16 events, $1,000/day, 11/15 16:00Z) was alerted 11/08, so its start won't re-trigger. A trial with that alert removed: preflight PASS (15 checks); the notice read "UPCOMING WAVE Sun 11:00 AM ET (in 21 h): 16 events would be greenlit, 0 denied (140 mkts, $1,000/day pools)".

## 11/14: known shapes and the type B relights

- Jack, on holding KXYTVIEWSHIGH back: "yes for upcoming new shapes, notify me and it's my call so dont default to turning it on e.g. KXYTVIEWSHIGH. but default to running the wave for elections, after economic events, and things of similar shapes to what's been run on waves so far".
- `wave_detect.py`: `KNOWN_SHAPES` = Elections, Politics (the categories of the waves he ran and kept; w1107-mixed / w1108-mixed, which he turned off, don't count). A would-be FIT / NEAR in any other category is `NEW`: needs-you, texted (wave_alert), never auto-listed. A known shape settling on a live feed (the bot's `SCAN_LIVE_SOURCE_KEYWORDS`) is CHECK. LISTED now means the list or an ENABLED registry wave whose stop cap hasn't passed: the series of the two turned-off waves had read LISTED forever (7 such series in that day's upcoming and live checks moved to FEW: no alert either way).
- The gap it closed: both after-economic-events waves were capped at their first program end (05:00Z 11/15), so pass 7 would list nothing of a later batch while the detector called it LISTED: the next weekend would have gone unseen. Now w1113-fxmetals has `window fx-shut` (lists only Fri 5 PM - Sun 5 PM ET, each entry stopping at the reopen) and w1114-cryptoev no cap; `wave_fair.py` rolls its Friday close each weekend (Kalshi weekly settlements reproduce 11/13's metals exactly, Yahoo's last bar the FX within 0.024%; a close more than 0.5% off its 24/7 source is refused: 11/06's copper read 1.06% off).
- Pass 11 also gives advance notice of a registry RELIGHT over the bar (exit 5, email; text on a preflight FAIL), and of a NEW shape (text, preflight as if he said yes).
- Checked side by side on live data: the upcoming scan differed only in KXYTVIEWSHIGH (FIT -> NEW) and four w1108-mixed series (LISTED -> FEW); the live check over the 4,784 programs since 11/13 only in three w1107-mixed series (LISTED -> FEW). The new fair matched the old to 0.01c on the same prices.

## 11/14: after-economic-events any time, with a fair

- Jack, the same evening: "after-economic events can quote anytime not just when markets are shut, but need a fair value". w1113-fxmetals' `window fx-shut` came off (no window, no cap) and its tune got `--fair-floor 0`.
- `wave_fair.py` weekday mode (FX and metals trading): priced from now on the last Friday close moved by the 24/7 source; time from now, with the Sunday gap only across a weekend; per-strike `margin_extra` = 2 sd of the fair's move over ~18 min; no fair within 12 h of a strike's measurement; `floor` 0 so a strike without a fair rests nothing; valid 20 min. Weekend mode unchanged (same 2,490 fairs to 0.01c on the same prices). `pvd_wave_tune.py` reads the file's `floor` and `margin_extra`.
- Pyth's live prices (the settlement source) need a key (401), so the weekday fair uses the venues. A simulated Wednesday: 2,097 fairs, 393 inside 12 h standing aside, staleness margin median 1.7c, max 8.3c.
- The weak spot: the fair refreshes every 15 min while the market moves; a bot-side live fair (the crypto strikes' 15-s refresh and jump hold) would tighten the margin. Offered.

## 11/14: the bot's live FX + metals fair (70d05b7 + d736cc4)

- Jack: "Yes, build it" (a 15-second live fair in the bot for FX and metals, like the crypto one). `fx_event_fair.py` + `incentive_mm.fx_event_gate` / `fx_event_wave_limits` (in `pvd_limits`): the listed strikes' limits come from the live fair every cycle; stale, jump-held, unclosed or (weekdays) 12-h-to-measurement strikes stand aside. Same model as wave_fair.py: 0.006c apart on the same spot; on live prices the 15-min file lagged it by up to 8c (USD/MXN moved 0.26% in 20 min).
- Jack (evening): "make copper and all metals/fx at the 2c margin". ff05c8b: `fx_event_fair.MARGIN` 2c for all nine series (copper had 6c, as its CU/USD feed runs 24/7); KL `wave_fair.py` the same (uncommitted). The vol-error term (up to ~6c at |z| = 1) and the weekday requote term are unchanged: median total margin ~5-6.5c on FX / gold / silver, copper 10c -> 6c.

## 11/14-11/15: the crypto wave after its first night

- **The drop after banking:** when bank-early went 1,500 at 05:09Z 11/14, `--no-drop` came off the tune, so a strike that banked $1.30 dropped 1,500 -> 300 a side and lost ~85-95% of its share (BTC's dropped strikes $174 -> $61/day; 215 of 483 had dropped by 17:35Z): ~$1.4k -> ~$0.6k/day. Jack: "Yes, keep 1,500" (`--base-size 1500`, 18:22Z).
- **Jump holds:** a 20:50-21:34Z selloff (BTC 65.4k -> 64.0k) held all four coins; 0 crypto orders rested at 21:31Z; the page read $0/day. Every 15 s read re-arms the hold while spot stays 1% off its 5-min range, so a slide holds a coin throughout. Jack: "Stay down for 5min instead of 10min" (fa0c63c, 21:50Z). 13:12Z 11/14 - 04:00Z 11/15: at least one coin held 36% of the time (HYPE 30%, ETH 19%, SOL 18%, BTC 8%); since 18Z the clean hours banked $50-55, the four most-held $5-23; $333 in 10 h against ~$520 clean, with 6 restarts 21:52-02:12Z.
- **The $313 scare (22:00Z):** holds, the page reading the bot's latest pass (~4-5 min behind, the first pass after a restart before the re-place), and books that widened 2c -> 5c after the drop with 145 asks behind the new touch, walked back by the join wait a step a pass.
- **Fills:** 4 in ~27 h: three ETH takes of 11-23 lots at 19:02Z (-$1.60 at the next fair); a 1,000-lot SOL T8300 01DEC bid at 9c at 21:58:09Z, mid-selloff, 6 min after a restart, its coin not held (fair ~10c then, 13.4c by 04:00Z: +$44). The page put the period (to 05:00Z 11/15) at $940 banked.
- **Jack kept the FX vol cushion** on top of the 2c base (11/15 ~02:15Z, "Yes, keep it") after "wdym?" on "the 2c margin": 76 of 1,141 resting off-floor FX sides sat at a limit the cushion set, a median 5c from a flat 2c's.

## 11/15: the Kelly run and what reached the ladders

- **The Kelly run (12:20Z):** a taker bought Mark Kelly YES at 2c in KXDPRESPRIMARY state by state (AK, CA, CO, CT, HI, IA, ID, 80 s): 1,600 contracts off our asks, -$24. Jack: "a bunch of mark kelly quotes filled across multiple events, why didnt that trigger a pause", then "build both, can you also cancel faster?" -> 736cc94: the candidate breaker, hit-name-first pulls, batched fast cancels.
- **The ladders' check (Jack: "does it have the recent protections just added on the mark kelly fills across events"):** none reached crypto or FX. `risk_group` had no group for a coin or a pair; the gates' stand-asides cancelled one order at a time as the quote loop reached each strike (BTC's 02:05:48Z hold: 128 orders over 95 s); `floor_auto` skipped crypto (no fair file). Jack: "build these to generalize into the market-wave skill" -> 2063782 (the fair hold pull; every wave series with no group its own group: replayed 11/06-11/15, 0 trips) and the wave tools (the floor check reads the bot's own fair; `set NAME floor_max_mult`; w1114-cryptoev on it at max 1, offs only; whydark names FX stand-asides).
- **The same day, another session:** 1fd880b "earn only" (Jack: "unless purposefully unwinding, no IMM should quote without earning").

## 11/18 FX relight: walls, the size-up to the bar, the first-hour offs

- **The relight (19:01Z programs, 19:18Z pass):** w1113-fxmetals relit 16 events (GBP/USD, USD/JPY, USD/MXN; 336 strikes, $17.57/day each, to 11/22 05:00Z). 125 listed, 211 "under bar". Jack: "why denied". Other makers walled every touch at 3-5c with ~80k contracts a side (16k-230k); at the wave's 1,000 a side (200 x the 5x tier) a strike earned ~1.2% of the pool, ~$0.70 by the period end. Near-dated events (11/25 Beige Book, GBP's 12/11 UK GDP) listed all 21; Dec 8/16/17/30 mostly 2-5 of 21. The alert read "211 mkts denied (~$84/day)": the $84 was the LISTED markets'.
- **Jack: "1.5-3x the size" -> 4c69bb8 + `set w1113-fxmetals scan_max_mult 2`:** the 20:02Z pass listed 201 of the 202 still denied (189 only sized up: x1 87, x1.25 56, x1.5 43, x1.75 2, x2 1); 194 two-sided within 4 min.
- **The first-hour offs (c30a81f):** the floor check's 19:33Z/19:48Z reads judged 99 listed strikes at the 300 a side the bot rests in its first hour, against 1,500 listed, and turned them off (5x of 1,500 is 7,500, not the 1,500 it modelled). Held markets are no longer judged; a one-off repair re-judged the 108 cheap-tier strikes those reads touched with the scan's model (99 offs back on at x1-1.75, 9 cheap-tier 5x ups back to x1-1.5); 17 UK GDP live-book strikes (fair reads) kept their ups; 2 of them went off at 20:02Z on fair reads.
- **Walls moved to 6-8c (20:15-20:50Z):** on 43 strikes the external touch went 3-5c -> 6-8c bids / 93-94c asks; past the <=5c tier they fell to the 300-450 base (~0.5% share), and the floor check turned 4 off at 20:46Z (21 more flagged). Jack asked "check again that 336 are pacing above $1.2 target" (135 were; 152 landing), then "yes, extend to 10c" (cheap tiers 2:10,5:5,10:5 at 21:00Z) and "confirming i have a fair value on this wave?" (yes: all 336 strikes in wave_fair_w1113-fxmetals.json, weekday mode, refreshed each pass, floor 0).
- **Jack: "reword the alert" -> beb9966:** "RELIGHT: ... listed (~$X/day), N mkts denied"; the bar is $1.10 by the period end (not "/day"); each denial reason in words, the size-up included.
- **Dash views:**
  - Jack: "give me a dash for this wave" -> :8782.
  - "why does it show nothing over 50c": the band is the COST per contract, and every resting side was the cheap side of its strike (max 43c).
  - "clearly show this data for the latest relit wave" -> the Latest relight tile row (4d59e4a).
  - "is this accurate -- 25/93 under $1": the pacing read one cycle, and 40 of 112 were dips -> the 15-min mean (5265a34).
  - "build into the dash how many markets are one sided vs two sided" -> the One side or both table (06421a0).
- **Third step-up (~22:40Z, 10-13c / 87-89c):** the rate fell from $260 to $155/day; 75 strikes were under $1 on the 15-min mean. Jack: "Yes, extend to 15c" (22:54Z), after being told each extension had drawn the next step.
- **Near-fair quoting modelled** (Jack: "model the near-fair quoting on this wave"):
  - $4,819/day alone at 300 a side vs $208 at the walls; $156-475/day once the walls match. The strikes had traded 2 contracts ever.
  - Jack: "No, stay at walls."
- **Fourth step-up (~23:10Z, 12-15c / 84-91c):** "why do i not quote both sides? arent they very wide gaps" and "a bunch of these markets arent even quoting" (MXN 12/16 T176000).
  - The one-sided loop: the join wait left the side behind the new wall, earn-only pulled it, and the off-usual cut held it at base. 465 of 499 guarded sides were 20c+ from their fair.
  - The fair clamp kept out sides within the old 3-9c margin.
  - Jack: "Yes, build it" + "also 1c of edge is enough" -> 8281473 (live 23:27:45Z; 2,180 tests OK). Then "let's try to get at least 2% share of each book and hit that $1 threshold".
  - 23:35Z: 306 of 336 at 2%+ (median 3.8%); 296 two-sided vs 264 before; guard lines on far sides 449 -> 1.
- **11/19 00:04Z, "Make sure bait guards are up":** every guard was confirmed on from the startup lines. All 38 one-sided strikes were fair-clamped:
  - 19 UK GDP 12/11 bids 9-13c OVER the fair; 13 MXN/GBP tail asks 4-9c UNDER it (both would trade through the fair);
  - 5 tail asks 0.4-0.7c past it; 1 ask at -0.1c.
- **Jack: "0c edge is ok" -> 13ffefe** (live 00:21Z, `=off` restores the old margin). T176000's limits went 89/100 -> 94/97 at 1c, then 95/96 at 0c.
- **00:41Z ("check again that all 336 are above 2% share"):** 313 at 2%+ (median 4.2%). The 23 under: 2 off, 2 one-sided UK GDP, and 19 with a side within 20c of its fair (off-usual still applies) or past the 15c tier.
  - Offered: `IMM_FAR_FROM_FAIR_C` 10c or a 20c tier.
- **Jack: "Yes, 10c" -> 32bd17c** (live 01:58:23Z, 4,440 orders handed over; 2,184 tests OK): `IMM_FAR_FROM_FAIR_C` 20 -> 10. A fill on an exempt side still sells 10c+ over, or buys 10c+ under, the fair. It covers the crypto event strikes too.
  - Before it went live, the 00:41Z "19 under" had mostly released on their own: 328 at 2%+ over 01:41-01:56Z. After it, 333 over 02:04-02:18Z (median 4.2%). Only 2 of the 73 sides 10-20c from their fair got bigger, and the 3 under were the UK GDP 12/11 strikes turned off. So the 10c guards the next step-up.
  - 2d23c19 (another session, 02:18Z restart) put KXINXEVENT on the FX event gate, so the exemption covers listed S&P 500 strikes too.
- **Jack: "dont overquote if unneeded to hit the target threshold" -> ae46e39** (`floor_trim`, on for w1113-fxmetals at 02:50Z): the floor check trims a market over its target ($1.50 and 2.25% share) down to it, on two reads. The first read flagged 199 of 319 judged strikes; the model put the first step at $266 -> $140/day, resting collateral $205k -> $116k. Many strikes held 12-18% share because walls had thinned in front of sizes made for bigger ones, and the floor check never lowered a multiple.
- **03:16Z the first cuts (186 strikes); off at 03:26Z.**
  - Measured: wave rewards $241 -> $151/day, resting collateral $162k -> $79k.
  - Share fell ~10x for a 4x cut on the 50-70k wall books (the model expected ~4x). 74 strikes fell under 2% and 21 projected under $1.
  - The 03:31Z pass gave 169 trims back; the other 17 had already been sized up past their old size.
  - Jack, shown that the 112 that held gave up $59/day to free $35k (~60%/yr on it): "Leave it off".
- **11/19 ~12:00Z, the walls at 16-25c / 75-84c:** 463 sides at 16-25c, 35 past 25c, and every strike had a side past the 15c tier. The floor check had held the wave anyway: 305 of 305 judged projected $1+, $265/day, 1.05M contracts resting. 66 were under 2% on the 15-min mean, and 22 were off.
  - Jack: "Up to 25c on cheap tier multiplier if needed" -> 5e2f061, the per-market tier reach (`floor_tier 25`, on at 12:24Z). A blanket 25c tier would have put ~$415k more on the books.
  - The reach goes only where the multiple can't reach the aim. A market the check turned off whose side now sits inside the reach comes back at 1x with it.
  - The 22 offs: 15 USD/MXN strikes deep in the money, off since 03:46-04:31Z. Their asks were fair-clamped (fair 87-99.99c, ask_min 88-100) and their bids sat at 20-25c walls past the tier. The other 7: 3 UK GDP 12/11 strikes at the money, 3 MXN strikes with walls past 25c, and GBP 12/08 T13475 (its wide side costs 85c).
- **11/19 11:53Z, USD/JPY 11/25 T16150:** our 825 bid at 17c filled 5 min after it joined the 16-17c wall. The book went to 2x12, and the pick-off watch flagged -$41 at the 12c outside ask and stood it down at 200.
  - The unwind-only switch rests one closing ask for the whole 825. Nothing rested 11:53:25-12:05Z: the sweep breaker's 10-min pull (the join wait's "rests 74c" log line is a computed hold, not an order; orders_2026-11-19.jsonl has none).
  - From 12:05Z it walked 38 -> 32 -> 28 -> 26c (12:08Z) and stopped at the live fair: spot 159.93 vs the 161.50 strike, 25.2c, so with the 0c edge it never sells under 26c. It went to 25c at 12:21Z as the fair slipped.
  - Jack asked "why is this unwinding at 74c": Kalshi shows our 26c YES ask as a NO bid at 74c.
  - At 25.2c the position is +$68; at the book's 12c, -$41.
  - Jack: "ok to unwind at worse than breakeven" -> ebf88f7, `UNWIND_AT_MARKET.json` naming T16150 (live 13:06Z restart). Its ask went 25c -> 17c at 13:08Z, joining the best 20+ lot ask; the book was back to 5x16-17 by then, so that was our cost.
- **11/19 ~17:25Z, Jack: ":8782 the P&L looks broken"** -> d6b19ea (all nine dashboards restarted 17:41-17:45Z). Three faults:
  - The Latest relight row read $0.02: at 17:01Z 439 new strikes (January FX events) listed on a period of their own, and the row took only the newest period, dropping the 336 still running since the 11/18 relight ($239 banked, T16150). It now covers every running period: 780 markets, $243 banked, net $136.
  - Two settled markets sat "open" at their last trade with realized $0.00: T15600 (180 sold at 93c, settled YES 11/16) -$10.80 vs -$12.60 paid; T13550 (10 at 2c, settled NO 11/17) $0.00 vs -$0.20. Both were still in cash held.
  - The chart's +$249 spike at 11:53Z: that read caught T16150 just before its first trade and marked our 825 at 48.5c, the mid of a 17 x 80 book (+$259.87).
  - Whole wave after the fix: -$120.05 = -$12.80 realized + -$107.25 open. T16150 stays at its 4c last trade (Kalshi's valuation) on a 7 x 15 book: at the bot's 11c mark it would be -$49.50. Asked last trade or the bot's mid, Jack: "Keep last trade". The :8782 history was restated to match (891 rows; backup `history.json.bak-20261119-pl`). :8774 also booked 2 settled markets (KXGOPFAVSEN AL13 -$8.00, KXTHUNEELECT +$16.66).

## 11/23: relights start where they ended (the relight carry)

- **What asked for it:** the pass-11 notice of the 11/24 FX relight (KXAUDUSDEVENT-21DEC262030 + KXGBPUSDEVENT-16DEC260300, 42 strikes, $17.95/day each, programs 11/24 18:01Z to 11/29 05:00Z). Both events are new to the list, so neither had a multiple. Jack: "also on relights -- size based on where those events ended. update market-wave skill according to that".
- **What a relight did until then:** a new event's strike started at x1 (200 / 300 a side x the cheap tier) and climbed through the scan's size-up to the bar (up to 2x), the bank step and the floor check. On 11/18 that took hours: 211 denied "under bar" at first, then the first-hour holds. A relit strike kept its own multiple at the tune, but the scan judged its listing at 1-2x.
- **Where the series had ended** (the multiples file at each series' last period end, offs and pins left out): GBP 11/22 median x5 of 252 on (6-15c sides x2.25, 1-2c x4.5); JPY 11/22 x5 of 211; MXN 11/22 x4.5 of 159; AUD 11/15 x5 of 72 on (182 of 254 had been turned off on 11/14); EUR 11/15 x5; CAD 11/15 x4.75; the metals x1 (5-7 markets).
- **Built:** `pvd_scan.py` CARRY + `pvd_waves.py set NAME relight_carry on|off` + the read-only `pvd_waves.py carry NAME`. On by default wherever a wave has a multiples file. Dry run for 11/24: AUD 21 at x5; GBP 14 at x5, 3 at x2.25, 2 at x3.75, 2 at x4.5.

## 11/23: the weekday FX anchor (USD/CAD dark all week)

- **Found while checking the 11/24 relight's fair:** `fx_event_fair.json` read "no close kept for the 11/20 22:00Z close yet" for KXUSDCADEVENT, three days after the close.
  - Kraken's USD/CAD book had fallen apart as FX shut. Hourly lows: 1.4236 (19Z), 1.3799 (20Z), 1.2700 (21Z), 1.2451 (22Z), 1.0433 (23Z), against ~1.431 all afternoon.
  - Its median of the four bars to the close was 1.39166, against Yahoo's 1.4339 (+3.04%), so the close was refused.
  - Right for the weekend, but the Friday close was the only anchor all week, so the bot priced 3,547 of 3,843 strikes (none of USD/CAD's 296).
  - AUD/USD wicked too (0.6439 at 22Z). Its kept venue close sat 0.146% under Yahoo's, so its weekday spot read +0.08% over Yahoo (~1c at the money a month out).
- **Jack: "Yes, build it"** -> `wave_fair.fx_anchors`: the median venue / Yahoo ratio over each FX pair's last 6 complete 5-min bars, kept as the week's close / venue_ref; no bot change.
  - First version: 3 bars. Its 22:16Z dry run took the 22:00-22:10Z bars, the 5 PM ET roll, where single bars ran 0.05-0.1% off (AUD -0.127% vs ~-0.065% all hour; MXN +0.104% vs ~-0.03%). Hyperliquid's GBP perp had 1 of the 3 bars (it skips untraded bars) and its basis stepped -0.10% -> +0.035% at 21:35Z.
  - So: 6 bars, at least 3 matched, the roll left out.
- **Live 22:19Z:** the bot's 22:20:02Z line read 3843/3843 strikes priced, USDCAD 1.4361 (AUDUSD 0.66341 -> 0.66286).

## 11/19-11/24: the S&P wave, the 40% off-usual line, alerts that misled

- **The S&P 500 wave (w1119-inx).** Jack 11/19 on the pre-trip vet: KXINXEVENT "Build a fair, then list" (a type B wave on the FX rules: 12 h stand-aside, 0c edge, turned on unwatched); KXEIACRUDEW "dont quote, realtime pickoff risk?". Then "use the FX size-ups on INX too, if necessary" -> `scan_max_mult 2`, cheap tiers `2:10,5:5,15:5`.
  - Built in 2d23c19 (bot restart 02:18Z 11/19: 3,276 of 3,276 event strikes priced, INX included): `xyz:SP500` on trade.xyz, vol 1.25% a day, `greater_or_equal` strikes, and the session anchor (the latest complete regular-hours ^GSPC 5-min bar and the perp's bar at the same start, within 0.5%). The perp's gap to the index at 4 PM: 11/13 -0.048%, 11/16 -0.083%, 11/17 -0.149%, 11/18 +0.056%.
  - 19:04Z 11/19: 228 listed of 238 (10 with no book; they listed at 19:18Z). Books 1x99: nobody else there. The relight text read "~$385/day" (the scan's model).
  - Pace (the floor check's reads, modelled): 19:18Z 197 of 202 judged at $1+, $116/day; 19:33Z 197 of 197, $195/day; 11/20 15:48Z $145/day, $164 banked, 225 at $1.30+, 2 raised to 1.25x; 11/21 15:48Z $123/day, $308 banked, 4 at the cap; 11/22 04:47Z $267/day, $456 banked, 179 of 179 judged at $1+ (37 held under their size by the bot that last evening).
  - 0 fills on KXINXEVENT 11/19-11/22.
- **The pump round trip, KXDPRESPRIMARY-28NH-MKEL, 11/21** (from `orders_2026-11-21.jsonl`, `fills_2026-11-21.jsonl` and the public tape):

| Z | Book | What happened |
|---|---|---|
| 06:45:03 | 3x4 | our bid 8,544 @ 3c |
| 06:46:43 | -> | a buyer took ~8k of asks at 3.3c across makers; the tape trigger pulled our orders |
| 06:47:04 | | 0.01-lot prints at 6.5, 6.6, 3.8, 3.7, 5.0c |
| 06:49:31 | 7x8 | our bid 8,037 @ 4c, ask 300 @ 8c |
| 06:52:51 | 7x8 | our bid 7,692 @ 5c (1.7c over the 3.3c usual: under the 3c line, so full size, the <=5c tier x15) |
| 06:55:40 | | a seller took 143 @ 7.5, 156 @ 5.2, 49 @ 5.1 and 6,652.05 of ours @ 5c |
| 06:57:30 | 3x4 | our unwind: 6,652 to sell, at the outside price |
| 06:58:14 | | a buyer took exactly 6,652 @ 3.5c: -$99.78 |
| 07:07:49 | | a seller across makers @ 5.7c: 1,912 of ours |

  - Kelly's national nominee market sat at 3c throughout. The 07:03Z round-trip alert (3c3c139) caught it. Jack "Yes build it" -> f748498 (bot relaunch ~12:56Z 11/21): the off-usual line is the smaller of 3c and 40% of one contract's cost at the usual price, outside the live-fair ladders. Replay on the 23 adding fills 11/18-11/21: it cuts exactly the two NH buys; at 12:51Z it cut no side on any of the 2,191 listed non-ladder markets.
- **Every primary round trip lost** (24 h, LIFO at our fill prices, before fees):

| Opened (Z) | Market | Leg | Closed | Net |
|---|---|---|---|---|
| 11/19 03:27 | AZ-MKEL | sold 300 @ 8.0 | 04:20 @ 11.0 | -$9.00 |
| 11/19 03:54 | PA-JSHA | sold 300 @ 9.1 | 04:08 @ 13.0 | -$11.70 |
| 11/19 05:13 | AZ-MKEL | bought 750 @ 12.0 | 05:32 @ 5.2 | -$51.00 |
| 11/20 20:01 | AZ-MKEL | sold 200 @ 5.9 | 20:43 @ 11.0 | -$10.20 |
| 11/21 04:13 | VA-WMOO | sold 300 @ 2.8 | 05:09 @ 6.2 | -$10.20 |
| 11/21 06:55 | NH-MKEL | bought 6,652 @ 5.0 | 06:58 @ 3.5 | -$99.78 |
| 11/21 16:50 | AZ-MKEL | sold 300 @ 6.3 | 11/22 03:30 @ 11.0 | -$14.10 |
| 11/22 07:11 | VA-MKEL | bought 300 @ 6.9 | 07:55 @ 3.9 | -$9.00 |
| 11/24 06:31 | NM-MKEL | sold 300 @ 3.4 | 06:45 @ 6.3 | -$8.70 |

  - 9 of 9 lost, -$223.68; 6 before f748498 (-$191.88), 3 after (-$31.80), all at 300 lots. Most come 03:00-08:00Z, when the bait watch also logs the primaries' 2x / 3x sweep trips (PA, AZ, VA, NH, NV, NM).
- **Kalshi's Thursday pause and the dark check.** `exchange_pauses_2026-11-12.jsonl`: shard 0 `trading_is_paused` 08:04:54-10:00:28Z; `exchange_pauses_2026-11-19.jsonl`: 08:00:12-10:00:48Z. The dark check texted "DARK, WAVE-WIDE" at 11/12 08:46Z (1,676 of 1,739 checked dark) and 11/19 08:47Z (1,204 of 1,346; "1203 dark with no reason on record"), then 11/19 10:02Z (21 USD/JPY 11/25 strikes on the bot's sweep hold while the book re-placed). The 11/16 20:32Z wave-wide text (409 KXDPRESPRIMARY markets) is not this; it was not traced.
- **Flash noise.** The bait watch emailed 36 times 11/21 17:18Z - 11/22 05:02Z, 95 FLASH lines on KXINXEVENT asks ("a better price shown and pulled 3x ... the join wait kept us out each time"), none texted, 0 fills. 11/14: 25 bait emails on the FX / metals strikes. Across all bait emails to 11/24: KXINXEVENT 95 flashes, USD/CAD 14, gold 13, MXN 10, silver 9, EUR 9, GBP 8.
- **The relight text's double count.** 11/19 19:27Z (texted): "RELIGHT: 238 markets listed (~$10/day) ... (new 10, relit 0, extended 0, split unknown 228)", ending "(+228 mkts no longer on the list)". The 19:17:41Z pass took 10; the 19:32Z pass read "238 listed for this period". Same shape 11/18 21:48Z ("split unknown 12") and 11/22 05:28Z ("split unknown 3").

## 11/25-12/05: the 2028 wave's second fortnight, and the politics rules

- **11/26:** endorsement markets blocked (c87834c): KXMACRONENDORSE27 swept on three strikes from 06:39Z, 360 contracts at ~11c, -$36 marked against $2 of rewards; KXTRUMPENDORSEMENTS earned $140 of rewards and lost $196 trading in November.
- **11/27:** per-side multiples (c5c6014, "raise bids 2x, asks by 1.25"): bids x2 bought x1.43-1.47 of share (modelled). The name bid cap $20k -> $50k (1632661).
- **11/28:** VA-ABES -$14.70 -> the close's 40% line (6a53d1b; replay +$60 over 16 days, 118 of 253 held positions tightened). The unwind only from 100 contracts (live 11/28, committed eaabb82): 15 markets back on both sides 11/29 ~01:30Z. News-driven politics off its wave (c99891c). KXPRESSTATE's own tiers x30 / x20 / x10 (Jack: "tiers only. but adjust tiers to 30x <=5c, 20x 5-15c, 10x 15-30c, x1 30+", "KXPRESSTATE only"). The 23:15:43Z pass relit 100 of 101 KXPRESSTATE ($37,680 at risk).
- **11/29:** the slow buyer (Buttigieg 7 states, Harris, Shapiro; about -$115) -> slack cap 10% (eaabb82). Correlated groups (5f04a8a + b698e6d; person cap $3k -> $5k 574271c). 02:08Z a test run outside `-m unittest` deleted the live wave list (7,804 -> 24); restored 03:13Z from an 11/27 copy -> `imm_test_sandbox.py` (6835ae7).
- **11/30:** over-90c sides off on elec2028 (`--side-cap ALL:90.01:0`; median 52% of modelled share) and 187 bids x1.25-14.5 to $1.20 (measured x0.95 of share vs x0.95 modelled). OR-PBUT dark 5.7 h on a refused order -> the shard cash fit (d8ff57a). Politics news: out for good -> a 3 h pause (52548af); election headcount votes pause 3 h (a65b4e8).
- **12/01:** KXPRSTATEHOUSE-26NOV-YES's 322 bid taken at 38c (-$30) after the pause put it back on w1111-pol -> off every wave for good (04182e0); paused markets rest their close (58f9bea).
- **12/02:** ONE PERSON DECIDES (9d7b625) after KXRINERDROPOUT-27 (-$43); the $ cap ($1,000 on every enabled wave) and held markets relisting (fe9a965); the held-wave close on the whole 1-99c band (da3bedc).
- **12/03-12/04:** pace-off under $0.75 a standing rule on elec2028; the $ cap's hard file, steps and own-size step; offs end at each relight (210e1a0); the scan judges each side at its quoted size (98177f4 + faed574) and `scan_usd_max` KXDPRESPRIMARY:1000 after the 05:00Z renewal denied 150 D long shots; the name bid cap $75k -> $100k and the person cap $7.5k (8f58b22, 7edf442); legislation dark over each election week (dfbf5ec: the family's whole loss was the 11/07 post-election shock; on settled bills maker asks won +9.6c a contract, bids lost -11.9c).
- **12/05:** the presidential relight readiness check (SKILL.md section 14) and `relight_dryrun.py`: 100 of 100 KXPRESSTATE cleared $1.10 on a fresh 168 h period at 16:42Z.

## 12/08-12/09: near spot, the crypto open family's fair, open-market hours, the emails

- **12/08 evening, crypto NEAR SPOT 3% -> 2% and only in the event's last 24 h (795d99e, live 8f93057):** at 03:18Z 12/09 the 3% line had kept 40 of the wave's 136 BTC strikes dark with the nearest event 53 h out; under the new rule 0 of them, bot-wide 68 -> 2 (two HYPE strikes in a 12 h event).
- **12/08, the scan judges and counts a hard \$ file market at its file \$ (7156bb3, live 390deb9; skill 7ce2ec0; Jack "Fix the scan"):** at the 20:01 ET crypto relight 136 new BTC strikes cleared the \$1.10 bar; the scan counted each at its relight carry, 7,500 a side (~\$6.5k at the touch), so 61 filled the wave's \$400k budget and 75 were held over budget, while the tune cuts every hard-file market to its \$2,250 file level (~2,600 a side): the 61 used ~\$137k, and the email's ~\$343/day was modelled at a size they never rest.
- **12/09 07:08-14:39Z, the \$50k touch sales (-\$486):** the crypto open family -- the bot's own NO-side-only family, no wave, no fair -- sold 1,741 YES on KXBTCPRICE-50000 Dec 9 - Jan 1 and KXBTCHITBY Dec 25 at 46-93c with BTC 2-3% under \$50k; BTC crossed at 14:39Z and all six settled YES. The 11:41Z sale of 300 at 46c (KXBTCPRICE-50000-26DEC09) faced a 51x52 book at 12:00Z.
  - 09:51 ET (f48ced6): the 2% holdout on the family's strike markets, touch markets at ANY time (8b44923; Jack "B, any time"), and FX NEAR SPOT on the FX / metals / S&P strikes (2ae9c4f; at 13:25Z 1,072 of 2,034 priced strikes were within 2%, 0 standing aside).
  - 17:50 ET: CRYPTO OPEN FAIR (18c6fa1, Jack "yes build it, all crypto should have fair"): 25 family markets priced at 22:53Z; 2 stood aside on a book cheaper than the fair (KXBTCHIT60K 16x23 against a 27.7-39.5c band; KXBTCPRICE-40000-27JUN30 62x64 against 72.6-80.3c). Replay 11/13-12/09 (34 fills, rewards MODELLED):

    | Variant | Fills kept (P&L) | Rewards given up |
    |---|---|---|
    | No gate | all 34: -\$70.75 | \$0 |
    | Shipped (max sigma, book fight, 2c) | 1: +\$32.35 (blocks 33, -\$103.10) | ~\$88 of ~\$139 |
    | Shrunk sigma, book fight | 2: +\$45.47 | ~\$96 |
    | Max sigma, floor only | 3: +\$58.96 | ~\$62 |
    | Shrunk sigma, floor only | 10: +\$117.60 (incl. the -\$162 46c sale) | ~\$28 |

    Floor-only was rejected for its tail sales over a low fair (YES 10c on a 3.8c fair), the class the fleet lost \$840 on in Jul-Sep.
  - 18:50 ET: SAFE SIDE (fba8743, Jack "can still quote the safe side right?"): both rest asks at the floor (42c, 88c), 19c+ over their books; 0 of the 34 replayed fills come back.
- **12/09, FX's pre-event windows count open-market hours (fba8743; Jack: "pre-event cutoff shouldnt count when markets are shut. crypto markets are always live so its different"):** the 12 h cutoff had counted the Fri 5 PM - Sun 5 PM ET shut; 4 of 299 events had 8-9 shut hours in their last 12. USD/JPY's 13DEC (Sunday 19:50 ET) rested all weekend and would have been cut at the Sunday reopen with 2 h 50 m of trading left; now it is out from Friday 07:50 ET. At 12/09 2 events cut earlier (USDJPY 13DEC, 27DEC) and the 24 h window starts earlier on 3 (USDCAD 14DEC from Friday 09:30 ET). The FX 10-90c line instead of 2% (about 0.5% on the majors) was offered the same day and not taken up: don't re-ask.
- **12/09 alerts:** the wave-trim email (7c07d76, "i want alerts when wave skill is trimming due to not enough cash"); held over budget by name and MID-PERIOD heads (fbc31da); not-listed counts on the relight, WAVE and DARK emails (c940c73, 8e65971). SKILL.md sections 13-14.

## 12/10: far CPI's release the market had closed on (3dbaf45; Jack "Yes, fix all three")

- **What happened:** the November CPI print came out 13:30Z. `cpi_far_fair.py` took its release instants from the OPEN KXCPI events alone, and KXCPI-26NOV closed at 13:29Z, so it was off the list from then on. The 6 h stand-aside after the print paused nothing: 270 far markets priced at 13:53Z and the bot quoted far CPI from 13:55Z (`cpi-far capped` lines; fills KXCPI-27NOV-T-0.3 75 lots at 14:11Z and 75 back at 15:09Z). The check that a read must carry the released month had no past release to ask about: at 17:08Z the fair still priced off the October print (`last_print` 2026-10), and its BLS read (12:07Z) was not due again until 00:07Z. The tests had KXCPI-26NOV "still listed" after its release; Kalshi does not list it as open.
- **The fix:** the release calendar is the open events + the KXCPI events closed in the last 40 days (read by close time; KXCPI-26NOV and -26OCT read `finalized`) + the file's `release_months` (60 d; a failed closed read keeps the file's). Pause, BLS retry and the released-month check all read it, and the file's `releases` (the gap scan's pause check) carries the past ones. Run read-only on live data at 18:5xZ: nothing priced ("release stand-aside ... after the 2026-12-10 13:30Z release"), the BLS re-read carries 2026-11.
- **The lesson for any fair with a release pause:** an event that closes AT its release leaves the open list at the very moment the pause needs it. Read the calendar by close time too, and keep what was seen.

## 12/10: a holiday week's metals close (Thanksgiving struck early)

- Kalshi struck Thanksgiving Friday's weekly gold, silver and copper (KXGOLDW-26NOV2714 ...) at 19:45Z, not at the 22:00Z close. `wave_fair` took only a weekly struck at the close, so the 11/27 weekend kept no metals close. The metals had no fair that weekend or the week after, to the 12/04 close (942 weekday passes, 11/29-12/04, printed NO FAIR (nothing rests) for the metals; the kept closes have none of the three), and none in the bot's `fx_event_fair`, which reads the same file. No metals program paid in that span, so it cost nothing.
- Found while reading the daily review's new capture-speed section, whose first read I took for a recurring metals lag. That was wrong: the lag was the 11/13 launch weekend, one start time.
- Fix (Jack "Yes, build it"): the week's weekly struck within 4 days before the close (`WEEKLY_EARLY_DAYS`) counts. Its reference is the 24/7 source's price at its own strike (the four 5-min bars ending there), still within 0.5%, kept as the week's `venue_ref`, so the wave fair and the bot both measure the move from the strike. 12/25 and 1/1 are Fridays.

## 12/11: books whose whole bid sits under 1c (the bot read 0c)

- The 05:01Z renewal of w1111-elec2028 relit 762 markets. Fifteen listed KXDPRESPRIMARY-*-AOC markets (0.1-0.5c YES bids under 1-6c asks, 3,000-8,250 a bid listed) read "one_sided" in the bot's selection from 05:14Z and stood dark.
- The bot's whole-cent read floored a 0.1c bid to 0, "no bid", so the selection saw no mid. Before the roll they had stayed selected only through the sticky "one_sided" waiver. The roll's cutoff took them out, and the fresh screen kept them out.
- Even while selected they rested nothing. The quote loop's per-side band test read the bid at 0c, under the 1c band. 13 of the 15 rested no bid on any cycle 12/09-12/10 (FL: 0 of 3,082 cycles). KS had a 1c bid level then and quoted. The wave's sub-cent reference (12/08) moves a rung that exists and could not build one.
- Fix (Jack "yes. IMM bot should just generally see subticks"): SUB-CENT TOUCH, `IMM_SUBTICK_TOUCH`, in the bot as a whole, not only the waves.
- At the build, 66 of the 7,530 program markets had such a side (65 bids, 1 ask). The replay moved only the 15 AOC markets from out to selected. 36 others went from one_sided to extreme_mid (still out, family band 5c), and 14 cheap-side books were unchanged. The marks of 20 held positions moved about +\$150 in all.

## 12/11: a series trip pins its markets, not the series

- 20:49:33Z one taker bought YES on five strikes of KXBTCEVENT-18DEC260330 in 0.3 s and took our asks on three (T46500 2,127 @ 47, T47000 2,134 @ 42, T48000 2,151 @ 34; fills +0 / +7 / +110 ms). The sweep breaker tripped 53 ms after the first fill; its batch cancel landed 24 ms after the third.
- The pick-off watch flagged T46500 and T47000 at 21:20Z and T48000 at 23:50Z, as BTC rallied and the marks drifted past 5c / \$25. Three flagged in one series = a series trip, and `--act` pinned ALL of KXBTCEVENT at 200 a side: 7 events, 117 markets. The bot's modelled BTC event rate fell ~78% (about \$115-160/day on 12/09-12/11's \$148-208/day).
- Jack: "yes lift, but keep the 3 per-strike pins. that should be the general rule not just for this instance". The series pin was lifted 01:38Z 12/12 (`setarg w1114-cryptoev pin-series KXBTCEVENT:200 --unset` + `run --only --write`); the three strikes keep their 200 pins.
- Rule (pvd_waves.py `cmd_pickoffs`): a series trip is still detected, reported and texted, and each flagged market is pinned at base as before, but `--act` never adds `--pin-series`. A whole-series stand-down is a hand `setarg`, Jack's word. Same shape as KXSENATENOM on 11/14.

## 12/12: one underlying's ladder is one group (\$5,000 a side)

- Jack 12/11: "is there global risk protection that doesnt allow too much exposure in one direction on any crypto coin, fx, metal". There was none: the per-market side cap, the \$2,500 market cap, the sweep and group breakers and the account halts all work per market, per event or per account. At ~04:00Z 12/12 the bot held 8,358 YES short on four BTC 18DEC strikes (-\$3.4k if BTC ended above all four) and rested \$133k of BTC asks across 7 events.
- Replay 11/13-12/12 (every *EVENT cycle row, 35 wave fills, all on Kalshi's list too; strikes priced at the model fair from hourly spot, since thin books' mids misread: EUR/USD T11075 read 89c on 12/03, fair 0c): a cap on the FILLED book's 2-sigma loss, per underlying, costs \$105 net at \$1,000 and \$0 at \$3,000 (it never bound). Capping what RESTS instead cost \$462-8,280 net at the levels tried (\$813-10,373 of reward given up).
- Jack: "build A at \$3k", then, before it landed, "set it at \$5k" (shown that at \$3,000 a BTC drift down into the 45-48k short strikes would stop every BTC ask: -1% with 1.5 days left read \$3,051; at \$5,000 that takes about -4% with half a day left). Built as a correlated-groups kind (`und:<NAME>`), each strike's move off its live fair; see SKILL.md's MARKET \$ CAP list and the Correlated groups row.

## 12/14: the elections group breaker trips only on \$50+ fills

- Jack 12/14 first asked whether the 20-min hold was right. Replay of the 16 live US-elections trips 11/15-12/14 plus the 11/12 sweep (pulled orders' fills from the Kalshi tape, hourly candle mids, reward MODELLED from each trip's side_day): keep 20. 15 ties; 10 or less lets the 11/12 sweep's fills 11-19 min after the trip through (-\$100 at 4 h, -\$158 at 24 h); 30+ gives up about \$2.40 of reward a trip per 10 min for almost nothing.
- Then: "should the trip only go off above a certain \$ amount". 12 of the 21 trips 11/03-12/15 were set off by 2c presidential-primary longshot bids of \$2-65 of cash, 6 of them on 12/14 alone during the AOC longshot selling (every election bid dark 20 min each time, ~\$18.50 of modelled reward that day). None was followed by a trade through our prices. The 11/12 KXSENATENOM sweep tripped on \$88 + \$170.
- Replay (all 1,924 elections maker fills, the shipped `breaker_group_of`): a \$50 floor on each tripping fill = +\$34 (strictly-through tape fills) to +\$101 (at-price too) over 6 weeks at 24 h marks, the 11/12 trip unchanged; \$75 the same; \$100 trips 11/12 on its 3rd fill (SGAR 2,071 @ 9c, -\$128); \$200 -\$159 to -\$228. Jack: "Yes, build it" (\$50, the elections group only, the one replayed; `IMM_SWEEP_GROUP_MIN_USD=0` backs it out).

## 12/15: the close's 40% line on a long's cheap ask (KXDPRESPRIMARY-28NY-REMA)

- The pick-off watch's round-trip alert: "1 wave mkt -\$42 new". Kalshi's tape, the bot's fills / orders sinks and log:
  - The book sat at 2x7c for hours, our bid 2.4c (56k contracts). The national KXPRESNOMD-28-REMA traded 2.3-2.4c all day.
  - 18:18Z someone bid 5-6c. Our bid walked 2.4 -> 3 -> 4c (the off-usual cut: "rests 4c, 1.6c nearer the taker than its 6h usual 2.4c ... 8,936 -> 3,975 (base size)") and joined at 5.9c at 19:05:42Z once the 5c bid had stood 1,470 s (join wait). 3,284 rested there; "base size" 3,975 = 300 x the market's x13.25 multiple.
  - 19:17:21Z a seller hit 1,318 @5.9c (candidate breaker on: REMA bids held 16 min in 46 other states).
  - The wave unwind rested the close at 5.8 -> 5.6c (no lead), "bound 2c (usual 6.8c - 5c, or cost)".
  - 21:00:36-21:01:32Z the ask side fell to 2.7c (688 traded there from other makers); the unwind followed to 2.7c at 21:03:56Z ("bound 2c (usual 6.5c - 5c, or cost)") and was lifted at 21:07:07Z: 1,318 @2.7c, -\$42.18 before fees.
  - Flat again, the bid came back: 21:27:52Z 2,208 sold to us @3.9c (group + candidate breakers tripped then).
  - MN-REMA did the same that day: 2.6c trades, then a 4.4-4.7c bid sold into (754 @4.4 ours).
- Why: the 11/28 40% line takes 40% of what the closing ORDER ties up -- a bid's price, an ask's 100 - price. A long's ask at 6.5c read as a 93.5c contract (37c), so the flat 5c held.
- Fix (Jack: "yes build it", of "on the closing side, take 40% of the YES price for longs too"): the close's reach is 40% of min(usual, 100 - usual). Unchanged: a short's 3c bid (1.2c), a long's 97c ask (1.2c), everything 12.5-87.5c (5c). New: a long's 6.5c ask 2.6c (bound 3.9c, 4c on a whole-cent book), a short's 97c bid 1.2c. Adding sides keep the cost line. `IMM_PVD_CLOSE_CHEAP_SIDE=0` = the 11/28 measure.
- Replay 11/28-12/15 (the 11/28 model: a capped close fills in full at the first later print at its bound, else held at today's mid): 119 cheap long closes (ask under 12.5c) on the whole book; 11 under the clamp with a logged usual price (the rest are family markets the clamp never covers, or wave closes at or over cost); 3 change, all D primaries: CA-PBUT 11/29 1,450 @4.0 (bound 3.0 -> 4.8, filled 12/01) +\$11.60; AL-AOC 12/15 400 @1.0 (bound 2.0, held, mid 1.6) +\$2.40; NY-REMA 1,318 @2.7 (bound 3.9, held, mid 4.2) +\$19.77. Net +\$33.77 MODELLED. The mirror (short closes over 87.5c): one wave close under the clamp in the window, 11/28 before the 40% line.
- The buy: THE ADD CLAMP (next entry).

## 12/15: the add clamp -- an adding side stops at its off-usual line (the REMA buy)

- Jack: "isnt the real problem that it was bought initially too high at 5.9? how to solve that root issue". Why it bought: the bid follows the book's reference; OFF-USUAL SIZE cuts only the SIZE past the line (3.36c on a 2.4c usual), and its "base" carries the market's multiple (300 x 13.25 = 3,975 on NY-REMA). The join wait only delayed the join 1,470 s.
- Replay of the wave adding fills 11/21 13:00Z (the 40% size line live) to 12/15 23:09Z: 163 fills, 138,944 contracts (153 KXDPRESPRIMARY, 9 KXPRESSTATE, 1 KXPRSTATEHOUSE), -\$2,413 at the 12/15 23:13Z marks (live book minus ours; nothing settled). Rewards forgone MODELLED (est_frac x pool x minutes clamped; a clamped side counted as earning nothing). Two fill assumptions: later prints at or through the clamp (optimistic), or the same taker trading with us at the clamp (pessimistic).
  - A, base a flat 300: 31 fills, +\$218, \$0.27/day of rewards (+\$8.67/day).
  - B, the PRICE held at the line on every adding side: 87 fills, +\$762..+\$895, \$1.60/day (+\$30-35/day); lines 2-4c x 30-50% all +\$26-37/day.
  - C, a state bid <= k x the national ask: k=2 +\$692 but \$18/day of rewards; it alone touches 12/08's AOC drop (-\$1,194, half the baseline), a falling knife below the usual price that A and B never see.
  - D, nothing.
- Jack: "yes B, but it should eventually move to the market price over a period of time if the market stays there". Walk replay (T = how long the clamp takes to reach the book once it stands past the line): 30 min 66 fills +\$339..+\$486; 1 h 79, +\$438..+\$719; 2 h 86, +\$585..+\$785; 3 h 87, +\$653..+\$816 (\$1.61/day); 6 h and none ~ the same. 56 of B's 87 fills came within 15 min of the book passing the line (the median 2.1 min); NY-REMA's at 51 min (30 min: not blocked; 3 h: held at 4.0c). From 3 h the walk arrives when the 6 h median does (half its samples). Built at 3 h.
- Small, lumpy sample: B's gains sit on 11/29 (+\$181, the slow Buttigieg buyer that eaabb82's floor cap also targets) and 12/14-15 (+\$487). 42 of B's 87 fills used a usual rebuilt from the cycle log (the bot logs its usual only when the size cut fires).

## 12/16: the national flow stand-down -- AOC's crash seen on her national market (12/08)

- Jack 12/15, of the case the add clamp cannot catch: "ideally could've recognized the orderbook moving before the first big AOC fill and taken off our quotes. but even after the 1st quote, should've seen the books move sharply down and stood down her markets".
- The tape (MEASURED): 13:05:00-13:06:33Z 12/08 takers sold 335,655 YES of KXPRESNOMD-28-AOC at 16c (\$53.7k; prints of 50,000, 50,000 and 219,178), the price only 17 -> 14c; 532,327 sold vs 139 bought 13:00-13:11:36. NV-AOC's sweep at 13:11:36 (ours 5,080 @ 14c) was the first print in any AOC state market from 12:30; one seller then walked MI, IA, NH, VT, KY, CO, FL and VA in 2.5 min.
- 12/08 AOC's adding fills at the 12/16 book: -\$1,106. NV -\$673 (nothing in today's code stops it); MD -\$322 (the cash-cost candidate hold, b856064, stops it); the rest -\$110, mostly 1-2c fills hours later.
- Replay 11/15 16:04Z-12/16 03:47Z (30.5 d; the shipped code, cash-cost hold and national bid ceiling included, as the baseline; rewards MODELLED):
  - National flow, bid side: every line from \$1k to \$25k fires 5-6 min before the sweep; with a 60 min hold, +\$673 (+\$21.9/day), \$2-62 of rewards over the window; \$0 anywhere else. 15-30 min holds let MD back in (-\$322): NV no longer trips the candidate breaker. \$10k: 10 fires, 9 not followed by a further 10% fall.
  - National flow, ask side (YES buys at 100 - px): fires on ordinary long-shot buying (286 of 289 at \$25k), never saved a dollar.
  - National last trade -10%: fires at the same time but 384-422 times; -20% / -30% after the sweep.
  - State books (25-40% in 3-5 states): after the sweep; +\$0.5-3.3/day on top of the add clamp.
  - Jack: "should it also be state-aware not just national?" All 1,166 state tapes: selling across a name's states (\$1k-25k in 1-5 min) or in 2-5 states at once fires 13:11:36-13:13:02, after the NV fill; best on top of national flow +\$1.88/day (3 small 12/08 AOC fills, +\$60), every row slightly negative without 12/08. Multi-state clusters of our bid fills (21, -\$360) were cheap-book pick-offs under \$135 of state selling: the add clamp's job.
- Built: \$10k of national YES sells within 5 min holds that name's state bids 60 min (Jack 12/16: "Yes, build it"). A tail guard on one event; the threshold anywhere \$5k-25k would have caught AOC.

## 12/16: the bid ceiling's lower of x1.4 and +3c -- one order swept two cheap names (DE-TMAS, NM-TCAR)

- The fills (MEASURED, Kalshi fills and tape): 16:16:11Z one taker order sold 447k YES on KXRPRESPRIMARY-28DE-TMAS, 370k at 6.3c and 76k at 5.3c, every bid there was (another maker's 296,864 among them). Ours: 39,682 @ 6.3c, \$2,500, the market \$ cap. 16:16:22Z the same on KXRPRESPRIMARY-28NM-TCAR: 71.5k at 4.6c, ours 42,605 (\$1,960), 60% of the level.
- No signal first: Massie's national market (KXPRESNOMR-28-TMAS) 1.3/1.4c and Carlson's (-TCAR) 2.7/2.8c, no trade 15:30-17:10Z, so the national flow stand-down saw nothing. Neither state market had traded in hours; DE-TMAS had sat at 5.3/5.4c, then 6.2/6.3c.
- The breakers after: the candidate breaker 1 s after each fill (Massie's bids in 46 other states, Carlson's in 47, 60 min), the sweep breaker, and the elections group breaker (965 bids, 20 min). No further fills on either name.
- The halt: 16:52:49-16:53:20Z more sellers printed DE-TMAS at 0.6c (1,000 contracts) and NM-TCAR at 0.2-1c. The account value fell \$3,312 in about 3.5 min; re-marking our two positions from their last prints (5.2c, 4.6c) to 0.6c and 1c accounts for ~\$3,360 (the mark mechanism is an inference). 16:56:48Z the account-value guard (\$2,000 from the day's anchor, \$2,975 down) cancelled 3,593 orders and halted the bot until the 5am CT roll (12/17 11:00Z; a halt survives a restart). It was cleared by hand at 17:43:32Z (a restart_imm.ps1 relaunch re-anchored the account value to \$131,756, what `--clear-halt` does); the bot quoted again from 17:43:49Z.
- At the pick-off watch's mids: -\$1,627 and -\$447. Against the national prices (MODELLED; a state win is not the same bet as the nomination): about -\$2.7k.
- Why: the ceiling was the national ask +6c, sized on 11/19 for home states. On a 1.4c name it allowed 7.4c, ~5x. Before the sweep ~\$79k of Massie bids (median 5.1c) and ~\$87k of Carlson bids (median 4.5c) rested across ~47 states each.
- Built (Jack: "yes tighter cap. the lower of: 40% higher than the national number or 3c higher"): the lower of the national price x1.4 and +3c. Footprint on the 16:05-16:16Z book with the national prices at 17:2xZ (the bot's reward model, MODELLED): 208 markets' adding bids over it, \$295k of \$970k of state-primary bids; those markets earn ~\$104/day of the primaries' ~\$726/day. Biggest: Massie 47 states (\$73k), Carlson 39 (\$64k), Kelly 25 (\$45k), then the D primaries' AELS 20, JTAL 15, REMA 15, WMOO 11. 10 markets' ceilings fall under 1c (the bid drops). No replay of past fills was run.

## 12/18: the scan judges and counts at the bot's market \$ cap (the 2028 primaries' renewal held 10)

- The alert (05:27Z, Jack pasted it): "RELIGHT: 51 events (762 mkts) listed (~\$1,385/day), 0 of their mkts not listed, 3 mkts denied, 11 held over budget". w1111-elec2028's weekly Democratic-primary period (12/18 05:00Z -> 12/25 05:00Z); the 05:06Z pass scored 772, took 762 for \$1,577,761 against the \$2M budget, held 10.
- The 3 denied (MEASURED on Kalshi ~10:12Z): KXDPRESPRIMARY-28SC-JSTE / -MOBA / -RCOO had no YES bid at any price and a 1c ask with ~5,000 resting. Nothing to join without leading, and a 1c ask costs 99c a contract (over-90c sides are off). Correct.
- The 10 held: ID / MD / NC / OR-RWAR, UT / MN / CO / ID-ABES, FL-JPRI, OR-JSHA. Each was judged at 153,000-346,500 contracts, \$9,180-\$20,790 (\$144,382 together). The carry is a multiple: x1.75-x19.25 earned while their bids sat at 1-2c (tier x15) met books whose one wall sits at 5-6c (tier x60). Last period they sat at \$1,500-\$2,500 levels (CO-ABES was last listed at \$866).
- The count: the wave's live entries summed to \$1,999,178 of `coll_usd`, 147 of the 762 relit charged over \$2,500 each. At min(its \$, \$2,500) the same entries come to \$1,409,394. The bot's MARKET \$ CAP (12/10) never lets a market add more than \$2,500, so the budget was binding on sizes that never rest. The same fault as 12/08 (a hard-file market counted above its file \$), one layer up.
- The 11th held: `relight_watch_state.json` still carried "election scan / election scan: 1" from that scan's last pass, 2026-12-12 12:07Z. Post-vote listing was switched off that day, the scan never ran again, and the kept count had no end.
- Built (Jack: "Yes", to "build the scan fix, so it judges and counts each market at no more than the bot's \$2,500 cap"): `pvd_scan.py` cuts every judged market to the bot's cap last (`market_cut`), counts live entries at no more than it (`entry_coll`), searches "what clears" at the cut sizes; `pvd_waves.py` `scan_budget_room` counts the same way; `relight_watch.py` drops a held count whose label has had no pass within 120 min of the newest pass. Off: `PVD_SCAN_MARKET_CAP=0`.
- Dry run before landing (MODELLED; the worktree's scan on the 10:42-10:51Z books, all 1,267 of the wave's programs re-judged for a full 168 h, the same reads for both counts, nothing live written): old count 1,261 clear, 1,247 taken, \$1,993,034, 14 held; new count 1,261 clear, 1,261 taken, \$1,476,334, 0 held. 185 cut (179 D, 6 R): \$1,213,219 -> \$462,496, modelled \$319 -> \$229/day. None fell under the bar; the 1,076 uncut were judged identically. The ten held project \$3.26-\$5.44 a week each at \$2,500 by the scan's model; the bot's own estimate paced them \$0.20-\$0.99 the week before at \$1,500-\$2,500, so expect the floor check to turn some off.
- Also found, not fixed here: Michigan and New Mexico (31 relit markets) were out from the bot's 00:52Z start under the manual standoff, from two own-book gaps (KXDPRESPRIMARY-28MI-JTAL own +525.4 vs account +166.0, -28NM-AOC own +300.0 vs account +186.3). Of the 762 at 10:14Z: 594 resting, 105 sized 0 on the bid (59 traced to the national bid ceiling re-pricing the bid behind the book), 31 in the order queue, 2 reduce-only.

## 12/18-19: \$2,500 a strike on the FX / S&P / Treasury ladders, and the one-sided strikes that got half of it

- Jack 12/18: "at 5pm EST a bunch of treasury/crypto/s&p/fx are lighting up. make sure they're all slated to quote (allow up to \$2.5k to meet the payout floor)". 530 strikes, 22:01Z 12/18 to 05:00Z 12/20, ~\$20 each. Set before the open: `scan_usd_max` 2500 a series, floor max_mult 4.75 + rescue 5, `--cap-usd-step-own` 0.25, then 0.01 from 22:21Z (2c strikes behind 550,000-860,000-contract walls paced \$0.05-0.21 and never stepped). 528 quoting by 22:17Z, 530 by 01:33Z, 0 past the fair, 0 fills on the four waves to 01:33Z.
- Pace at 01:23Z 12/19, strikes at \$1+ of those judged: crypto 99 of 103, S&P 53 of 53, FX 26 of 96, Treasury 12 of 53.
- The fault: 69 strikes under \$1 rested one side only (makers quote ~19c x 81c on strikes whose fair is 2c or 98c, so one side is always past the fair). The \$ level counted both listed sides, so "\$2,500" rested ~\$1,250, and the step's test (resting at least half the level) then failed. 47 levels were raised by hand at 01:29Z so the resting side listed \$2,500 (31 of them modelled to \$1+); then the step itself was fixed (Jack: "Yes").
- Replay before landing, on a copy of the live list: levels over \$2,500 45 -> 0, the resting side lists up to \$2,500, no strike past it.
- Also lifted at 01:25Z (Jack: "the 56 treasury and 27 FX strikes should also go up to 2500 each"): the 66 older offs the re-check had not brought back.
- At 02:01Z 165 FX / Treasury strikes still paced under \$1 (Jack: "What's needed to get them over \$1"). Priced on their live books at 02:18Z, each one's model scaled to its measured pace (median 0.92 of the model): 54 clear at \$2,500, 143 at \$4,000, 165 at \$5,000; the wall at a strike's price is worth ~\$25,000, so \$1 takes ~12% of it, and the \$ needed rises ~4% an hour as the time runs down. Quoting 1c ahead would cost ~\$250 a strike, but stays ruled out ("No, stay at walls"). Jack: "Yes", to \$5,000 a strike on FX and Treasury only -> `IMM_MARKET_USD_CAP_SERIES` + `--cap-usd-step-max-series`.
- Live 02:52Z (442dbf5). 42 strikes whose listed contracts cost over \$2,500, held there only by the one cap, went straight to as much as \$5,000 (~\$42k more resting), some already at \$1+: Jack had been told they step \$500 at a time and stop at \$1. -> LIMIT STEPS: a strike keeps \$2,500 until its entry's `usd_max` steps. A cap raised for some markets frees every market it was holding, not only the ones that need it.
- Jack (~03:18Z): "Crypto and s&p can go up to 3000 if necessary" -> \$3,000 on the four coins' and the S&P ladders, by the same steps.

## 12/19: `pace` lost track of a restart after 18-37 min

`pvd_waves.bot_status` searched only the last 4 MB of the bot's day log for its start. Over 43 restarts (12/15-12/18) a start left that tail 18-37 min later; from then on the day log's FIRST start stood in, so `pace` and `resize` (the floor check runs on it) averaged in cycles from before the latest restart, up to their window. On 12/19 at 04:38Z, 45 min after the 03:53Z restart, 8 of 676 strikes read on the wrong side of \$1. The 15-min no-resize guard after a restart was never affected (the start is still in the tail then). Jack: "Yes fix pacing tool". Now the log is read backward until the latest start is found, however far back it is.

## 12/19: FX strikes to \$6,000, and 7 released strikes no step looked at

- 09:46Z: Treasury, crypto and S&P all at \$1+, 93 FX strikes under it. 75 sat at the \$5,000 most, pacing \$0.88-1.00 (median \$0.95; EUR 59, CAD 10, GBP 6). Modelled on each one's own share: 45 clear \$1 at \$5,500, 73 at \$6,000. Jack: "yes raise fx to 6000 and fix the 7 stuck".
- The 7: the \$1,000 trim had cut them, the flip -> step took them to \$2,500, the most then, and they were released there. A released record was never the own-size step's, so when the most became \$5,000 nothing looked at them again: \$0.54-0.98 for hours with room to step. A ceiling raised mid-period has to reach what the old ceiling had already closed out.

## 12/19: the \$5,000 underlying cap held 1x99 S&P strikes under \$1

- 18:56Z: 15 of the 85 S&P strikes paced under \$1 (\$0.76-0.98) and the pace check had turned 4 off at 17:33Z (KXINXEVENT-07JAN271015 T725000, T727500, T730000, T740000, \$0.69-0.74). Each listed 58,000 a side (\$1,160) and rested 15-30k (\$350-550), so the own-size step, which needs half of what is listed resting, never moved again.
- Why: the `und:INX` room was \$5,000 / the strike's 2-sigma move on its live fair (~32c near the money), though a 1c bid or a 99c ask can lose 1c a contract. 26 S&P strikes and 7 on FX / Treasury were cut. Jack: "yes fix the sizing and turn the 4 back on" -> an adding side's room counts the smaller of the move and its order's cost; what is held, the cap and the blocked side are as before.
- The readouts had missed it: `pace` counts JUDGED strikes only, and a strike the bot rests under its listed size reads `held`. "56 of 56" was 56 of 85. For a full count read `proj_period` on the wave page's `/data`, held and off strikes included.

## 12/19: strikes close to \$1 go on to \$8,000

- 01:08Z 12/20, four hours before the batch of 530 ended: 4 EUR/USD strikes sat at the \$6,000 most pacing \$0.86-0.98, and 13 S&P strikes set to \$3,000 paced \$1.00-1.11 against ~932k contracts a side of other makers. Jack: "Any still quoting but close (.8 pacing or more) can go higher up to 8k".
- A strike pacing \$0.80 to under \$1 now steps past its series' own cap, to \$8,000. It is a pace band, not a higher series cap, because the scan, the budgets and the floor check judge a strike at its series' cap before it has any pace.
- What a higher limit did not reach that night: a one-sided FX order stops at 90% of shard 0's free cash (\$6,641 free = \$5,976), and 3 strikes whose price had moved 5-7c toward the taker rested base size under the off-usual guard.

## Open questions closed since 11/08

- 11/15 ("Yes, commit"): the 11/14-11/15 wave tools and this runbook committed from KL (09225c9).
- 11/19: KXINXEVENT "Build a fair, then list" (w1119-inx) and "use the FX size-ups on INX too, if necessary"; KXEIACRUDEW "dont quote, realtime pickoff risk?".
- 11/21: the off-usual cut's 40% line, "Yes build it" (f748498), after the NH-MKEL round trip.
- 11/18-19 on w1113-fxmetals:
  - "1.5-3x the size": `scan_max_mult 2`.
  - Cheap tiers to 15c ("yes, extend to 10c", "Yes, extend to 15c").
  - Near-fair quoting: "No, stay at walls".
  - Far-from-fair guard exemption: "Yes, build it". Its threshold 20c -> 10c: "Yes, 10c" (32bd17c).
  - The floor trim (ae46e39): "Leave it off" (11/19), after it over-cut and cost $90/day.
  - The cheap tier past 15c: "Up to 25c on cheap tier multiplier if needed" (11/19). Done as the per-market reach (`floor_tier 25`, 5e2f061). Shown the wave-wide option (~$415k more resting), Jack chose "Per strike".
  - FX margin 0c ("also 1c of edge is enough", then "0c edge is ok"). This supersedes the 11/15 "Yes, keep it" on the vol cushion.
  - The wave dashboards value open positions at the last trade, not the bot's mid: "Keep last trade" (11/19, shown T16150 at -$107.25 vs -$49.50).

- 11/14: the $1-floor protocol runs on its own, in manual mode, on type B waves with a live fair ("Yes, pre-approve"); `floor_auto` on w1113-fxmetals ("Yes, every 15 min"), on w1114-cryptoev since 11/15 (offs only).
- 11/14: KXSENATENOM-TNR-28's 12 markets pinned at 0 until Blackburn names her appointee (lifting them -- `setarg w1111-statenom pin KXSENATENOM-TNR-28-<X>:0 --unset` each -- is Jack's word); the KXSENATENOM series pin lifted (436 markets back on the tiers: 175,600 -> 1,148,900 contracts listed), KSR-JMOR, ARR-JBOO and COD-MBEN keep their 200 pins.

- Auto-list vs notify-only overnight: keep listing, under the gates (and 24/7 since 11/11).
- UNWIND_ONLY_WAVES scope (3032ea8) and held-only (470df6c).
- Legacy pass 4 inside the default rules: passes 1-5 retired 11/11.
- The lone-reference guard ON for waves (3032ea8); P&L today's marks without our orders (0393404).

## 12/16-12/26: the presidential books went dark on our own bid limits

- **What Jack saw** (12/26): "Why are so many of the presidential waves dark? That wasn't happening before." It was not: before 12/16 about 35-78 of 773 Democratic primary markets rested nothing at a check, and 0-7 of about 250 Republican ones.
- **Step 1, 12/16:** the tighter national ceiling (4620ce3, the lower of national x1.4 / +3c, after one seller swept our cheap names state by state) took them to about 160-170 and 95-110 the same afternoon. Its footprint had been put at 208 markets.
- **Step 2, 12/23:** the presidential person wave (140 markets, bids at our fair at most) quoted all but 11 at 3 PM ET and 21 by 11 PM. The books' typical bid went from 1.0c to 5.0c while our own limit rose from 1.3c to 3.2c: the other makers bid past our fair.
- **Why nothing rests rather than a lower bid:** with the reward target already in front of it, a bid under theirs earns nothing, so the bot drops it.
- **The emails:** 86 dark emails in three days (61 of them on 12/25, 53 naming under 10 markets): the count sat on the threshold, and each check named the few markets that were new to it. Now `limit` is its own reason and an episode emails once. The live check on 12/26: 359 dark of 1,353, 320 of them on our own bid limit, 5 unexplained.
- **The lesson:** a price limit is a size decision. Put its dark count beside its $/day when it ships, and teach the dark check its reason in the same commit.

## 12/26: the ask trial, and a market's own side cap

- **The question** (Jack, 12/26): "Investigate dark presidential markets more and what's required to get them live again". Three ways were put to Jack: pay more (a higher bid ceiling), sell to the makers bidding past us, or wait (the advice then). **"Do 2"**: sell, as the \$5,000 trial on seven markets. Selling on all 213 could have tied up ~\$530k against ~\$20.7k of cash.
- **What was missing:** the wave's `ALL:90.01:0` holds every such ask at 0, a `SERIES` cap would have moved the whole series, and a pin loses to the cap. So `--side-cap` takes a ticker.
- **Why the \$ steps leave the capped side out:** with the ask resting ~\$1,000 of its own, the one-sided step read the market as already at its level and the steps would have scaled the bid on the ask's dollars. The tests compare it run by run with the ask off: everything but the ask is the same.
- **Checked before it shipped:** the wave's real tune command on copies of the live list, network reads shared. New code without the caps = main's list (9,973 entries); with them, only the seven differ, and only in `ask_size` and its note.

## 12/26: the bid ceiling's multiple, x1.4 -> x1.6

- **The question** (Jack, 12/26): "at most 1.4x, or 3c more ^investigate if these the right limits?". The 12/16 limits came from one incident with no replay.
- **The study:** 1,089 primary books of 12/26 with our own orders out (rewards MODELLED), and every sale into a state bid since 11/11 replayed at each ceiling, \$2,500 a market a week, all contracts at our price ours, marked 7 days on. Net counts 60% of the modelled rewards, about what the bot's own estimate comes to. Changes from x1.4 / +3c; ranges resample the names, 5th to 95th.

| Ceiling | Markets | Rewards/day | Loss/day | Net/day |
|---|---|---|---|---|
| x1.3 / +3c | -71 | -\$78 | +\$1 | -\$46 [-67, -27] |
| x1.5 / +3c | +59 | +\$66 | -\$13 | +\$26 [+3, +52] |
| **x1.6 / +3c** | +83 | +\$95 | -\$16 | +\$41 [+11, +74] |
| x1.7 / +3c | +100 | +\$127 | -\$60 | +\$16 [-43, +67] |
| x1.8 / +3c | +111 | +\$144 | -\$70 | +\$17 [-43, +73] |
| x2 / +3c | +127 | +\$178 | -\$95 | +\$12 [-49, +71] |
| x1.4 / +2c | -19 | -\$31 | +\$1 | -\$18 [-38, -3] |
| x1.4 / +4c | +4 | +\$8 | -\$6 | -\$2 [-5, +2] |

- **x1.8 against x1.6** (Jack: "You're table shows 1.8x is better"): +28 markets and +\$48/day of modelled rewards; the net at 60% runs from -\$24 to +\$21/day by how the fills are counted, every range spanning 0. One trade decides it, Carlson NM on 12/16 (4.6c, 1.64x his national price, -\$1,687). Jack: "1.6x."
- **What to expect:** 83 more markets quoting and about \$150k more of resting bids if all are up. No name reaches the \$150k name cap.
- **Not settled:** six weeks of sales, one day of books, two clear home states (Beshear KY, Buttigieg NH). No ceiling stops a national fall (AOC 12/08).
- **Back:** `IMM_NATNOM_BID_CEIL_FRAC=0.40` in the launcher env, or the default, and a restart.

## 12/26: asks at 1c

- **The rule** (Jack, 11/04): "dont quote 1c", set on the post-vote books. The bot kept it on every wave: a loser's ask (last trade 10c or under) rested at 2c and up, whatever the wave's band. It held off two of the seven ask-trial markets, PA (0.9c) and KY (1.9c).
- **Jack, 12/26:** "Why was the rule put in place? Seems unnecessary", then **"Drop the 1c ask, keep the 10c ask"**. The 10c rule is the presidential waves' `ALL:90.01:0` side cap and is untouched.
- **How:** a loser's ask rests down to its market's own band edge. It only loosens: a market with no band of its own, or one from 2c, keeps 2c, and nothing rests under 1c. The scan judges the side the same way.
- **The reach at 19:35Z on 12/26:** 58 of 9,992 listed markets had a last trade at 10c or under and an ask under 2c. 8 of them had their ask switched on, a 1-99c band and an ask at 1c or more. **Only 1 of the 8, KY of the trial, started quoting:** six had no reward program running and one had no bids. Jack had been told 8 markets and about \$3,100. Check the program, the list entry's stop and the book before giving a reach. No price ladder was among them, and the scan had left out no market for this reason. PA, at 0.9c, still rests no ask.
- **Back:** `IMM_PVD_DECIDED_ASK_OWN_BAND=0` in the launcher env and a restart.

## 12/26: by-person bids go to the middle of the fair

- **The question:** 117 of w1223-presperson's 140 markets were dark on 12/26, listed bid-only with the book's bid over our low end. Jack was offered the middle of the range, "so it's ready if Kalshi renews?": **"Yes"**. The programs end on 12/27 at 05:00Z and none was upcoming at 23:52Z on 12/26.
- **The options at \$2,500 a market** (books of 12/26 23:45Z, rewards MODELLED at \$50 a market a week):

| Bid up to | Markets back | Rewards/day | Cash | Over nominee x party if all fill |
|---|---|---|---|---|
| the low end (before) | 0 | \$0 | \$0 | \$0 |
| **the middle, never over nominee x party** | 9 | \$11 | \$22,500 | \$0 |
| the plain middle | 16 | \$20 | \$40,000 | \$2,335 |

- **Why the cap:** the contract pays only the party's nominee. Where the state primary is priced over the national market the plain middle was over nominee ask x party ask (71 of 140 markets), and over the person's own national ask on two (Warnock GA, Buttigieg MI). The offer had put the overpayment at \$11, counted against the middle itself.
- **It also raises the 23 already quoting,** by 0.3c to 3.0c at most: the limit moves, the quotes still follow the book.
- **Not taken:** the top of the range, the nominee price ("Should I bid up to the persons national nominee price?": it leaves out that the party must win the state too), the book's own bid.
- **Back:** `IMM_PSP_BID_FRAC=0` in the launcher env and a restart; `IMM_PSP_BID_NOM_CAP=0` = the plain middle.

## 12/26: electability in the by-person fair

- **The question.** The stop at nominee x party treats every nominee as the party's average. Jack: "Is it because certain nominees would have a better shot in the general election?", then **"Yes build electability adjustment in case of upcoming renewal"**, for the four names it was offered for: Rubio, DeSantis, McEntee, Massie.
- **What the prices say** (12/27 01:16Z). President bid / nominee ask, before scaling: Rubio 45% to win if nominated, DeSantis 39%, McEntee 51%, Massie 66%, against a Republican party at 30c. But the president bids of all the Republicans add up to 34.9c against that 30c, so every one of them reads 16% too high; the fair divides that out.
- **Now, or over two weeks?** McEntee's middle over 14 days is 26% and DeSantis's is 33%: today's readings are jumps. So the fair takes the lower of the two.
- **The options** at the wave's own list sizes, rewards MODELLED at \$50 a market a week, "worth" by our own model (the same scaling at mid prices):

| Reading | Markets back | Rewards/day | Cash | If all fill, over what they are worth |
|---|---|---|---|---|
| now, not scaled | 14 (Rubio 7, DeSantis 5, McEntee 2) | \$5.86 | \$7,572 | \$186 |
| lower of now / 14 days, not scaled | 8 (Rubio 7, DeSantis 1) | \$4.58 | \$5,632 | \$17 |
| **lower of now / 14 days, scaled** | 4 (Rubio WI, NC, MI, GA) | \$1.53 | \$2,390 | none (\$175 under) |
| the stop alone, now, not scaled | 4 (DeSantis) | \$1.45 | \$2,588 | \$127 |

- **Lifts at 01:16Z:** Rubio +0.38, Massie the 0.5 cap, DeSantis +0.07, McEntee none (scaled, McEntee's 14-day reading is under the party's). Only Rubio's bring markets back. DeSantis's and McEntee's grow by themselves if today's prices hold; Massie's books bid well over even the capped limit.
- **The cap of 0.5:** Rubio's reading ran 0.16 to 0.49 over the 28 days to 12/27; Massie's reached 0.99, on a nominee price that went from 1.5c to 3.8c in two weeks.
- **Log odds, not a ratio:** 1.5x the party's price in a 63% state would be 95%.
- **An adding ask rises with it,** or our own bid could rest over our own lowest ask. Closes keep the plain range.
- **No exception for an independent run:** the state contract pays only if the person wins the state as the party's nominee.
- **Back:** `IMM_PSP_ELECT=0` in the launcher env and a restart.

## 12/27: asks under 10c rest 300

- **Asked for:** "Remove 10c ask but quote at 300 size and cap at 300 size" (Jack), after the dark-market rundown showed that the 10c rule was one reason markets sat dark.
- **What the rule held off:** 851 asks (662 D primaries, 166 R, 23 state winners) and 18 state-winner bids at 90c+. Jack named the asks, so the bids stay off.
- **What was missing:** `ALL:90.01:300` is not that. It would have rested the 18 bids, and the side-multiples file would have taken 325 of the asks to 375. So `--side-cap` takes a side: `ALL.ask:90.01:300`, exactly 300, no multiple or $ step.
- **Before going live:** the wave's real tune on copies of the live list. The new code without the setting changed nothing in 10,013 entries; with it, 849 asks went 0 -> 300, no bid moved and the ask trial's seven caps held.
- **MODELLED** (18:48Z books, 684 asks that can rest): $324 -> $409 a day, $193k more resting, 88 dark markets back. That is before the ~60% that comes in.
- **MEASURED at 300 before** (11/11-11/30, opening asks under 10c): 94 fills, 26,347 contracts, $25.4k of cash tied up, -$658 at 12/27 prices, about $33 a day. So the gain is thin and the cash is the limit: a filled ask ties up about $285 until it is bought back or the market settles.
- **Capped at 300 short:** the bot's limit per side is that side's size, so a filled ask does not refill.

## 12/27: the dark check names the pace rule (Jack: "Yes on dark alert")

- **The bug:** `dark_off_reason` called every market sized 0 on both sides `--side-cap`. At 20:03Z it listed 17 that way. All 17 had been switched off by the pace rule, and no live market was held by a true two-sided cap.
- **The fix:** the reason comes from the entry's own record: `pace_off` with a `set`, then `pre_off` (a 0 multiple), then a pin at 0, and only then "a side cap or the twin block". `whydark` and `darkcheck` now share it. One constant text a cause, because the alert groups rows by text.

## 12/29: the elections group breaker stops tripping on small asks and closing fills (Jack: "Yes")

- **What happened:** 12 trips on 12/28-12/29 against 12 in the 13 days before, 10 of the 12 on asks. Each took about 800 orders on about 1,000 markets off one side for 20 min.
- **The cause:** the 300-contract asks under 10c (live 12/27). The \$50 floor prices an ask at count x (100 - px), so 300 sold at 3c is \$291 and counts.
- **The rule, in the US general elections group only:** an ask fill counts toward a trip only at 500+ contracts, and a fill that does not leave our own position larger than it found it never counts, either side. Bids, the \$50 floor, 2 events, 10 min and the 20 min hold are unchanged.
- **Replay** (the trip rule on all 370 elections maker fills 12/14-12/29; it reproduces the 24 live trips): 10 trips, all bids, 1 of the last two days' 12. The 11/12 and 12/16 sweeps trip on the same fill. The same from 500 to 1,500 contracts; bids only = 11; closing fills alone = 16; a 3 min window = 15; 3 events misses the 12/16 sweep.
- **What the 24 holds kept us out of:** at most \$101 of losses (the cycle log's volume on every pulled market during each hold, every contract counted as ours: an upper bound).
- **Not covered by it any more:** small asks lifted across states under different names. One name across states is the candidate breaker's.
- **Read it:** `below_ask_ct` and `closing` lines in ws_group, and the same counters under `group_breaker` in the status file. **Off:** `IMM_SWEEP_GROUP_ASK_MIN_CT=0`, `IMM_SWEEP_GROUP_OPENING_ONLY=0`.
