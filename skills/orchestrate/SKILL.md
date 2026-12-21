---
name: orchestrate
description: >-
  Orchestrate a Jira parent's sub-tasks as worker sessions, each ending in a merged PR. Use when asked to orchestrate or
  work through a ticket's sub-tasks, to resume or close an orchestration, when a cron or scheduled task says to run an
  orchestration's tick, slot run, keeper or retro, or when writing a worker, cloud worker or relay brief.
argument-hint: "[start|resume|tick|pickup|slot|keeper|retro|close] <KEY>"
---

# Orchestrate

An **orchestration** works one Jira parent `<KEY>`: one **worker** session per sub-task, each ending in a merged PR.
You, the **orchestrator**, decide, track and react; workers write the code. Its single state file is
`~/.claude/orchestrations/<KEY>/STATE.md` ([layout and statuses](reference/state.md)). Eduardo's dated decisions in it
override the defaults here. Repo specifics (paths, CI, merge policy, Jira transitions) are in
[repos.md](reference/repos.md). It runs without Eduardo: after Start, nothing waits on his answer or his click except
the few waits **Without Eduardo** lists.

## Platform facts

- `start_session` works only on a turn Eduardo typed; a cron, scheduled-run or side-session-event turn gets a card.
  `run_scheduled_task` works on every turn, so each local worker is the run of a **slot task**: a scheduled task with
  no schedule, which the orchestrator runs when it claims a ticket. A task refuses a second run while one is in
  progress, hence one task per slot. Eduardo's slot count at Start is his standing ask for these runs.
- A slot run is not a linked child: it sends no turn-end note, and `rollup.py --root` does not count it. The tick reads
  its session and its notes file instead. A linked session's note quotes only its first 400 characters, so read every
  RESULT block in its notes file.
- A scheduled task runs on the model set when it was created; with none, it ran on Haiku at medium effort, so Start
  always sets one.
- The tick cron is session-only: it ends with the orchestrator's session (PC off, app restart). The **keeper** task
  takes over within about an hour.
- The app's notes folders are under `%LOCALAPPDATA%\Claude-Data\<profile>\side-session-notes\`; find it with
  `ls -d "$LOCALAPPDATA"/Claude-Data/*/side-session-notes`; a session's own folder is `<that root>\<its local_ id>\`.
  `%APPDATA%\Claude\side-session-notes\` is a stale copy the app does not read.
- After about 10 cross-session messages with no turn from Eduardo, the app holds further ones, and a session in
  another permission mode may hold one for his approval. So no step depends on a message arriving: a worker that has
  not acted on one by the next tick is stuck, and a fresh slot run takes its ticket over
  ([pr-lifecycle.md](reference/pr-lifecycle.md), Stuck worker).
- The app refuses to archive a session with live background work. Put `archive refused` in the row's Notes; every
  tick retries those rows, and Close lists the ones left in its reply.
- A recurring CronCreate job expires 30 days after creation; its result gives the term. Recreate it with the same
  prompt on the first tick on or after `expires`, delete the old one, and update STATE.md.

## Start

1. Read `<KEY>` and its sub-tasks (`parent = <KEY>`).
2. Ask Eduardo one question, how many tickets to work at once (the slot count), and record his answer as a Decision.
   Unless his answer names another model or withholds the OK, every orchestration's scheduled tasks run on
   `claude-opus-5-5` at high effort (his ask of 2026-12-18; set `model` and `effort` on every slot and keeper task), the model he named for both of December 2026, and each worker is archived, its short worktree
   removed, on the tick its row reaches `done`, `dropped` or `skipped` (his standing OK of 2026-12-14).
3. Write STATE.md from [state.md](reference/state.md), with a row per sub-task. `Family notes` is the absolute path of
   your own notes folder (Platform facts); write `STATE.md` there as one line pointing to the state file.
4. CronCreate every 15 minutes with the prompt `Run the orchestrate skill's tick for <KEY>.`; record its id, interval
   and expiry.
5. Create the scheduled tasks with the model from step 2, and record them in `Capacity` and `Keeper`:
   - per slot, `<key>-slot-<n>` (key in lower case; its runs report it as `scheduledTaskId`), no schedule, prompt
     `Run the orchestrate skill's slot run for <KEY>.`
   - `<key>-keeper`, hourly at an off minute (`<m> * * * *`), prompt `Run the orchestrate skill's keeper for <KEY>.`
6. Run **Pickup**.

Done when every sub-task has a row, the cron, slot tasks and keeper are recorded, and every free slot runs a ticket or
the gate stopped Pickup.

When Eduardo later changes the slot count, create the missing slot tasks or delete the highest-numbered ones whose
latest run is not running, and update `Capacity`.

## Resume

A new session taking over `<KEY>` (on Eduardo's typed turn, or the keeper): read STATE.md, set the `Orchestrator` line
to your id, write the pointer in your own notes folder, SendMessage every live cloud relay your id, and
create the tick cron with the prompt from **Start**, writing its id, interval and expiry into `Tick cron` and deleting
any older tick cron for `<KEY>` that `CronList` shows. `Family notes` keeps its path.

## Pickup

A ticket is **pickable** when it is To Do, unassigned or Eduardo's, its row is `queued`, and no PR in any of the
orchestration's repos has its key in the title (`gh pr list --repo <repo> --search "<SUBKEY> in:title" --state all`).
First add a `queued` row for every To Do sub-task without one, and set each `held` row whose blocker cleared to
`queued`. A held row that already has a worker: SendMessage it to carry on and set the row to `working`; the tick
watches blockers, since a worker's own watch stops once its session goes idle.

1. **Gate.** Stop only when active workers reach `Capacity`. Machine load never stops a claim: a worker builds
   and runs only its own targeted tests (repos.md, Shared machine) and leaves the full suite to the PR pipeline.
   Pickup runs on every tick, so a free slot with a pickable ticket is always filled. A worker
   is active while its session is running or its PR needs a reaction (red, conflicting, a review to answer). A worker
   whose PR only waits for a review, a ready-PR slot or CI on a remote agent is parked and holds no slot.
   Open PRs come before new tickets, since PRs piling up in review hurt the repo: while any row's PR needs a
   reaction (a review thread, a red check, a conflict, a green draft not yet reviewed) or an agent is working one, Claim
   takes nothing, and a free slot goes to that reaction ([pr-lifecycle.md](reference/pr-lifecycle.md)). Workers already
   on a ticket finish it.
2. **Rerun.** A row whose Worker is still `pending <slot task>` (a claim, or a resume after a stuck worker): when that
   task's latest run is named by no row and is not the run its Notes resume from, write that run's id into it;
   otherwise run a slot task for it as step 3 does, before claiming anything new.
3. **Claim.** Take pickable tickets in rank order, one per free slot. For each, first pick a slot task whose latest run
   (`list_task_runs`) is neither `running` nor `needs_input`; with none, stop until the next tick. Then move the ticket
   to In Progress and assign it to Eduardo, set the row to `working` with Worker `pending <slot task>` and its repo
   profile in Notes, `run_scheduled_task` that task, and replace `pending <slot task>` with the session id it returns.
4. **Record.** One Log line per claim. A pickup that claims nothing, adds no row and changes no status writes no Log
   line; its gate result goes in the reply only.

When `Capacity` names a cloud environment and every slot is taken, a typed turn claims the next pickable ticket for the
cloud lane and starts its cloud worker and relay ([briefs.md](reference/briefs.md)); other turns leave the lane
waiting, since `start_session` needs a typed turn.

Done when every free slot runs a claimed ticket, or the gate stopped you, or nothing is pickable.

## Slot run

The run of `<key>-slot-<n>` is a local worker.

1. `get_session` "self". Find the STATE.md row whose Worker is your session id or `pending <your scheduledTaskId>`.
   None: reply "<KEY> <task>: no ticket assigned" and end. When its Notes hold `resume from <id>:`, you take over
   that worker's ticket: read `<Family notes>\<name>.md` first, carry on in its worktree and branch, and do what the
   Notes name.
2. Rename yourself `<SUBKEY> <purpose>` (`set_session_title` "self").
3. Work the ticket by the Local worker brief in [briefs.md](reference/briefs.md). The orchestrator alone writes
   STATE.md; you report through your notes file.

Done when the brief's `Done when` holds and your RESULT block is in `<Family notes>\<name>.md`.

## Keeper

The hourly run of `<key>-keeper` restarts the orchestration when its orchestrator's session has ended.

1. Read STATE.md. The orchestrator is **gone** when `get_session` does not find the `Orchestrator` id, or the
   `Tick cron` line's `last tick` is older than twice its interval.
2. Not gone: reply "<KEY> orchestrator alive, last tick <time>" and end.
3. Gone: **Resume** as the orchestrator and run a **Tick**. Log "keeper <your id> took over from <old id>, last tick
   <time>", and make it your reply's first line.

Done when the orchestrator is alive: the old one, or you with your tick cron.

## Tick

0. If STATE.md's `Orchestrator` names another session, you were replaced: delete your tick cron and end with one
   line. Otherwise note the `Tick cron` line's `last tick`, then set it to now.
1. For every `working`, `in-review` and `paused` row, and every `blocked` or `waiting-eduardo` row with a PR, apply
   [pr-lifecycle.md](reference/pr-lifecycle.md).
   For each `skipped` row whose ticket someone else's PR carries: when that PR merges and the ticket is assigned to
   Eduardo, move it as a merged PR moves its ticket (repos.md) and set the row to `done`; anyone else's stays theirs.
2. Read the assignee of every working and in-review row's ticket in one JQL (key in (...)). A ticket now assigned to
   another person: yield it. Stop its worker (`stop_session` when running), turn its PR's auto-merge off
   (`gh pr merge --disable-auto`) and otherwise leave the PR to the new assignee, set the row to `skipped` ("yielded
   to <name>"), archive the worker, and put it in the reply's first line.
3. For every worker whose `<name>.md` carries a RESULT block with `AT` after the `last tick` you noted in step 0: check
   its `EVIDENCE` with one call (the PR, the named test run) before you record it. `done` without a merged PR stays
   `in-review`; `blocked` becomes `blocked`, or `waiting-eduardo` when its `OPEN` says `WAIT:`; each
   other `OPEN` line becomes a new unassigned sub-task (jira-conventions.md) or a question you answer by **Without
   Eduardo**. Add one to `RESULTs since`.
4. A slot run that ended green with uncommitted work and no PR (its notes say "no commit or PR yet", or its worktree is dirty with no draft PR): rerun its slot task so it commits, pushes and opens the draft; the brief carries Eduardo's standing ask. Never commit for the worker from the orchestrator.
5. Run **Pickup**.
6. Run **Retro** when due.
7. Reply with the **status board**, every tick, changed or not: one line on what moved since the last tick, then a
   table of every non-`skipped`, non-`done` row with columns Ticket, State, Worker, PR, Waiting on, Next. State is one
   of picked/working (a worker running), CI (PR checks running or red), approval (review or approval pending), PR slot,
   blocked, waiting-eduardo, queued. Under it: slots used of `Capacity`, and the tickets that just ended. No tick asks
   anything. While a `waiting-eduardo` row exists, the first tick of each day lists each one with its age.
7. The tick cron stays at the 30-minute cadence (`*/30 * * * *`, off the :00 and :30 marks) while any row is not
   `done`, `dropped` or `skipped`: no backoff to hourly or 4-hourly, since the board is the report Eduardo reads.

Done when every active row has this tick's `Checked` time and `Head`.

## Retro

Due when `RESULTs since` reaches 30, or 6 hours passed since the last retro and at least one RESULT came in. Follow
[retro.md](reference/retro.md).

## Close

When every row is `done`, `dropped` or `skipped`: run a final retro, delete the tick cron, the slot tasks and the
keeper, archive the remaining workers and remove their short worktrees still on disk, report the cost of this
orchestration's tickets with `orchestration-telemetry` (`--all --since <Start date> --group ticket`, since slot runs are
outside the family), and leave `<KEY>` with its owner (when it is Eduardo's, move it as a merged PR moves its ticket).

## Without Eduardo

You, and every worker, decide within STATE.md's Decisions and never wait for Eduardo's answer:

- A choice a ticket leaves open, or a call that belongs to another team: the worker takes the option it recommends
  and writes the call and its alternatives into the PR description, where the review settles it. An `OPEN` question
  comes to you: answer it the same way.
- A scope change: a new unassigned sub-task from the `OPEN` line; the ticket keeps its scope.
- A ticket reassigned, or someone else's PR on it: yield (Tick, step 2).
- A PR closed unmerged: [pr-lifecycle.md](reference/pr-lifecycle.md), Closed unmerged.

Only these wait on him, each on its own `waiting-eduardo` row while every other row moves: a commit that fails to sign,
a permission prompt a resumed worker stops at again, a feature-toggle uuid (the draft PR carries the placeholder
meanwhile), and a step a Decision reserves for him. A worker reports one as `RESULT: blocked` with an `OPEN` line
`WAIT: <what>` and ends its turn, so its slot frees. A permission prompt in your own session is outside this skill:
it waits for him like any session's.
