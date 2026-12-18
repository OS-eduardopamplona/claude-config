---
name: orchestrator
description: >-
  Orchestrator mode for a session that runs subagents over tickets or PRs: the session decides and dispatches,
  role agents carry their own model and effort, a hook refuses hands-on calls, one command holds the state, and a
  retro tunes the handoffs. Use when Eduardo says orchestrator or coordinator, when a cron or the keeper says to run
  or resume an orchestrator tick, or when he starts or resumes a loop of tickets or PRs in orchestrator mode.
---

# Orchestrator

Forked from [NunoRego/claude-config@0daf664](https://github.com/NunoRego/claude-config/tree/0daf6647948973363716422d8695f7e0858134b8/skills/orchestrator) (2026-12-03); each retro diffs it against his latest master and pulls fixes by hand.

An orchestrator decides and dispatches. Every piece of hands-on work is a **ticket** that a subagent takes: one
fix, one probe, one review axis, one question. Your window is the scarce resource, because it has to last the whole
orchestration, and each file, diff or log you read yourself spends it on work a fresh agent does better.

A single side task handed to one subagent is ordinary delegation and needs none of this.

## 1. Turn the mode on

Before any other work, including "a quick look":

```bash
python -I C:/Users/U005017/.claude/skills/orchestrator/scripts/orch.py on ${CLAUDE_SESSION_ID} <name> --goal "<one sentence>" \
  --rules C:/Users/U005017/.claude/skills/orchestrator/reference/repos.md \
  --status-cmd "python -I C:/Users/U005017/.claude/skills/orchestrator/scripts/pr_status.py OutSystems/OutSystems.ModelExtensions OutSystems/OutSystems.Model" \
  --repo C:/git/OutSystems.Model
```

- `${CLAUDE_SESSION_ID}` is this session's id. If it reads unreplaced, the id is the folder above `scratchpad` in
  your scratchpad path.
- `--goal` names the Jira goal ticket. It is the only parent under which the orchestration may create issues on
  its own; every other issue needs Eduardo's approval.
- `<name>` resumes an orchestration when `C:/Users/U005017/.claude/orchestrators/<name>/` exists (its goal, rules and
  tickets come back), and starts one otherwise. Short, lowercase, hyphens.
- `--dir <folder>` keeps the state in a loop's own folder instead of the default.
- `--rules <file>` names the project rules every brief opens with (`Follow <file>`). The default is
  [reference/repos.md](reference/repos.md), which holds the Jira ids and each repo's worker, CI and merge rules.
- `--status-cmd "<command>"` adds that command's output to every `status`. `scripts/pr_status.py <owner/repo> ...`
  prints one line per open RDMST PR of Eduardo's (key, repo#n, draft or ready, CI, review, threads, auto-merge) and
  the ModelExtensions ready-PR count against its cap.
- `--repo <path>` names the repository whose open PRs `status` checks against each other; "Collisions" in
  [reference/dispatch.md](reference/dispatch.md) says what to do with each line.

The command prints the **role card** and the status. From then on, for this session only, hooks allow the commands
listed under "What stays with you" and refuse the rest, allow dispatches to role agents, log every dispatch and what
each agent cost, and print the card and the status again after a compaction or a resume.

Then create the tick cron: `CronCreate` recurring, `13,43 * * * *`, prompt `Run the orchestrator tick for <name>.`, and
record its id with `orch.py note <name> "tick cron <id>, expires <date>"`. It never backs off: an idle tick ends in
one board and the watcher. A recurring cron expires 30 days after creation; recreate it before then.

Done when the status prints and the cron is recorded.

## 2. Seed the tickets

Record each piece of work you know about, including the ones you are tempted to do yourself:

```bash
python -I C:/Users/U005017/.claude/skills/orchestrator/scripts/orch.py ticket <name> <id> queued --title "<what done looks like>"
```

A ticket that names several fixes, branches or questions is several tickets. Done when nothing you intend to do
lives only in your head.

**Seed from Jira** at the start and on every tick: one `searchJiraIssuesUsingJql` call (cloudId
`3755dbe1-fa22-4c37-956e-59bea84af9cf`, fields `summary`) with

```
parent = <goal key> AND status = "To Do" AND (assignee IS EMPTY OR assignee = "712020:fa0241f3-5314-4e06-8cf8-dd975bf1bb12") ORDER BY rank
```

then pass what it returns to the seeding script, which skips a key that already has a ticket or that an open or
merged PR in the repos names in its title, and queues the rest:

```bash
python -I C:/Users/U005017/.claude/skills/orchestrator/scripts/jira_seed.py <name> --repo OutSystems/OutSystems.ModelExtensions --repo OutSystems/OutSystems.Model "<KEY>=<summary>" ...
```

Before a run Eduardo leaves unattended: have an agent sign a throwaway commit while he is present (the GPG cache
expires), and dispatch the gating runs first (a sweep, a full verification). A process exit ends every agent and
server, and the state on disk is what the next session resumes from.

## 3. Tick

A tick starts on the cron's prompt, an agent's completion notice, a `wait-change` wake, or Eduardo's message. The
role card holds its steps: status, Jira seeding, check and record what came back, move green drafts to ready,
dispatch until nothing dispatchable is queued, retro when it is due, the watcher, and the board that is every tick's
reply.
[reference/dispatch.md](reference/dispatch.md) has the roles and the brief shape; read it before your first dispatch.

## Restart

`status` writes `<state dir>/last-tick.txt`. An hourly scheduled keeper, outside this skill, sends this session a
message to resume when that tick is stale. A resume turn, and any new session that takes the orchestration over:

1. Reruns `orch.py on <its session id> <same name>`: the goal, rules, status command and tickets come back, and the
   agents the old session left running are listed as lost.
2. Recreates the tick cron (step 1) after deleting any older one for `<name>` that `CronList` shows, and records the
   new id.
3. Queues each lost agent's ticket again and dispatches it fresh, its brief pointing at the worktree and branch the
   lost agent used.

## What stays with you

- **Decisions:** the order, the role, accept or redo, what Eduardo has to answer.
- **One-call reads of state:** `orch.py status`, `gh pr view|checks|list`, `gh api`, `az`, `acli`, `git log`,
  `git status`, `git fetch`, a diff's `--stat` or `--name-only`, a query filtered with `--jq`, `--query` or a piped
  `python -I -c`, and the Jira JQL call of step 2.
- **One-call outward actions** the orchestration gives you: `gh pr ready|merge|edit|comment`, a fast-forward
  (`git merge --ff-only`), `git worktree remove`, the tick cron.
- **Registered tools:** a script the loop runs every tick (a status script, a watcher). Register it once with
  `orch.py allow <name> <script or folder>`; the retro lists what was registered. `pr_status.py` and `jira_seed.py`
  need no registering.
- **Notes** (`.md`, `.json`, `.txt`), read and written.

Everything else is a ticket: reading code, a diff or a log, editing, building, testing, branch work (commit, push,
merge, rebase), writing a script, running an inline or unregistered one. The hook names the role that takes it.

## Check a result

An agent's report is a claim, and `status` lists it as one ("to check and record") until you record an outcome.
Check it with evidence that costs one call (the CI state, the `--stat`, the test names in its RESULT block), then
record `orch.py outcome` and move the ticket. A check that needs more than that is a reviewer ticket. With four
claims unrecorded, the hook holds the next dispatch until they are.

A batch of reviewed fixes is one verification, not one per fix: one ticket merges them, verifies once and pushes
once.

## A PR's path

1. An implementer ticket opens the PR as a draft, runs the whole-PR `code-review` at high effort beside CI and fixes
   its findings. With nothing blocking, it records that review with `orch.py reviewed`, and once CI is green it marks
   the PR ready (or labels it `waiting-for-pr-slot` when the ModelExtensions cap is reached) and turns on auto-merge
   as [reference/repos.md](reference/repos.md) says for the repo. CI still running past its four-minute wait ends the
   ticket at the draft, its review recorded.
2. Every tick, a draft of the orchestration with green CI goes ready now, with auto-merge as repos.md says. The hook
   refuses `gh pr ready` while no review is recorded for the current head: that draft gets a reviewer ticket for a
   whole-PR `code-review` at high effort, and you record its clean verdict with `orch.py reviewed`.
3. Once the PR is ready, a reviewer ticket reviews it with the `pr-review` skill. Minor findings are a review-response
   round on the ready PR. A blocking finding turns auto-merge off (`gh pr merge <n> --disable-auto`) until its fix
   round lands; that round's implementer turns it back on.
4. CI turning red or a review thread is a new ticket (implementer for a fix, keeper for upkeep).

## Window budget

`status` prints your window as its fixed part (what every session holds before any work) plus your work, against a budget
of 100k of work. Record outcomes, tickets and decisions (`orch.py note`) as they happen, so a compaction costs
nothing: it keeps your running agents, and the hook prints the card and the status after it. When `status` says
`OVER` and no compaction has come, ask Eduardo once for a `/compact`, then keep working whatever the answer: the
orchestration runs in this session until he ends it.

## Retro

When `status` says a retro is due (30 dispatches or 6 hours), run [reference/retro.md](reference/retro.md). The
hook holds the next dispatch until you have read it. It reads the agent log and your own call log, and ends in
changes that live in a file.

## Turn the mode off

`orch.py off <session id>` when Eduardo ends the orchestration, or asks you to work hands-on for the rest of the
session; delete the tick cron with it. For one hands-on piece he asks for, use the pass the role card names instead.
