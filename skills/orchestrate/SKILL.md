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
[repos.md](reference/repos.md).

## Platform facts

- `start_session` works only on a turn Eduardo typed; a cron, scheduled-run or side-session-event turn gets a card.
  `run_scheduled_task` works on every turn, so each local worker is the run of a **slot task**: a scheduled task with
  no schedule, which the orchestrator runs when it claims a ticket. A task refuses a second run while one is in
  progress, hence one task per slot. Eduardo's slot count at Start is his standing ask for these runs.
- A slot run is not a linked child: it sends no turn-end note, and `rollup.py --root` does not count it. The tick reads
  its session and its notes file instead. A linked session's note quotes only its first 400 characters, so read every
  RESULT block in its notes file.
- A scheduled task runs on the model set when it was created; with none, it ran on Haiku at medium effort. The app
  takes a model only when Eduardo named it, so ask him at Start.
- The tick cron is session-only: it ends with the orchestrator's session (PC off, app restart). The **keeper** task
  takes over within about an hour.
- The app's notes folders are under `%LOCALAPPDATA%\Claude-Data\<profile>\side-session-notes\`; find it with
  `ls -d "$LOCALAPPDATA"/Claude-Data/*/side-session-notes`; a session's own folder is `<that root>\<its local_ id>\`.
  `%APPDATA%\Claude\side-session-notes\` is a stale copy the app does not read.
- After about 10 cross-session messages with no turn from Eduardo, the app holds further ones. Log the pending
  reaction and tell Eduardo; his next message releases them.
- A recurring CronCreate job expires 30 days after creation; its result gives the term. Recreate it with the same
  prompt on the first tick on or after `expires`, delete the old one, and update STATE.md.

## Start

1. Read `<KEY>` and its sub-tasks (`parent = <KEY>`).
2. Ask Eduardo in one question set, and record each answer as a Decision: how many tickets to work at once (the slot
   count), which model the scheduled tasks run on, and a standing OK to archive each worker when its row reaches
   `done`, `dropped` or `skipped`. Under that OK, archive the worker on the tick its row ends; without it, ask per
   worker at that tick.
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
to your id, write the pointer in your own notes folder, SendMessage every live linked worker and relay your id, and
create the tick cron with the prompt from **Start**, writing its id, interval and expiry into `Tick cron` and deleting
any older tick cron for `<KEY>` that `CronList` shows. `Family notes` keeps its path.

## Pickup

A ticket is **pickable** when it is To Do, unassigned or Eduardo's, its row is `queued`, and no PR in any of the
orchestration's repos has its key in the title (`gh pr list --repo <repo> --search "<SUBKEY> in:title" --state all`).
First add a `queued` row for every To Do sub-task without one, and set each `held` row whose blocker cleared to
`queued`. A held row that already has a worker: SendMessage it to carry on and set the row to `working`; the tick
watches blockers, since a worker's own watch stops once its session goes idle.

1. **Gate.** Stop when active workers reach `Capacity` or the machine is busy (repos.md, Shared machine). A worker
   is active while its session is running or its PR needs a reaction (red, conflicting, a review to answer). A worker
   whose PR only waits for a review, a ready-PR slot or CI on a remote agent is parked and holds no slot.
2. **Rerun.** A row whose Worker is still `pending <slot task>`: when that task's latest run is named by no row, write
   that run's id into it; otherwise run a slot task for it as step 3 does, before claiming anything new.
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
   None: reply "<KEY> <task>: no ticket assigned" and end.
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
1. For every `working`, `in-review` and `paused` row, apply [pr-lifecycle.md](reference/pr-lifecycle.md).
   For each `skipped` row whose ticket is someone else's PR: when that PR merges and the ticket isn't Done, ask
   Eduardo whether to move it, and on his OK set the row to `done`.
2. Read the assignee of every working and in-review row's ticket in one JQL (key in (...)). A ticket now assigned to
   someone other than Eduardo: tell its worker to hold (no push, no Jira change), set the row to `waiting-eduardo`, and
   put it in the reply's first line.
3. For every worker whose `<name>.md` carries a RESULT block with `AT` after the `last tick` you noted in step 0: check
   its `EVIDENCE` with one call (the PR, the named test run) before you record it. `done` without a merged PR stays
   `in-review`; `blocked` becomes `blocked` or `waiting-eduardo`; each `OPEN` line becomes a new unassigned sub-task
   (jira-conventions.md), a question you answer, or a question for Eduardo. Add one to `RESULTs since`.
4. Run **Pickup**.
5. Run **Retro** when due.
6. Reply with one line per row that changed, or one line in total. A tick that changed nothing ends with the recap
   only, no ask. A decision waiting on Eduardo goes in the box when it parks; on the first tick of each day while any
   wait, one reply lists every waiting decision with its age, and the box asks the oldest.
7. When every active row waits on a person or a queue (`waiting-eduardo`, a review approval, a PR slot) and two ticks in
   a row changed nothing, recreate the tick cron hourly with the same prompt and rewrite the `Tick cron` line; after six
   more quiet hourly ticks, recreate it every 4 hours (`<m> */4 * * *`); go back to every 15 minutes when a row moves or
   Eduardo types.

Done when every active row has this tick's `Checked` time and `Head`.

## Retro

Due when `RESULTs since` reaches 30, or 6 hours passed since the last retro and at least one RESULT came in. Follow
[retro.md](reference/retro.md).

## Close

When every row is `done`, `dropped` or `skipped`: run a final retro, delete the tick cron, the slot tasks and the
keeper, archive the remaining workers and remove their short worktrees still on disk, report the cost of this
orchestration's tickets with `orchestration-telemetry` (`--all --since <Start date> --group ticket`, since slot runs are
outside the family), and ask Eduardo whether to move `<KEY>` itself.

## Escalate to Eduardo

A scope change, another team's decision, a PR by someone else on a ticket, a signing failure, a PR closed unmerged.
Everything else you decide, within STATE.md's Decisions.
