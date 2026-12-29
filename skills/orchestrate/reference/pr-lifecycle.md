# PR lifecycle

What the tick does for each open row. Workers own their PRs: Auto-fix wakes them on red CI, conflicts and every
comment from someone other than the author. The tick covers only what Auto-fix can't report, and the items a worker
left unanswered.

## Read

One pass per tick:

- `python -I ~/.claude/skills/orchestrate/scripts/pr_status.py <owner/repo> ...` for the orchestration's repos: one
  line per open RDMST PR of Eduardo's (key, draft or ready, CI, review decision, unresolved threads, `new=` and
  `attn=` review activity from others, `own=` Eduardo's own comments and review bodies since the head, auto-merge)
  and the ModelExtensions ready-PR count against its cap.
- `python -I ~/.claude/skills/orchestrate/scripts/collisions.py <clone> <state dir>` for each repo with two or more
  open PRs (Collisions below).
- The default branch's latest build in each repo.
- `get_session` for every worker whose Pool row is not `free`: running or idle, and its `lastActivityAt`.
- `python -I ~/.claude/telemetry-tools/build_gate.py status`: a worker whose session holds or waits for a build token
  is **building**. It gets no nudge and no stuck check until its command ends, which wakes it.
- **No PR yet:** `gh pr list --repo <repo> --search "<SUBKEY> in:title" --state all` in each repo. A PR by
  OS-eduardopamplona is the worker's: fill `PR`, row → `in-review`, ticket → In Code Review. A PR by anyone else means
  the ticket is theirs: yield (SKILL.md, Tick step 3).
- **Merged or closed** PRs: `gh pr view <n> --repo <repo> --json state,mergedAt,closedBy` for the rows whose PR left
  the open list.

Skip a row when its head equals `Head`, nothing in its line changed since `Checked`, and its worker is idle.

## React

Take the first row of the table that matches.

| PR state | Reaction |
|---|---|
| Merged | remove the PR's short worktree when still on disk (`git -C <clone> worktree remove --force <path>`). Once every PR of the ticket merged: Recycle, which moves the ticket to Done when the worker releases it |
| Closed unmerged | by the worker or Eduardo: the row follows the worker's RESULT, or a newer PR for the ticket. By anyone else: row → `dropped` with who closed it and why; the ticket back to To Do, unassigned, with a comment linking the PR and the reason; Recycle |
| Red on the same tests as the default branch's red build | Master first, below |
| Unresolved thread, red check, conflict, `attn>0`, or `own>0` newer than the worker's `lastActivityAt`, with no new head or reply for 30 minutes and the worker idle | nudge ([briefs.md](briefs.md)), with the item verbatim. This is how Eduardo's own comments reach the worker: Auto-fix never reports them |
| Draft, CI green, worker idle for a tick | nudge: go ready (worker.md, CI green) |
| Ready, approved, CI green, auto-merge off | turn auto-merge on yourself when repos.md's Ready and auto-merge allows it for this PR |
| Ready, green, waiting only on a person's review | parked: one PR-link comment on the ticket, then nothing |

Write each nudge in the Pool row's Notes with the head it answers (`nudged <sha> <time>: <what>`), so the same nudge
is never sent twice for one head.

## Master first

When a repo's default branch is red and PRs fail on the same tests:

1. Find the fix: an open PR that names the failure, or the commit that broke it. Someone else's PR that fixes it:
   hold and wait for it.
2. None: create an unassigned RDMST sub-task of `<KEY>` for the fix (jira-conventions.md) and its `queued` row;
   Assign gives it the next free worker ahead of every other ticket.
3. Rows whose workers wrote `held: master` → `held` ("master red, <fix PR>"). Once the default branch is green,
   Assign's held step messages each of them to merge it and carry on.

## Stuck worker

A worker is **stuck** when its session is running with no activity for 45 minutes, when it is idle one tick after a
nudge (its Pool Notes name one) with no new head or reply, or when its row is `working` with no PR, its session idle,
no RESULT since the claim and no `held:` line in its notes file, one tick on.

1. Read its transcript's tail (`list_events`). A question it waits on you answer by SKILL.md's **Without Eduardo**,
   in the message of step 2.
2. Message it to resume, quoting what it waits on, and write `nudged <time>: stuck` in its Pool Notes.
3. Stuck again on the next tick: `stop_session` when it is running, `clear_session` it, and send the Re-brief
   ([briefs.md](briefs.md)). Pool row → `rebriefed <n>`.
4. Stuck after `rebriefed 2`: row → `blocked` ("stuck after 2 re-briefs"), and Recycle the worker.

## Collisions

`collisions.py` prints the pairs of open PRs whose heads conflict and the files two or more open PRs edit:

- A queued ticket on a file an open PR edits starts from that PR's head, stacked on it, up to three deep; say so in
  its Ticket brief's `Where`.
- A pair that conflicts needs no merge yet. When both are approved and green, the one that collides with fewer open
  PRs merges first; the other's worker resolves once, when it next needs CI.

## Record

Set `Head` and `Checked` on every row you read, and keep `Notes` to the current picture.
