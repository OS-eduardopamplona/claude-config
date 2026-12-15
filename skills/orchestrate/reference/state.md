# STATE.md

`~/.claude/orchestrations/<KEY>/STATE.md` is the orchestration's single source of truth. Only the orchestrator writes
it; slot runs report through their notes files. It holds the **current picture**: a cell says where a row stands now,
never its history.

```markdown
# <KEY> orchestration
Updated: <ISO time>
Goal: <the parent ticket's URL and what done means, one paragraph>
Orchestrator: <local_ id> since <date>. Family notes: <absolute path of the Start orchestrator's notes folder>
Repos: <profile names from repos.md>
Capacity: <n> slots, tasks <key>-slot-1…<n> on <model>; cloud <environment | no>
Tick cron: <id> every <interval>, expires <date>, last tick <ISO time>. Keeper: <key>-keeper
Retro: last <ISO time>; RESULTs since: <n>; due <last + 6 h> once RESULTs since ≥ 1, or at 30

## Decisions
- <YYYY-MM-DD>: "<Eduardo's words>" → <what it changes>

## Rules
- <rules every brief of this orchestration carries: files never to commit, build throttles>

## Tickets
| Ticket | Status | Worker | PR | Head | Checked | Notes |
|---|---|---|---|---|---|---|

## Log
- <ISO time> <one line>
```

Take every time you write from `date -u` run in the same command that writes it, and find a row by its ticket key,
never by line number.

## Decisions

Quote Eduardo's words and date them. A later decision that reverses one marks the old line `SUPERSEDED <date>`. The
retro removes superseded lines whose replacement has held for a week.

## Statuses

| Status | Meaning | Leaves when |
|---|---|---|
| `queued` | pickable once a slot is free | Pickup runs a slot task → `working` |
| `held` | waits on a named blocker (a PR, a release) | the blocker clears → `queued`, or `working` when it already has a worker |
| `skipped` | someone else's, or out of scope; Notes says why | Eduardo reverses it, or the PR that took it merges while the ticket is his → `done` |
| `working` | worker started, no PR yet | its PR appears → `in-review` |
| `in-review` | PR open | merged → `done`; closed by someone other than the worker or Eduardo → `dropped` (pr-lifecycle.md) |
| `paused` | worker stopped by a decision | the decision lifts → back to its previous status |
| `waiting-eduardo` | a wait SKILL.md's **Without Eduardo** lists; every other row keeps moving | he acts |
| `blocked` | worker reported `blocked` on a named cause | the cause is fixed |
| `done` | PR merged, ticket Done | — |
| `dropped` | discarded, with its reason | — |

`Worker` is the worker's `local_` id, or `pending <slot task>` from the claim until the run's id comes back. `PR` is
`<repo>#<n>` for any repo other than the first in `Repos`. `Head` is the last-handled head sha, or `—` to force
the next tick to look. A cloud row's `Worker` is `<cloud session id> via <relay local_ id>`.

## Log

One line per event, newest last: workers started, archived, stuck; decisions applied; retros. The retro prunes it.
