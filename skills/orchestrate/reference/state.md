# STATE.md

`~/.claude/orchestrations/<KEY>/STATE.md` is the orchestration's single source of truth. Only the orchestrator writes
it; workers report through their notes files. It holds the **current picture**: a cell says where a row stands now,
never its history.

```markdown
# <KEY> orchestration
Updated: <ISO time>
Goal: <the parent ticket's URL and what done means, one paragraph>
Orchestrator: <local_ id> since <date>. Family notes: <absolute path of the orchestrator's notes folder>
Repos: <profile names from repos.md>; workers start in <the first repo's clone>
Capacity: <n> slots, pool <m> on claude-opus-5-5 high
Tick cron: <id> every 30 min (<cron>), durable, expires <date>, last tick <ISO time>. Keeper: <key>-keeper (<cron>)
Retro: last <ISO time>; RESULTs since: <n>; due <last + 6 h> once RESULTs since ≥ 1, or at 30

## Decisions
- <YYYY-MM-DD>: "<Eduardo's words>" → <what it changes>

## Rules
- <rules every brief of this orchestration carries: files never to commit, build throttles>

## Pool
| Worker | Session | Ticket | State | Since | Notes |
|---|---|---|---|---|---|

## Tickets
| Ticket | Status | Worker | PR | Head | Checked | Notes |
|---|---|---|---|---|---|---|

## Log
- <ISO time> <one line>
```

Take every time you write from `date -u` run in the same command that writes it, and find a row by its ticket key or
worker name, never by line number.

## Decisions

Quote Eduardo's words and date them. A later decision that reverses one marks the old line `SUPERSEDED <date>`. The
retro removes superseded lines whose replacement has held for a week.

## Pool

One row per worker the orchestrator started. `Worker` is its name (`<key>-w<n>`), `Session` its full `local_` id.

| State | Meaning | Leaves when |
|---|---|---|
| `free` | cleared, no ticket | Assign claims a ticket for it → `assigned` |
| `assigned` | holds the ticket in `Ticket` | the ticket's row ends → `releasing` (Recycle) |
| `releasing` | asked to stop its background work; Notes holds a refused clear | cleared → `free` |
| `rebriefed <n>` | cleared and re-briefed after getting stuck (pr-lifecycle.md) | it acts → `assigned`; after `rebriefed 2` the row → `blocked` |

## Ticket statuses

| Status | Meaning | Leaves when |
|---|---|---|
| `queued` | pickable once a slot and a free worker exist | Assign claims it → `working` |
| `held` | waits on a named blocker (a PR, a release, master) | the blocker clears → `queued`, or back to its status when it has a worker |
| `skipped` | someone else's, or out of scope; Notes says why | Eduardo reverses it, or the PR that took it merges while the ticket is his → `done` |
| `working` | worker assigned, no PR yet | its PR appears → `in-review` |
| `in-review` | PR open | merged → `done`; closed by someone other than the worker or Eduardo → `dropped` (pr-lifecycle.md) |
| `paused` | worker stopped by a decision | the decision lifts → back to its previous status |
| `waiting-eduardo` | a wait SKILL.md's **Without Eduardo** lists; every other row keeps moving | he acts |
| `blocked` | worker reported `blocked` on a named cause, or stuck after two re-briefs | the cause is fixed |
| `done` | PR merged, ticket Done | — |
| `dropped` | discarded, with its reason | — |

`Worker` is the pool worker's name. `PR` is `<repo>#<n>` for any repo other than the first in `Repos`; a ticket with
several PRs lists each. `Head` is the last-handled head sha, or `—` to force the next tick to look.

## Log

One line per event, newest last: claims, recycles, nudges, stuck workers, decisions applied, retros. The retro prunes
it.
