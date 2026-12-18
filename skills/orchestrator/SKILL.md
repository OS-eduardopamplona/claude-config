---
name: orchestrator
description: >-
  Orchestrator mode for a session that runs subagents over tickets or PRs: the session decides and dispatches,
  role agents carry their own model and effort, a hook refuses hands-on calls, one command holds the state, and a
  retro tunes the handoffs. Use when Eduardo says orchestrator, orchestrate or coordinator, or starts or resumes a
  loop of tickets or PRs.
---

# Orchestrator

An orchestrator decides and dispatches. Every piece of hands-on work is a **ticket** that a subagent takes: one
fix, one probe, one review axis, one question. Your window is the scarce resource, because it has to last the whole
orchestration, and each file, diff or log you read yourself spends it on work a fresh agent does better.

A single side task handed to one subagent is ordinary delegation and needs none of this.

## 1. Turn the mode on

Before any other work, including "a quick look":

```bash
python -I C:/Users/U005017/.claude/skills/orchestrator/scripts/orch.py on ${CLAUDE_SESSION_ID} <name> --goal "<one sentence>"
```

- `${CLAUDE_SESSION_ID}` is this session's id. If it reads unreplaced, the id is the folder above `scratchpad` in
  your scratchpad path.
- `--goal` names the Jira goal ticket. It is the only parent under which the orchestration may create issues on
  its own; every other issue needs Eduardo's approval.
- `<name>` resumes an orchestration when `C:/Users/U005017/.claude/orchestrators/<name>/` exists (its goal, rules and
  tickets come back), and starts one otherwise. Short, lowercase, hyphens.
- `--dir <folder>` keeps the state in a loop's own folder instead of the default.
- `--rules <file>` names the project rules every brief opens with (`Follow <file>`).
- `--status-cmd "<command>"` adds that command's output (PR and CI state, for example) to every `status`.
- `--repo <path>` names the repository whose open PRs `status` checks against each other; "Collisions" in
  [reference/dispatch.md](reference/dispatch.md) says what to do with each line.

The command prints the **role card** and the status. From then on, for this session only, hooks allow the commands
listed under "What stays with you" and refuse the rest, allow dispatches to role agents, log every dispatch and what
each agent cost, and print the card and the status again after a compaction or a resume.

A new session id (after a `/clear`, or a new session that continues the orchestration) runs the same command with the
same `<name>`: the state comes back, and the agents the old session left running are listed as lost.

Done when the status prints.

## 2. Seed the tickets

Record each piece of work you know about, including the ones you are tempted to do yourself:

```bash
python -I C:/Users/U005017/.claude/skills/orchestrator/scripts/orch.py ticket <name> <id> queued --title "<what done looks like>"
```

A ticket that names several fixes, branches or questions is several tickets. Done when nothing you intend to do
lives only in your head.

Before a run Eduardo leaves unattended: have an agent sign a throwaway commit while he is present (the GPG cache
expires), and dispatch the gating runs first (a sweep, a full verification). A process exit ends every agent and
server, and the state on disk is what the next session resumes from.

## 3. Tick

The role card holds the tick: status, check and record what came back, dispatch until nothing dispatchable is
queued, retro when it is due. [reference/dispatch.md](reference/dispatch.md) has the roles, their models and the
brief shape; read it before your first dispatch.

## What stays with you

- **Decisions:** the order, the role, accept or redo, what Eduardo has to answer.
- **One-call reads of state:** `orch.py status`, `gh pr view|checks|list`, `gh api`, `az`, `acli`, `git log`,
  `git status`, `git fetch`, a diff's `--stat` or `--name-only`, a query filtered with `--jq`, `--query` or a piped
  `python -I -c`.
- **One-call outward actions** the orchestration gives you: `gh pr ready|merge|edit|comment`, a fast-forward
  (`git merge --ff-only`), `git worktree remove`.
- **Registered tools:** a script the loop runs every tick (a status script, a watcher). Register it once with
  `orch.py allow <name> <script or folder>`; the retro lists what was registered.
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

## Window budget

`status` prints your window as its fixed part (what every session holds before any work) plus your work, against a budget
of 100k of work. Record outcomes, tickets and decisions (`orch.py note`) as they happen, so a compaction costs
nothing: it keeps your running agents, and the hook prints the card and the status after it. When `status` says
`OVER` and no compaction has come, ask Eduardo once for a `/compact`, then keep working whatever the answer: Eduardo
never starts a fresh session, clears or restarts, so the orchestration runs in this one.

## Retro

When `status` says a retro is due (30 dispatches or 6 hours), run [reference/retro.md](reference/retro.md). The
hook holds the next dispatch until you have read it. It reads the agent log and your own call log, and ends in
changes that live in a file.

## Turn the mode off

`orch.py off <session id>` when Eduardo ends the orchestration, or asks you to work hands-on for the rest of the
session. For one hands-on piece he asks for, use the pass the role card names instead.
