# Dispatch

## Roles

Each role is an agent definition in `C:/Users/U005017/.claude/agents/` that carries its model, its effort and its
standing rules, so a dispatch names the role and the ticket and nothing else.

| `subagent_type` | Takes | Model, effort |
| --- | --- | --- |
| `implementer` | One change on one branch: a fix or a feature with its tests, a fix round after a review; ends at the ready PR, or at the draft while CI runs | claude-opus-5-5, high |
| `reviewer` | One review axis over one PR or diff with the `pr-review` skill; the review of a ready PR; a draft's missing review; a second opinion on one agent's result | claude-opus-5-5, high |
| `architect` | One architecture review or design decision | claude-opus-5-5, high |
| `keeper` | Branch upkeep with no design in it: merge master, cascade a stack, re-sign, a clean conflict, a one-line nit, a CI rerun | claude-opus-5-5, high |
| `clerk` | Tracking and text: Jira sync, PR bodies, a query across PRs, a script the retro asks for | claude-opus-5-5, high |
| `runner` | One named build, test filter or sweep; returns failed names and first errors | claude-opus-5-5, high |
| `prober` | A ticket whose result is a table or a report: reads, writes the report file | claude-opus-5-5, high |
| `Explore` | Locating code, answered in the reply | its own |

A design gates its code: show Eduardo the architect's consumer contract and hold the design's first `implementer` until
he answers.

Every role runs on the same model and effort, so the split is by standing rules, not cost: choose the role whose
row covers the ticket. The retro moves a kind of ticket to another row when the log shows it came back `partial` or
`redone` under this one.

A role runs on its own model and effort: leave `model` and `effort` out, and move a ticket that fits another model to
the role that has it. When the Agent tool does not know a role (a session started before the role existed), dispatch
`general-purpose` with the row's `model` and `effort`, and open the brief with
`Follow C:/Users/U005017/.claude/agents/<role>.md`. The hook holds a dispatch that does neither.

## Brief

```
Follow <the orchestration's rules file>
Ticket <id>: <the goal in one sentence>.
Where: <worktree or repo path>, <branch>, <PR>, orchestration <name>.
Read first: <paths to the spec, the issue, the commits, the earlier agent's report>.
Done when: <a criterion the agent can check>.
Ruled out: <what was tried and failed>.
```

The rules file is `C:/Users/U005017/.claude/skills/orchestrator/reference/repos.md` unless `on --rules` named
another; a brief for a repo it covers adds `Read first: repos.md, section <repo>`.

- **Pointers, not retelling.** The agent reads the files itself; a brief that retells them carries your reading of
  them. A brief past about 2,500 characters holds several tickets or a retelling.
- **A fix round points at the review's findings by id** (`Done when: B1 and N1 to N6 of <review file> are fixed or
  answered`). Restating each finding in the brief is the retelling.
- **A constraint three briefs repeat** (signing, `git -C`, how a rule file loads) goes in the orchestration's rules
  file, which every brief opens with.
- **`name` is the ticket id**, so `orch.py outcome <name> <ticket id> done` finds the agent.
- **A fresh agent per ticket.** A follow-up to a finished agent resumes its whole window; send one only to ask
  about its own report.
- **The short worktree from repos.md** (`C:/git/me-<n>`, `C:/git/om-<n>`) for a ticket that edits code and has no
  worktree yet; the brief names `<n>`. Leave `isolation` out: the app's worktree path is too long for GitVersion.
- **Workers build locally**: the full `dotnet build -m:3` once, then only their targeted tests. The PR pipeline runs
  the full suite.
- **Heavy work** (builds, tests, sweeps, installs) runs on two agents at once. Dispatch the reading and editing
  tickets beside them. Keep the agents in flight that will need a heavy slot at the slot count plus one, and queue
  the rest: an agent whose slot stays busy for 16 minutes ends `partial` with nothing run.
- **Implementers end at the ready PR**: their clean `code-review` recorded with `orch.py reviewed <name>`, the PR
  ready once CI is green, auto-merge as repos.md says. CI past their four-minute wait ends them at the draft, which step 4 of the
  card moves on. A review thread or a finding after that is a new ticket, which `wait-change` and the status command
  surface.

After the dispatch: `orch.py ticket <name> <id> dispatched`.

## What comes back

Every role ends its report with:

```
RESULT: done | partial | blocked
TICKET: <id>
EVIDENCE: <what proves it: branch and commit, tests red then green, CI run, file:line>
OPEN: <what is left, found in passing or waited on, one line each; or none>
```

A report longer than that block goes in a file: the brief names a path in the orchestration's state folder
(`<ticket>-report.md`), the agent writes it there and returns the block and the path. A report you copy into a note
yourself passes through your window twice.

The hook reads `RESULT` and `TICKET` from the report and `status` lists them as a claim. Check it, then record it
(`orch.py outcome`, `orch.py ticket`). Each `OPEN` line is a new orchestrator ticket or a question for Eduardo. An `OPEN` line that proposes a Jira issue is a
question for Eduardo unless it is a sub-task of the goal ticket: file nothing else without his approval.

Before a ticket touches a file another orchestration may edit, read `C:/Users/U005017/.claude/orchestrators/claims.md`
and add or update your row there.

## Collisions

For the repository given to `on --repo`, `status` lists the pairs of open PRs that conflict with each other, the
files two or more open PRs edit, and the learnings count. Act on each line before the next
dispatch:

- **A queued ticket on a file an open PR edits** starts from that PR's head and stacks on it
  (`Where: a new branch from <PR head>, stacked on <PR>`), up to three deep. A fix of a few lines goes onto the PR
  itself while the PR is a draft. A fourth change waits for the bottom PR to land.
- **A pair that conflicts** needs no merge yet. When both are approved and green, merge first the one that
  collides with fewer open PRs; the other resolves once, as a keeper ticket, when it next needs CI.
- **A version bump** is a keeper ticket of its own, one open at a time. A fix that needs the new version is
  dispatched as a stack on the bump PR.
- **A `PROPOSAL:` line** in an agent's report is the orchestrator's to decide: decide it, or dispatch an architect or reviewer ticket to decide it, and record the outcome. It goes to Eduardo only when he said he wants that decision.
- **Learnings** land on the PR that found them: the agent that opens it runs the capture-learnings skill first, so no ticket carries them. A `learnings pending` count is a backlog that predates that rule: one clerk ticket lands it as a docs PR.

A keeper ticket to merge master names its reason: the conflict GitHub reports, the commit the branch needs, or the
stack merge that follows. A keeper makes no merge that is clean and has none.

After a base PR squash-merges, the keeper brings the PR above it onto master with `python C:/Users/U005017/.claude/skills/orchestrator/scripts/restack.py --worktree <path> --base-head <base's final head sha> [--master origin/master] [--dry-run]`. It merges the base head, then master with a tree computed against the base head. It stops and names the files when that tree is not clean, restoring the worktree, and it never pushes: the keeper pushes.
