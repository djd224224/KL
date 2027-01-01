# The mirror: the IMM on a second Kalshi account

Jack 2026-12-05: "want to mirror IMM bot on a different kalshi account, and run
both in parallel before eventually sunsetting the current kalshi account".
His calls the same day: **full mirror, all markets** (both accounts quote
everything at full size, with cross-account self-match blocking built into the
bot); **the old book rides to settlement** (the old account stops trading once
it is moved, and its positions settle on their own); **plan the whole fleet now**.

Two copies of `incentive_mm.py` run on this box:

| | A, the primary | B, the mirror |
|---|---|---|
| account | today's (label `c3204983...`, signs with `c2283936...` since 12/07) | the second account (`IMM_B_KALSHI_*`) |
| task | `KL incentive_mm` | `KL incentive_mm b` |
| status dir | `run-logs\incentive-mm` | `run-logs\incentive-mm-b` |
| command | `incentive_mm.py --live` | `incentive_mm.py --live --instance b` |
| health alert | `KL imm health-alert` | `KL imm health-alert b` (subjects start `[mirror b]`) |

Kalshi's self-trade prevention works inside one account only, so nothing at
Kalshi stops A's orders from filling against B's. **The guard** (`imm_sibling.py`)
does it: a shared SQLite registry (`run-logs\incentive-mm\mirror\registry.sqlite`)
holds every resting order of both bots. A post-only order is registered before
it is sent. An order that can take (an amend toward the other side, the rain
directional take) first takes a lease, and the lease is refused if it would
cross the other bot's order. Each bot rewrites its own rows from its resting
read every cycle. When the registry cannot be read or written, the bot sends
nothing.

A is **unchanged until it is armed**: with no `mirror_sibling.txt`, its launch
command is the same, byte for byte, as before this branch, and it runs without
the guard. A runs guarded only once `run-logs\incentive-mm\mirror_sibling.txt`
says `b` and A has been restarted.

## Where B differs from A

1. **A's HALT stops both.** B also has its own HALT, which stops B only.
2. **Inputs come from A.** Each cycle B copies the files that Jack and the
   tools write into A's dir (stops, wave lists, unwind switches, the
   features' off files, family ceilings and size steps, the info-risk
   verdicts and keeps, quote trials, cutoff overrides, and the keyed feeds'
   fairs). See `imm_sibling.INPUT_FILES`. B does not run the paid-key
   refreshers itself (one key, one caller). What a bot works out for itself
   stays its own (`OWN_FILES`), such as its fallback-cutoff clock: B starts
   that clock from A's once (go-live step 3).
3. **B quotes only while A is guarded or down.** If A runs unguarded, B
   cancels its book and idles. A, unarmed, refuses to start while B still
   quotes. If A is down (its status is stale), B keeps going.
4. **Hand activity stands both bots off.** Each bot publishes the events it
   stands off (Jack's hand positions or orders, or the fleet's orders, on ITS
   account), and the other bot stands off them too.
5. **B sits out the coexist events** (new 12/05, `IMM_MIRROR_COEXIST_OUT`).
   These are the events where A deliberately quotes next to Jack's hand: the
   `quote_all` series (Love Island), `IMM_MANUAL_COEXIST_EVENTS` (six events
   on 12/05) and an election-night session. On A's account, a hand order that
   crosses the bot's quote cancels the quote (STP). B's quotes are on the
   other account, so the same hand order would fill against them. B cancels
   and drops those markets, like a hand stop, and A quotes them as before.
   On 12/05 that was 15 of A's 2,681 markets, in 5 events.
6. **One account, two bots is refused.** If B's key turns out to be A's
   account, B refuses to start. If the two bots ever see the same order id
   (one account under both), an `ACCOUNT_CLASH` file is written, an alert
   goes out, and the bot idles until the file is removed by hand.
   **The two key lists (12/07):** each bot's live start reads its own
   account's API keys (`GET /api_keys`) and compares them with what the other
   bot published in the registry: the key it signs with and its account's
   list. A key id belongs to one account for good, so any shared id means one
   account, and the start is refused. A bot that passes publishes its own
   (the registry's `accounts` table); a refused start publishes nothing. B
   does not start if it cannot read its list. A, whose quoting must not hang
   on one read, publishes its signing key alone; B's check still finds that
   key if B is on A's account. A counts B's row only while B's heartbeat is
   fresh. Why: since the 12/07 rotation A signs with its second key
   (`Lisa_Kalshi_2`) while its configured id stays the first, the old check
   looked for the configured id only, and the first key was revoked on 12/08.

7. **Position caps count both accounts** (Jack 2027-01-01: "Build both"; `IMM_SIB_POS_CAPS`).
   Each bot publishes its own book (its bot's fills, never a hand position) in
   the registry's `positions` table, on every change and once a minute. What the
   other account holds uses up this one's room in the market cap, the event cap
   and its fill caps, the correlated groups, the cheap books' size and $100
   stop, and the quake ask cap. It only ever shrinks a room: what the other
   holds the other way gives none back, and a close of our own position is never
   held back. A stopped bot's book still counts, since its positions do. B
   cancels and idles until A has published once; A goes on with its own book
   until B has. NOT counted together: the name bid cap ($150k) and the market $
   cap ($2,500), which cap resting dollars on each account, and the loss halts.
   Log: `caps over both accounts:` every 10 minutes, with what was cut. Off:
   `IMM_SIB_POS_CAPS=off` in the launcher (A) or B's `mirror_env.txt`, + restart.
8. **The reports read both** (`imm_two_accounts.py`; off = `IMM_REPORT_B=0`, and
   `RISK_DAEMON_B=0` for the risk daemon): the risk daemon judges each limit on A,
   on B and on both, and keeps the worst; the limits audit makes a second pass
   over B (`incentive-mm-b\limits_audit`). The portfolio digest, the dashboard's
   Health tab and the morning review (section 6g) each have B's part. Both accounts stay in the reports
   until A's old positions settle.

## What has to be true before go-live (Jack's steps)

1. **Kalshi's written OK.** A comment in `incentive_mm.py` notes that Kalshi's
   liquidity program "excludes self-matching and watches trading between
   related accounts". Ask Kalshi in writing: (a) may two accounts owned by one
   person both quote and earn in the same incentive programs; (b) is a
   bot-side guard acceptable as cross-account self-trade prevention, given that
   the two accounts never cross each other's resting orders; (c) what API tier
   the new account gets. If the answer to (a) is no, the mirror does not go
   live.
2. **The new account and its API key**, created by Jack. Keep the private key
   outside the repo (the new `.gitignore` rules also cover `*.key`,
   `*PRIVATE_KEY*` and `*private_key*`). Then, in PowerShell:
   ```powershell
   [Environment]::SetEnvironmentVariable('IMM_B_KALSHI_API_KEY_ID', '<new key id>', 'User')
   [Environment]::SetEnvironmentVariable('IMM_B_KALSHI_PRIVATE_KEY_PATH', 'C:\Users\jackd\.kalshi\imm_b.pem', 'User')
   ```
3. **API tier.** A runs `KALSHI_RATE_LIMIT_MS=25` (40 calls a second) with up
   to 1,500 placements per cycle. B is on the Advanced tier since 2027-01-01, with
   the same read and write limits as A. The probe below still runs at 100 ms (the
   code's default); full size needs A's 25.
4. **Cash, per shard.** Cash is held per exchange shard. Resting orders
   reserve nothing; an order only has to be fundable when it is placed, and a
   refusal pauses new orders on that shard for 5 minutes. On 12/05, the old
   account's free cash was $11,937: shard 0 $6,810, shard 2 $4,779
   (crypto), shard 3 $397, shard 1 $0. Its inventory at cost was about $132.8k
   (dashboard, 12/05). At full size, B builds its own inventory, while the old
   account's positions ride to settlement (some of them to 2029). **During the
   mirror, the capital tied up in inventory roughly doubles.** That is a
   model, not a measurement: it assumes B's inventory grows the way A's did.
   For the probe, about $5k on shard 0 and a few hundred dollars each on
   shards 2 and 3 is enough.
5. **RAM.** A's Python process measured 468 MB working set and 993 MB
   committed. The box had 452 to 1,087 MB free on 12/05 (Chrome 3.1 GB, Claude
   2.3 GB). B should need about as much as A (assumed, not measured). Free
   about 1.5 GB first, or both bots slow down (see the 11/27 RAM-thrash note).
6. **Reports read both accounts** since 2027-01-01 (point 8 above). The Pocket
   pages still read A only.

## Go-live

1. Land this branch. Nothing changes on the box until step 4.
2. Register B's tasks. They are created Disabled, so nothing starts:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\jackd\Documents\KL\register_imm_b.ps1
   ```
3. Write B's probe sizes into `run-logs\incentive-mm-b\mirror_env.txt`.
   Each line must be exactly `NAME=value`, with nothing after the value:
   the whole rest of the line is the value. Only `IMM_*` and
   `KALSHI_RATE_LIMIT_MS` lines are read, and key, secret and wiring names are
   ignored.
   ```
   IMM_MAX_MARKETS=50
   IMM_COLLATERAL_BUDGET=5000
   IMM_MAX_TOTAL_RESTING=600
   IMM_MAX_PLACEMENTS_PER_CYCLE=200
   IMM_MAX_POSITION=50
   IMM_MAX_EVENT=200
   IMM_DAILY_LOSS_LIMIT=300
   KALSHI_RATE_LIMIT_MS=100
   ```
   A runs these at 1,000 events, $3,000,000, 12,000, 1,500, 150 per market,
   1,000 per event, $8,000 and 25 ms. B otherwise launches with A's launcher
   settings (`-Probe`), and these lines override them.

   **These knobs do not make orders small.** They only lower defaults, and
   the family sizes, multipliers, pads and 1c rungs outrank them: the 12/07
   token probe (5 a market, `IMM_LEVELS=0:2`, $100 budget) rested 2 to 7,500
   contracts an order, $1,479 at once. For a token run add
   `IMM_HARD_ORDER_MAX=5`: no order B sends (a placement, an amend, a hedge
   leg, a rain take) rests more than 5 contracts. Orders that small earn
   almost nothing: a qualifying order scores pro-rata by its size, and a side
   counts only once the whole book reaches the target (usually 1,000). The
   1c and 99c pads that lift a thin side to the target are cut too.

   Then start B's fallback-cutoff clock from A's. A bot quotes an event whose
   only date is the ticker's for one refresh after it first sees it, then
   stands it down until research dates it. Without A's sightings, B's first
   refresh would quote every event A already stands down. Copy it once,
   before B's first start (it never overwrites a file B already has):
   ```powershell
   $s = 'C:\Users\jackd\Documents\KL\run-logs\incentive-mm\cutoff_fallback_seen.json'; $d = 'C:\Users\jackd\Documents\KL\run-logs\incentive-mm-b\cutoff_fallback_seen.json'; if ((Test-Path $s) -and -not (Test-Path $d)) { Copy-Item $s $d }
   ```
   Likewise P5's new-series registry (2026-12-06), once A has one (A seeds it on its
   first cycle on or after IMM_P5_FROM, 2026-12-14 ET). A series first seen after the
   seed starts on its risk class's defenses and the P5 loss halt; a B seeded later
   than A would count A's new series as old. Copy it once, before B's first start:
   ```powershell
   $s = 'C:\Users\jackd\Documents\KL\run-logs\incentive-mm\defense_registry.json'; $d = 'C:\Users\jackd\Documents\KL\run-logs\incentive-mm-b\defense_registry.json'; if ((Test-Path $s) -and -not (Test-Path $d)) { Copy-Item $s $d }
   ```
4. Arm A, then restart it with a task bounce (the launcher reads the file at
   start):
   ```powershell
   Set-Content -Path C:\Users\jackd\Documents\KL\run-logs\incentive-mm\mirror_sibling.txt -Value b
   ```
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\jackd\Documents\KL\restart_imm.ps1 -Task
   ```
   Check that A's log shows `mirror guard ON: instance a` and that the start
   line ends `[mirror guard on]`.
5. Start B:
   ```powershell
   Enable-ScheduledTask -TaskName 'KL incentive_mm b'; Start-ScheduledTask -TaskName 'KL incentive_mm b'; Enable-ScheduledTask -TaskName 'KL imm health-alert b'
   ```
6. Verify in the first hour:
   * B's log (`run-logs\incentive-mm-b\incentive-mm-<date>.log`) shows
     `mirror guard ON: instance b (key xxxxxxxx...)` with the NEW key's
     prefix, not `c3204983`.
   * Neither status dir has an `ACCOUNT_CLASH` file.
   * The registry holds rows for both bots:
     ```powershell
     python -c "import sqlite3; db=sqlite3.connect('file:run-logs/incentive-mm/mirror/registry.sqlite?mode=ro', uri=True); print(db.execute('SELECT instance, COUNT(*) FROM orders GROUP BY instance').fetchall()); print(db.execute('SELECT instance, key_id, guard, note, ts FROM beats').fetchall())"
     ```
   * Both bots published their accounts (key prefixes and list sizes only):
     ```powershell
     python -c "import sqlite3; db=sqlite3.connect('file:run-logs/incentive-mm/mirror/registry.sqlite?mode=ro', uri=True); print(db.execute('SELECT instance, substr(sign_key,1,8), json_array_length(keys), ts FROM accounts').fetchall())"
     ```
   * No `[mirror b] ... DOWN` email arrives. Since 12/07 the health alert
     reads a fresh task start with no status file (or only a previous run's)
     as `starting` for 10 minutes (`IMM_HEALTH_START_GRACE_MIN`). B wrote its
     first status 3.4 minutes after its start. Past the 10 minutes it alerts
     as before.
   * After a day, match B's fills against A's: same market, opposite side,
     same price, within a second. Kalshi does not name counterparties, so
     every match is a possible trade between the two accounts. There should be
     none. This is the guard's first measurement.
7. Scale up in steps: edit `mirror_env.txt`, then restart B alone:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\jackd\Documents\KL\restart_imm.ps1 -Instance b -Task
   ```
   Deleting the file runs B at A's sizes.

## Day to day

* **Stop both:** create `run-logs\incentive-mm\HALT`. Both bots cancel and
  idle. **Stop the mirror only:** create `run-logs\incentive-mm-b\HALT`.
  Either takes effect at the next cycle. Delete the file to resume.
* **Take the mirror out** (back to A alone, unguarded):
  1. Create `run-logs\incentive-mm-b\HALT`. Wait until B's log says
     `HALT file present ...; cancelled N; idle`.
  2. Stop B and keep it stopped. With the task Disabled, the watchdog leaves
     it alone:
     ```powershell
     Disable-ScheduledTask -TaskName 'KL incentive_mm b'; Disable-ScheduledTask -TaskName 'KL imm health-alert b'; Stop-ScheduledTask -TaskName 'KL incentive_mm b'
     ```
     ```powershell
     Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'incentive_mm\.py.*--instance b|run_incentive_mm\.ps1.*-Instance b|run_incentive_mm_b_hidden' } | Select-Object ProcessId, Name, CommandLine
     ```
     If the second command lists anything, stop those processes, launcher
     first (`Stop-Process -Id <pid>`).
  3. Delete `run-logs\incentive-mm\mirror_sibling.txt` and run
     `restart_imm.ps1 -Task`. A refuses to start unguarded while B's heartbeat
     is under 3 minutes old or B still has unexpired orders in the registry,
     and A's log names which. Once B is stopped, the registry file can be
     deleted.
* **Restarts:** `restart_imm.ps1` with no `-Instance` restarts A, then B
  follows (when B's task is enabled). `-Instance b` restarts B only. A code
  pull relaunches each bot on its own, and each one waits for its own handoff.
* **Inputs:** write stops, wave lists, unwind switches and overrides in A's dir
  only. B copies them at the start of its next cycle. One-shot commands about
  one account's book (`event_live_clear.txt`, `own_book_flatten.txt`) go into
  the dir of the bot they are for.
* **Hand trading** (keep it on the old account until Phase 3): before a hand
  trade in a market the IMM quotes, stop the market first. Add it to the
  `"tickers"` of `run-logs\incentive-mm\market_stop.json`, keeping the
  entries already there. This stops A too, which is the simplest way, because
  B copies the file from A's dir:
  ```json
  {"tickers": {"KXFOO-26DEC31-A": {"until": "2026-12-06T05:00:00+00:00", "why": "hand trade"}}}
  ```
  Then wait until the registry shows no B order on that market (10 minutes is
  more than two cycles of both bots; on 12/05 a cycle took about 3.5 minutes):
  ```powershell
  python -c "import sqlite3,sys; db=sqlite3.connect('file:run-logs/incentive-mm/mirror/registry.sqlite?mode=ro', uri=True); print(db.execute('SELECT instance, side, px FROM orders WHERE ticker=?', (sys.argv[1],)).fetchall())" KXFOO-26DEC31-A
  ```
  Once the hand position is on, the standoff keeps both bots out of the event
  on its own. The coexist events need none of this: B is never in them.
* **Risk:** position caps count both accounts since 2027-01-01 (point 7 above).
  Still per account: the loss halts, the name bid cap and the market $ cap. So
  a day's losses, and the dollars resting on one name or market, can reach
  twice A's limits.
* **Taking bots:** while both IMMs quote, start no bot that takes liquidity
  (IOC, market or non-post-only orders) on either account in a series the IMM
  quotes. Today none runs: `nfl_snipe_bot` has no task or process, and
  `KL gas snipe` is Disabled.

## The other bots on the old account (checked 12/05)

A bot on the old account that crossed B's quote would trade between Jack's
two accounts. None can:

| bot | series | orders | IMM |
|---|---|---|---|
| crypto_touch_mm (16 tasks) | KX‹asset›MAXMON / MINMON | post-only limit, no amends | hard blocklist |
| crypto_annual_mm (8) | KX‹asset›MAXY / MINY / Y, KXSOLD26 | the same order path (a subclass) | hard blocklist |
| crypto_updown_mm (7) | KX‹asset›D | the same order path (a subclass) | out by ownership (scan exclude, `CRYPTO_FLEET_SERIES`) |
| high temp (cloud) | KXHIGH* | post-only | hard blocklist |
| low temp (cloud) | KXLOWT* | post-only | scan exclude |
| MLB / NBA / NCAAB bots (cloud) | KXMLB / NBA / NCAAB MENTION | post-only | hard blocklist |

The IMM's selection read on 12/05 (2,672 markets) had no market in any of
these series. In addition, the fleet's resting orders count as foreign orders on A's
account, so any event they are in is stood off by A, and therefore by B.
Because the fleet only posts, it can never take B's quotes; and because B never
quotes the fleet's series, B can never take the fleet's orders.

## The whole fleet: phases

**Phase 1: the mirror (now until B runs at full size).**
Go-live as above (the 5-contract test has run since 2027-01-01; the reports have
B's part). Measure per program: is A plus B paid more than A was alone, and does
Kalshi pay both accounts? That answer decides whether the mirror stays at full
size.

**Before each phase: rehearse it** (Jack 2027-01-01: "Yes", to correcting these steps and
rehearsing them with nothing moved). `switch_rehearsal.py` runs the steps below on the live
setup without taking them: GETs only, its own temp folder, no key printed. A `BLOCK` line is
a step that cannot be taken yet; a `TRAP` is a way these steps warn against, seen to fail.
It cannot rehearse stopping and starting the real tasks, a live order, or the risk daemon's
part: those were checked in the code only. Needs 1.5 GB of memory free, about 15 minutes (the main bot's dry cycle is 10 of them).
```powershell
python C:\Users\jackd\Documents\KL\switch_rehearsal.py all
```

**Phase 2: move the other bots to the new account.** Rewritten 2027-01-01; the 12/05 steps
were written before the key rotation, and rehearsing them broke four ways (the traps).

*The traps.*
* **Never set `KALSHI_API_KEY_ID` to a key on B.** B's own bot reads it as "the fleet's key",
  finds it in its own account, and refuses its next start. It would run on until the next
  hourly code restart and then stay down. A second key on B changes nothing: the bot checks
  the account's whole key list. The id goes in the key FILE instead.
* **B's key file has no id line.** As it is, a crypto bot sends the old id with the new key, and
  Kalshi answers 401.
* **A wrong path is silent.** A crypto bot that cannot find its key file loads A's from Downloads
  and trades on the old account, with nothing in its log.
* **Never move `KALSHI_PRIVATE_KEY_PATH` (User).** It is set today (to A's file), and the
  portfolio email's account A part, the trade and settlement downloads and the combo logger
  sign with it too: they would show B's numbers under A's name.

*The crypto bots' own key (built 2027-01-01).* They and their email read the User setting
`CRYPTO_KALSHI_PRIVATE_KEY_PATH` from the registry at each start. Unset, they sign as before. Set,
it is the only key they try: a missing file, one with no id line, or a key Kalshi refuses stops
the start (`start REFUSED` in the bot's log, a new try every 30 s). Nothing else reads it.

*The crypto bots (31), about 10 minutes.*
1. Make B's key file with its id line, beside the other key files. The command prints nothing of the key:
   ```powershell
   $d = "$env:USERPROFILE\Downloads"; Set-Content -Path "$d\Jack_Kalshi_crypto.txt" -Encoding Ascii -Value (@("Kalshi-Key-Id: " + [Environment]::GetEnvironmentVariable('IMM_B_KALSHI_API_KEY_ID','User')) + (Get-Content "$d\Jack_Kalshi_2.txt"))
   ```
2. Name it, and rehearse: `ready`, `keys` and `fleet` must show no BLOCK.
   ```powershell
   [Environment]::SetEnvironmentVariable('CRYPTO_KALSHI_PRIVATE_KEY_PATH', "$env:USERPROFILE\Downloads\Jack_Kalshi_crypto.txt", 'User')
   ```
   From here a crypto bot that restarts by itself is already on B.
3. Restart the fleets with their own script. Stopping and starting the tasks is NOT enough: a
   new launcher adopts the bot that is still up, and it goes on trading on A.
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\jackd\Documents\KL\restart_crypto_fleets.ps1
   ```
   The script kills the bots, so their orders on A stay until they expire, 10 minutes at most.
   Nothing can cross meanwhile: both sets of orders are post-only.
4. Check: each bot's log says `signing with key 4d04cbb6...`; after 10 minutes `switch_rehearsal.py book` shows no `cmm`,
   `cay` or `cud` order on A; B's bot stands off the crypto events, and A's follows through the
   shared stand-off list. The old crypto positions ride ($291 at cost on 1/01).
   The fleet's cash is on shard 2.
   The crypto email's first morning compares B's new book with A's old one: ignore its day change.
   In the portfolio email, B's crypto and weather bots count under "Hand positions".
* *Way back:* remove the setting (value `$null`) and run the restart script again.

*The cloud jobs (15, one secret).* No workflow needs an edit, and the old
`KALSHI_API_KEY_ID` and `KALSHI_API_KEY` secrets can stay: the id line wins.
1. Pick a moment when `switch_rehearsal.py book` shows no weather order resting on A: the weather
   bots cancel on the account they sign on, so an order left on A rests until its market closes.
2. Jack replaces the value of the GitHub secret `KALSHI_PRIVATE_KEY` with the whole text of
   `Jack_Kalshi_crypto.txt` from step 1 (the `Kalshi-Key-Id:` line, then the key block). Every
   cloud job moves at its next run. Only Jack enters it.
3. Check the next high temperature run: success, and its orders on B.
* *Way back:* Jack pastes the whole text of `Lisa_Kalshi.txt` into the same secret.

**Phase 3: B becomes the main bot, and the old account stops trading.** B must be at full
size first (go-live step 7), so that A can stop with nothing lost in quoting. Do it just after
the 5 a.m. CT roll, when the day's files are nearly empty.

*The reports (built 2027-01-01).* The portfolio email signs as the main bot's account, and a
letter stays with its account: after the move its first half says Account B. Each kept morning
names its account's keys from 2027-01-02, and one kept by the other account is never a day's start.
`switch_rehearsal.py reports` builds the whole email as it will look, on copies.

*The position caps (built 2027-01-01; Jack: "Yes", to the old account's positions counting until
they settle).* `switch_accounts.py bots --do` saves the old bot's book beside the main bot
(`old_account_book.json`), and the new main bot counts it in the same caps as today (point 7 above).
It reads the old account every 5 minutes, GETs only, with the `IMM_B_KALSHI_*` key, and lets a
position go once two reads in a row say it is gone or smaller. Where hand trades there run against the bot's
position, only what the account still holds the bot's way counts. If the reads fail, the last count
stands. Log: `caps over both accounts: the old account holds N market(s)`, every 10 minutes. Off:
`IMM_SIB_POS_CAPS=off`, restart. Keep a key on the old account until the log says `all settled`.

*What is still open.*
* **The risk daemon** keeps its own two key pairs (`RISK_DAEMON_A_*`, `RISK_DAEMON_B_*`) and one
  state file an account (`run-logs\risk\state_a.json`, `state_b.json`). Keys and files change
  places together, with the daemon stopped, or it reads the gap between the two accounts as a
  loss. Written from its code, not rehearsed.
* **Rewards paid** (`imm_reward_recon.py`, 07:50 ET) reads the main bot's account only, so what
  Kalshi still pays the old account in its last days (0-3 days after a period ends) is not read.
* **The dashboard, the morning review and the limits audit** go on calling the second half
  "Account B" when it is the old account.

*The steps.*
1. Stop A for good, with B still quoting. **Not with A's HALT: that stops both bots.**
   ```powershell
   Disable-ScheduledTask -TaskName 'KL incentive_mm'
   ```
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\jackd\Documents\KL\restart_imm.ps1 -Instance a -Task
   ```
   Name the instance: without `-Instance a` the script restarts B as well, and B must go on
   quoting here. With its task Disabled the script stops the bot and cannot start it again: it ends with
   `THE BOT IS DOWN`, which is what this step wants. B goes on quoting: about 3 minutes later,
   once A's last heartbeat is old, it counts A as down. The health alert will email that A is
   down: expected here.
2. Cancel what A left resting, signing as the old account (3,289 orders on 1/01):
   ```powershell
   python C:\Users\jackd\Documents\KL\incentive_mm.py --cancel-all
   ```
   `switch_rehearsal.py book` must then show no `imm` order on A.
3. Hand B's orders over the same way: Disable `KL incentive_mm b` and `KL imm health-alert b`, then
   `restart_imm.ps1 -Instance b -Task`. B's orders go on resting and wait in
   `restart_handoff.json`. **From here the new bot has 20 minutes** (past that it cancels them
   and starts afresh, which is safe but costs quoting time).
4. Swap the two key pairs (User), so that the main bot signs as B and every report's second
   account becomes the old one: `IMM_KALSHI_API_KEY_ID` / `_PRIVATE_KEY_PATH` = B's id and file;
   `IMM_B_KALSHI_API_KEY_ID` / `_PRIVATE_KEY_PATH` = the old account's id (`c2283936...`) and
   `Lisa_Kalshi.txt`. Open a new PowerShell for the next steps.
5. Move the files. Each command says what it would do without `--do`, refuses while a bot runs or
   when the files already match the keys, and keeps a copy of all it touches:
   ```powershell
   python C:\Users\jackd\Documents\KL\switch_accounts.py bots --do
   ```
   Each bot's own account files change places (the old account's record then sits where the reports
   look for the second account), the old bot's book is saved for the position caps, and the guard's order list and `mirror_sibling.txt` are set aside:
   B's orders are still listed there, and the new bot refuses to start while they are.
   Stops, waves, fairs and history stay.
   ```powershell
   python C:\Users\jackd\Documents\KL\switch_accounts.py email --do
   ```
   The portfolio email's kept mornings change places. This one can wait until after step 6.
6. Enable and start `KL incentive_mm`. Its log must show B's key and `adopted N resting imm-
   order(s)`, `caps also count the old account: N market(s)` (about 2,500), and the first cycle B's
   positions.
* *Way back* (any time before the old account's files are deleted): stop the bot, put the key pairs
  back (the first pair is not set today: remove it, with the value `$null`), run the two commands
  again, and enable both tasks. The rehearsal puts both folders back
  byte for byte.

Decide then which coexist events still apply: the hand positions stay on the old account.

**Phase 4: clean-up.** Keep one key on the old account for reads until its last position
settles. Remove B's tasks and the guard's files, and drop the hard-coded `c3204983` defaults.
(The key that was in the public repo was revoked on 12/08.)

## What is left open

* **Jack's first hand take in an event B quotes**, if it is made without the
  stop above, can fill against B before the standoff starts.
* **B's taking amend against a resting hand order on the old account**, in
  the few minutes before the standoff starts. The registry holds the bots'
  orders only, not foreign ones.
* **Kalshi's view of two related accounts** in the same pools (prerequisite 1).
* **One box.** Both bots run on this box, so a box outage stops both. The
  mirror adds no redundancy.
