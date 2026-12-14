---
name: orchestrate
description: >-
  Orchestrate a Jira parent's sub-tasks as worker sessions, each ending in a merged PR. Use when asked to orchestrate or
  work through a ticket's sub-tasks, to resume or close an orchestration, when a cron or scheduled task says to run an
  orchestration's tick, pickup or retro, or when writing a worker, cloud worker or relay brief.
argument-hint: "[start|resume|tick|pickup|retro|close] <KEY>"
---

# Orchestrate

An **orchestration** works one Jira parent `<KEY>`: one **worker** session per sub-task, each ending in a merged PR.
You, the **orchestrator**, decide, track and react; workers write the code. Its single state file is
`~/.claude/orchestrations/<KEY>/STATE.md` ([layout and statuses](reference/state.md)). Eduardo's dated decisions in it
override the defaults here. Repo specifics (paths, CI, merge policy, Jira transitions) are in
[repos.md](reference/repos.md).

## Platform facts

- `start_session` works only on a turn Eduardo typed. Cron, scheduled-task and side-session-event turns propose
  `own_initiative` cards instead.
- After about 10 cross-session messages with no turn from Eduardo, the app holds further ones. Log the pending
  reaction and tell Eduardo; his next message releases them.
- A recurring CronCreate job expires 30 days after creation; its result gives the term. Recreate it with the same prompt on the first tick on or after
  `expires`, delete the old one, and update STATE.md.
- A worker's turn-end note quotes only its first 400 characters. Its RESULT block is in its `<name>.md` in your family
  folder.

## Start

1. Read `<KEY>` and its sub-tasks (`parent = <KEY>`).
2. Write STATE.md from [state.md](reference/state.md), with a row per sub-task. Write
   `side-session-notes/<own local_ id>/STATE.md` as one line pointing to it.
3. CronCreate every 15 minutes with the prompt `Run the orchestrate skill's tick for <KEY>.`; record its id and expiry.
4. Ask Eduardo once for a standing OK to archive each worker when its row reaches `done`, `dropped` or `skipped`, and
   record his answer as a Decision. Under it, archive the worker on the tick its row ends; without it, ask per worker
   at that tick.
5. When Eduardo wants continuous pickup, create an hourly scheduled task with the prompt
   `Run the orchestrate skill's pickup for <KEY>.`; record its name.
6. Run **Pickup**.

Done when every sub-task has a row, the cron is recorded, and every pickable ticket has a worker, a card, or a capacity
line in the Log.

## Resume

A new session taking over `<KEY>`: read STATE.md, set the `Orchestrator` line to your id, write the pointer in your own
family folder, SendMessage every live worker your id, and create the tick cron with the prompt from **Start**, deleting
any older tick cron for `<KEY>` that `CronList` shows.

## Pickup

A ticket is **pickable** when it is To Do, unassigned or Eduardo's, its row is `queued`, and no PR in any of the
orchestration's repos has its key in the title (`gh pr list --repo <repo> --search "<SUBKEY> in:title" --state all`).
First add a `queued` row for every To Do sub-task without one, and set each `held` row whose blocker cleared to
`queued`. A held row that already has a worker: SendMessage it to carry on and set the row to `working`; the tick
watches blockers, since a worker's own watch stops once its session goes idle.

0. **Orchestrator alive.** When you are the scheduled task, `get_session` the `Orchestrator` id. If it is not found,
   or the Log's newest `tick` line is over an hour old, say so as the first line of your reply ("<KEY> has no
   orchestrator since <time>: resume it from a typed turn") and log it once. Don't repeat that line until a tick runs
   again.
1. **Gate.** Stop when active workers reach `Capacity` or the machine is busy (repos.md, Shared machine). A worker
   is active while its session is running or its PR needs a reaction (red, conflicting, a review to answer). A worker
   whose PR only waits for a review, a ready-PR slot or CI on a remote agent is parked and holds no slot.
2. **Claim.** Take pickable tickets in rank order. On a turn that can start sessions, transition the ticket to In
   Progress first, so a concurrent pickup skips it, then start its worker with the brief in
   [briefs.md](reference/briefs.md). On any other turn, propose the same brief as a card and leave Jira as it is.
   A card that stays unstarted while a slot is free for 2 hours is Eduardo's call: set the row to `waiting-eduardo`
   with "card <task_id> unstarted since <time>", and put it in the next reply's first line. Propose no new card for
   that ticket until he answers.
3. **Record.** Row → `working` with the worker's `local_` id; one Log line; when you are the scheduled task, SendMessage
   the orchestrator one line. A pickup that claims nothing, adds no row and changes no status writes no Log line. Its
   gate result goes in the reply only.

Done when every pickable ticket has a worker or a card, or the gate stopped you.

## Tick

1. For every `working`, `in-review` and `paused` row, apply [pr-lifecycle.md](reference/pr-lifecycle.md).
   For each `skipped` row whose ticket is someone else's PR: when that PR merges and the ticket isn't Done, ask
   Eduardo whether to move it, and on his OK set the row to `done`.
2. Read the assignee of every working and in-review row's ticket in one JQL (key in (...)). A ticket now assigned to
   someone other than Eduardo: tell its worker to hold (no push, no Jira change), set the row to `waiting-eduardo`, and
   put it in the reply's first line.
3. For every worker whose `<name>.md` carries a RESULT block newer than its row's `Checked`: check its `EVIDENCE` with
   one call (the PR, the named test run) before you record it. `done` without a merged PR stays `in-review`; `blocked`
   becomes `blocked` or `waiting-eduardo`; each `OPEN` line becomes a new unassigned sub-task (jira-conventions.md), a
   question you answer, or a question for Eduardo. Add one to `RESULTs since`.
4. Run **Pickup** (cards only, on a cron turn).
5. Run **Retro** when due.
6. Reply with one line per row that changed, or one line in total. A tick that changed nothing ends with the recap
   only, no ask. A decision waiting on Eduardo goes in the box when it parks; on the first tick of each day while any
   wait, one reply lists every waiting decision with its age, and the box asks the oldest.
7. When every active row waits on a person or a queue (`waiting-eduardo`, a review approval, a PR slot) and two ticks
   in a row changed nothing, recreate the tick cron hourly with the same prompt and note it in STATE.md; after six
   more quiet hourly ticks, recreate it every 4 hours (`<m> */4 * * *`); go back to every 15 minutes when a row moves
   or Eduardo types.

Done when every active row has this tick's `Checked` time and `Head`.

## Retro

Due when `RESULTs since` reaches 30, or 6 hours passed since the last retro and at least one RESULT came in. Follow
[retro.md](reference/retro.md).

## Close

When every row is `done`, `dropped` or `skipped`: run a final retro, delete the cron and the scheduled task, archive the
remaining workers and remove their short worktrees still on disk, report the family's cost with `orchestration-telemetry`
(`--root self`), and ask Eduardo whether to move `<KEY>` itself.

## Escalate to Eduardo

A scope change, another team's decision, a PR by someone else on a ticket, a signing failure, a PR closed unmerged.
Everything else you decide, within STATE.md's Decisions.
