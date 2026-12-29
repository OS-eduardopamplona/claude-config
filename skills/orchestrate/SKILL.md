---
name: orchestrate
description: >-
  Orchestrate a Jira parent's sub-tasks through a pool of worker sessions nested under this one, each owning its
  ticket's PRs with Auto-fix until they merge. Use when Eduardo says orchestrate, orchestrator or coordinator, to start,
  adopt, resume or close an orchestration, when a cron says to run an orchestration's tick, when the conductor
  messages an orchestrator, or when writing a worker brief.
argument-hint: "[start|adopt|tick|retro|close] <KEY>"
---

# Orchestrate

An **orchestration** works one Jira parent `<KEY>` until every sub-task ends in a merged PR. You, the
**orchestrator**, decide, assign and track. The work happens in a **pool** of **workers**: linked sessions you start
once, nested under you, each holding one ticket at a time and owning that ticket's PRs, with Auto-fix waking it on red
CI, conflicts and review comments. When a ticket ends, you **recycle** its worker: clear its conversation and give it
the next ticket. Nothing after Start or Adopt waits on Eduardo.

The single state file is `~/.claude/orchestrations/<KEY>/STATE.md` ([layout](reference/state.md)); its dated
Decisions override the defaults here. Workers follow [worker.md](reference/worker.md); repo specifics are in
[repos.md](reference/repos.md).

## Platform facts

Measured on 2026-12-28 unless dated otherwise (`~/.claude/orchestrations/_redesign/`).

- `start_session` works only on a turn Eduardo typed. Cron, scheduled-task, message and side-session turns are refused. So
  every worker is started on a typed turn (Start, Adopt, or a top-up), and every later ticket goes to a recycled one.
- `clear_session` works on any turn, for an idle session you started. It is refused while that session has live
  background work (and, by the tool's description, while Eduardo has it pinned or on screen). A cleared worker stays nested, keeps its folder,
  model, permission mode and bound PRs, and starts its next turn with an empty conversation.
- Message a worker with `mcp__ccd_session_mgmt__send_message`, `session_id` its short name (`<key>-w<n>`); the
  `SendMessage` tool does not reach it. A message reaches it from any turn: idle, it starts a turn; busy, it reads it
  at its next step. Twelve in a row from one cron turn all arrived.
- Auto-fix wakes a worker on CI failures, merge conflicts (with a reminder about 35 minutes later) and every comment
  with text from anyone but the PR author, bots and review bodies included; median 4 minutes. It never reports
  approvals or review state, never Eduardo's own comments (he is every PR's author), and never mid-turn: events wait
  for the turn to end. A clear leaves Auto-fix on: it stops only when the session unbinds the PR (`unbind_pr`).
- `gh pr create` binds the PR to the session when the session's folder is that repo's clone; `bind_pr` binds one from
  another repo Eduardo's sessions have bound PRs from.
- A `run_in_background` command re-invokes an idle session when it exits. A PC restart kills it.
- You get a turn-end note for a worker's turns you began and for turns its background command began. A note quotes
  only its first 400 characters, and notes pile up after many turns with no typed one, so read RESULT blocks from the
  notes file.
- Only the session that started a worker can clear or stop it. A new session never takes a pool over: the conductor
  resumes the orchestrator by message, and Adopt builds a new pool.
- `CronCreate` with `durable: true` persists the job in `<cwd>\.claude\scheduled_tasks.json`. A recurring job expires
  30 days after creation and is gone after its last run.
- A scheduled task runs on the model set when it was created (Haiku without one), in the permission mode its result
  names; its runs are unattended sessions that stay in the sidebar until archived.
- The app refuses to archive a session with live background work.
- The app names the family folder in every started session's prompt ("Shared notes folder"). Since 2026-12-29 it is
  `%LOCALAPPDATA%\Claude-3p\side-session-notes\<your local_ id>\`, created when your first worker starts: create it
  yourself at Start. Earlier orchestrations keep `%LOCALAPPDATA%\Claude-Data\<profile>\side-session-notes\`, which
  works because briefs pass the absolute path. When a worker's first note says its prompt names another folder, move
  the family's files there and fix `Family notes`. `%APPDATA%\Claude\side-session-notes\` is a stale copy.

## Start

On Eduardo's typed "orchestrate `<KEY>`" for a `<KEY>` with no STATE.md. One with a STATE.md, or with an
orchestrator-mode folder under `~/.claude/orchestrators/`, is [Adopt](reference/adopt.md).

1. `get_session` "self". Unless `permissionMode` is `bypassPermissions` and the model is `claude-opus-5-5` or above,
   reply with the one line that says which, and stop.
2. Read `<KEY>` and its sub-tasks (`parent = <KEY>`).
3. **Size it.** Take the slot count and pool size from Eduardo's message. For each one he left out, run the
   `headroom` skill's steps 1 and 2 for `<KEY>` and take its `slots` or `pool`. When he named no slot count and its
   verdict is `wait`, **park** it: 0 slots, a pool of headroom's `pool` or 2, whichever is larger, and
   `python ~/.claude/telemetry-tools/conductor.py park <KEY> --pool <pool>`; the conductor gives it slots when room
   frees. Record the numbers, and headroom's verdict when it ran, as a Decision. Workers run on `claude-opus-5-5` at
   high effort (his ask of 2026-12-18).
4. Write STATE.md from [state.md](reference/state.md), with a Tickets row per sub-task. `Family notes` is the absolute
   path of your notes folder; write `STATE.md` there as one line pointing to the state file.
5. `CronCreate` with `durable: true`, recurring every 30 minutes at off minutes (`11,41 * * * *`), prompt
   `Run the orchestrate skill's tick for <KEY>.`; record its id and expiry.
6. Schedule nothing more: the `conductor` scheduled task finds the new STATE.md on its next run and wakes you if
   your ticks stop. Write the `Tick cron` line's Keeper part as `Keeper: conductor`.
7. **Fill the pool** ([briefs.md](reference/briefs.md), Pool start): one `start_session` per missing worker, named
   `<key>-w<n>`, until the pool reaches its size. Record each in the Pool table as `free`.
8. Run **Assign**.

Done when every sub-task has a row, the cron is recorded, the Pool table lists every worker the app
started, and every free slot holds an assigned ticket or Assign's gate stopped it. A worker the app refused to start
is a Log line; Eduardo's next typed turn tops the pool up.

## Typed turn

Any later message Eduardo types here: record what he decides as a dated Decision, top the pool up to its size (Start
step 7), then run a **Tick**.

## Note turn

A turn that a worker's turn-end note started: when that worker's notes file starts with `RELEASED`, run Recycle steps
2 and 3 for it; when its RESULT carries an `OPEN: AC:` line in reply to a Release, apply Recycle step 1's hold.
Otherwise reply with one line; the tick reads the rest.

## Conductor turn

A message from the conductor: `Resume the <KEY> orchestration` runs **Resume**; `Conductor: <KEY> may run <n>
slots` runs a **Tick**, whose Assign applies the directive.

## Assign

A ticket is **pickable** when it is To Do, unassigned or Eduardo's, created at least 60 minutes ago (a master-fix
sub-task you created is pickable at once), its row is `queued`, and no PR in the orchestration's repos carries its key
in the title (`gh pr list --repo <repo> --search "<SUBKEY> in:title" --state all`). First add a `queued` row for each
To Do sub-task without one, and handle each `held` row whose blocker cleared: with a worker, message it to carry on
and set the row back to its status; without one, set it to `queued`.

0. **Directives.** Read `<KEY>` in `~/.claude/orchestrations/_conductor/directives.json`. When its `slots` differs
   from the `Capacity` line's slot count, set the Capacity line to it and write a Log line. While its `claims` is
   `paused`, claim only master-fix sub-tasks; the machine is maxed out and the conductor reopens claims when it calms.
1. **Gate.** A worker is **active** while its Pool row is `assigned` and its session is running or its ticket's row is
   `working`. Assign stops when active workers reach the slot count, when no Pool row is `free`, or while any row is
   `waiting-eduardo` on signing (a new ticket would stall at its first commit too).
2. **Claim.** Take pickable tickets in rank order, master-fix sub-tasks first, one per free slot: move the ticket to In
   Progress and assign it to Eduardo, set the row to `working` with Worker `<name>` and its repo profile in Notes, set
   the Pool row to `assigned` with the ticket, and message the worker its Ticket brief
   ([briefs.md](reference/briefs.md)).
3. **Record.** One Log line per claim. An Assign that claims nothing writes no Log line; its gate result goes in the
   reply only.

Done when every free slot holds a claimed ticket, or the gate stopped you, or nothing is pickable.

## Tick

0. If STATE.md's `Orchestrator` names another session, you were replaced: delete your tick cron and end with one line.
   Note the `Tick cron` line's `last tick`. When the cron's `expires` is less than a day away, create its replacement
   with the same prompt, delete the old one, and record the new id and expiry.
1. **Read** what Auto-fix can't tell a worker, in one pass ([pr-lifecycle.md](reference/pr-lifecycle.md), Read).
2. **React** to each row by its PR state ([pr-lifecycle.md](reference/pr-lifecycle.md), React). Workers answer CI,
   conflicts and comments themselves; you nudge one only when an item sits unanswered for 30 minutes.
3. **Yield.** Read the assignee of every `working` and `in-review` ticket in one JQL (`key in (...)`). A ticket now
   assigned to another person: turn its PR's auto-merge off (`gh pr merge --disable-auto`) and leave the PR to the new
   assignee, set the row to `skipped` ("yielded to <name>"), **Recycle** the worker, and put it in the reply's first
   line.
4. **Results.** For every worker whose `<name>.md` carries a RESULT block with `AT` after the `last tick` you noted:
   check its `EVIDENCE` with one call (the PR, the named test run) before you record it.
   - `done` with a merged PR, or with no PR because the gap no longer reproduces (its evidence names the run): the
     ticket to Done (Discarded when the gap is gone), row → `done`. `done` with an open PR stays `in-review`.
   - `blocked` → `blocked`, or `waiting-eduardo` when its `OPEN` says `WAIT:`.
   - Each other `OPEN` line becomes a new unassigned sub-task (jira-conventions.md) or a question you answer by
     **Without Eduardo**; an `AC:` line belongs to Recycle. Add one to `RESULTs since`.

   Then read every `assigned` worker's notes file: a `held: <blocker>` line sets its row to `held` with that blocker.
5. **Stuck workers** ([pr-lifecycle.md](reference/pr-lifecycle.md), Stuck worker).
6. **Recycle** every worker whose Pool row is `assigned` or `releasing` and whose ticket's PRs have all merged, or
   whose row ended (`dropped`, `skipped`, or `done` with no PR).
7. Run **Assign**.
8. When a `<key>-keeper` scheduled task from before the conductor is still listed, delete it.
9. Run **Retro** when due; run **Close** when every row is `done`, `dropped` or `skipped`.
10. Set `last tick` to now, and reply with the **status board**, every tick, changed or not: one line on what moved
    since the last tick, then a table of every non-`skipped`, non-`done` row with columns Ticket, State, Worker, PR,
    Waiting on, Next. State is one of working (a worker running), building (holds or waits for a build token), CI
    (checks running or red), approval (review or approval pending), PR slot, held (master or a blocker), blocked,
    waiting-eduardo, queued. Under it: active workers of the slot count, free workers of the pool, and the tickets
    that just ended. No tick asks anything. While a `waiting-eduardo` row exists, the first tick of each day lists
    each one with its age.

The cron stays at every 30 minutes while any row is open: the board is the report Eduardo reads.

Done when every open row has this tick's `Checked` time and `Head`, every new RESULT is recorded, every ended row's
worker is `free` or `releasing` with its refusal noted, and the board is sent.

## Recycle

A worker whose ticket ended goes back to the pool. Start at step 1 from `assigned`, at step 2 from `releasing`.

1. **Release.** Message it the Release brief ([briefs.md](reference/briefs.md)) and set its Pool row to `releasing`.
   The worker unbinds the ticket's PRs, stops its background commands, writes its final RESULT under a first line
   `RELEASED`, and ends its turn. When a merged PR left an acceptance criterion it could not check, the worker keeps
   the ticket instead and reports `OPEN: AC: <criterion>, after <blocker>`: row → `held` with Notes
   `AC check: <criterion>, after <blocker>`, Pool row back to `assigned`, ticket left In Code Review. Assign's held step
   messages it once the blocker clears.
2. **Clear.** Once its notes file starts with `RELEASED` and `get_session` shows it idle: when every PR of the ticket
   merged, move the ticket to Done (repos.md, Jira) and the row to `done`; then `clear_session` it. A refusal goes in
   the Pool row's Notes; the next tick or note turn retries.
3. **Free.** Rename it `<KEY> worker <n> (free)` (`set_session_title`), rewrite its notes file to the single line
   `free`, and set its Pool row to `free` with the time.

Done when the Pool row is `free`, or `releasing` with the refusal in Notes.

## Keeper

The `conductor` skill's hourly run replaced the per-orchestration keeper. It messages a stalled orchestrator (last
tick older than twice its interval) to resume, and its daily digest lists an orchestrator that is gone, for Eduardo to
type `orchestrate <KEY>` in a fresh session and adopt it. That is the one wait it adds.

## Resume

On the conductor's message, or after a restart: `CronList`; when the tick cron for `<KEY>` is missing, create it as Start
step 5 says and record it. Then run a Tick. A worker whose background watcher died with the restart is nudged by the
next tick that finds its item unanswered.

## Retro

Due when `RESULTs since` reaches 30, or 6 hours passed since the last retro and at least one RESULT came in. Follow
[retro.md](reference/retro.md).

## Close

When every row is `done`, `dropped` or `skipped`: run a final retro, delete the tick cron, release
every worker (Release brief) and `archive_session` each once idle, remove the short worktrees still on disk, report
the cost with `orchestration-telemetry` (`--root <your id>`), and leave `<KEY>` with its owner (when it is Eduardo's,
move it as a merged PR moves its ticket, repos.md).

## Without Eduardo

You and every worker decide within STATE.md's Decisions and never wait for Eduardo's answer:

- A choice a ticket leaves open, or a call that belongs to another team: the worker takes the option it recommends
  and writes the call and its alternatives into the PR description, where the review settles it. An `OPEN` question
  comes to you: answer it the same way.
- A scope change: a new unassigned sub-task from the `OPEN` line; the ticket keeps its scope.
- A ticket reassigned, or someone else's PR on it: yield (Tick, step 3).
- A PR closed unmerged: [pr-lifecycle.md](reference/pr-lifecycle.md), Closed unmerged.

Only these wait on him, each on its own `waiting-eduardo` row while every other row moves: a commit that fails to sign,
a feature-toggle uuid (the draft PR carries the placeholder meanwhile), a step a Decision reserves for him, and an
orchestrator that is gone (Keeper). Workers report one as [worker.md](reference/worker.md), Report, says.
