# Worker briefs

Every brief stays under 2,500 characters and carries **pointers, not retelling**: a local session loads Eduardo's
global rules (signing, TDD, comments, customer data, PR conventions) and can read `~/.claude`, so a brief names files
instead of restating them.

## Local worker

A slot run (SKILL.md, Slot run) works its ticket by this brief, filling each `<slot>` from its STATE.md row (Notes
names the repo profile), the ticket, STATE.md and [repos.md](repos.md). `<name>` is `<project>-<n>` (e.g. `rdmst-5761`).

```text
Orchestration: <KEY> (<URL>). Read the Rules and Decisions of ~/.claude/orchestrations/<KEY>/STATE.md.
Ticket: <SUBKEY> (<URL>): <the gap, one sentence>. First check it still reproduces on <default branch>; if not, report done with the evidence.
Where: <repo>. Follow the "<profile>" worker rules in ~/.claude/skills/orchestrate/reference/repos.md.
Read first: <the ticket; files, PRs, or a sibling's findings in <Family notes>, as pointers>.
Ruled out: <what was tried or is out of scope | nothing>.
Done when: a draft PR per the repo's template, branch and title prefixed <SUBKEY>, assigned OS-eduardopamplona.
As soon as the draft PR opens: bind it (ccd_pr bind_pr) and turn on Auto-fix (set_monitor). If the app refuses either on this run, say so in your notes file and carry on: the orchestrator then relays CI failures and reviews to you by message. Handle CI, conflicts and reviews yourself; merge as the profile says.
Report: when the PR opens, when blocked, and when done, put a RESULT block at the top of <Family notes>\<name>.md and end your message with it:
  RESULT: done|partial|blocked
  AT: <ISO time, from date -u>
  TICKET: <SUBKEY>
  EVIDENCE: <PR URL; tests red→green by name>
  OPEN: <one line per gap or question for the orchestrator | none>
A gap outside this ticket is an OPEN line, not a fix.
Never ask Eduardo or wait for an answer: where the ticket leaves a choice, take the option you recommend and write the call and its alternatives into the PR description for the review to settle. A commit that fails to sign, or a feature toggle that needs its uuid (open the draft with the placeholder): RESULT blocked with OPEN "WAIT: signing" or "WAIT: uuid <toggle name>", then end your turn.
Eduardo's ask to run this orchestration (restated 2026-12-18) is his request to stage, sign-commit, push and open the draft PR: the global "leave changes local unless Eduardo asks" rule is met, so never stop at green uncommitted work. When your branch is behind master, `git merge origin/master` before the PR only if GitHub reports a conflict.
Before a done RESULT, stop your background shells and monitors, so the orchestrator can archive you.
Leave your short worktree and branch for the orchestrator, which removes them at merge or Close. Never discard as cleanup (git checkout --, rm, git worktree remove --force, git branch -D, git reset --hard): those stop at a prompt only Eduardo can answer, and your PR goes unanswered meanwhile. Write your RESULT block before any step that may prompt.
```

## Cloud worker and relay

Both start with `start_session`, so only on a turn Eduardo typed. Use the briefs in the `cloud-relay` skill, with these
slots filled:

- **Both:** the `Orchestration:` and `Ticket:` lines above, plus `orchestrator <local_ id>`.
- **Cloud worker:** the ticket's problem and acceptance criteria in full (it can't read Jira), and the profile's worker
  rules and STATE.md's Rules inlined (it can't read `~/.claude`). `target` "cloud", the profile's environment, `name`
  `<project>-<n>-cloud`.
- **Relay:** `model` sonnet, `name` and `branch_name` `<project>-<n>-relay`, the profile's worker rules by pointer, and
  "Start by running `/sync`." The relay reports to the orchestrator as a RESULT block in `<Family notes>\<name>.md`:
  `READY` with the PR opened → none yet (row `in-review`), `NO-CHANGE` → `done` with its evidence, `GAP` → an `OPEN`
  line, `BLOCKED` → `blocked`.
