# Briefs

Every brief carries **pointers, not retelling**, and stays under 2,500 characters: a worker loads Eduardo's global
rules (signing, TDD, comments, customer data, PR conventions) and reads `~/.claude` itself. Fill each `<slot>` from
STATE.md, the ticket and [repos.md](repos.md).

## Pool start

One `start_session` per worker on the Start or Adopt turn: `initiation` "user_asked" (Eduardo's "orchestrate" message
is the ask), `context` "fresh", `name` `<key>-w<n>`, `title` `<KEY> worker <n> (free)`, `cwd` the first repo's clone,
`use_worktree` false, `model` `claude-opus-5-5`, `effort` "high", `permission_mode` "bypassPermissions".

`background`:

```text
Eduardo's orchestration <KEY> (<URL>) runs its sub-tasks through a pool of worker sessions nested under the
orchestrator <local_ id>. Each worker holds one ticket at a time and owns its PRs with Auto-fix until they merge;
then the orchestrator clears it and sends the next ticket. Everything runs without Eduardo.
```

`prompt`:

```text
You are <name>, a pool worker of orchestration <KEY>. Write the single line `free` to <Family notes>\<name>.md and
end your turn. Your ticket arrives by message.
```

## Ticket

The message Assign sends a free worker (a cleared one remembers nothing, so the brief stands alone). Its first line
names the ticket, which is how cost is attributed per ticket after a clear.

```text
Ticket: <SUBKEY> (<URL>): <the gap, one sentence>.
You are <name>, a pool worker of orchestration <KEY> (<URL>); orchestrator <local_ id>.
Follow ~/.claude/skills/orchestrate/reference/worker.md, and the Rules and Decisions of ~/.claude/orchestrations/<KEY>/STATE.md.
Where: <repo>, the "<profile>" worker rules in ~/.claude/skills/orchestrate/reference/repos.md, short worktree <path>.
Read first: <the ticket; files, PRs, or a sibling's findings in <Family notes>, as pointers>.
Ruled out: <what was tried or is out of scope | nothing>.
Notes file: <Family notes>\<name>.md.
Done when: every PR that resolves the ticket has merged, or your RESULT says blocked.
```

## Adopt PR

The Ticket brief for a ticket whose PR an earlier design opened (reference/adopt.md), with these lines in place of
`Read first` and `Done when`:

```text
Adopt: <PR URL> on branch <headRefName>, opened by an earlier worker. Reuse its worktree <path> when it is on disk
(uncommitted changes there are that worker's unfinished work: keep what fits the ticket), otherwise create the short
worktree from origin/<headRefName>. Read its notes <old notes file> and the PR's
unresolved threads, review bodies, comments and checks, then own it (worker.md, Taking a ticket, step 9) and answer
what is open.
Done when: every PR that resolves the ticket has merged, or your RESULT says blocked.
```

## Nudge

```text
<PR> has <the item: a thread, a review body, a red check, a conflict> unanswered since <time>: <the item verbatim>.
Answer it as worker.md says, then end your turn.
```

## Release

```text
<SUBKEY> ended (<merged | dropped | yielded to <name>: push nothing more to its PRs>). Follow worker.md, Release.
```

## Re-brief

The Ticket brief, sent after a stuck worker was cleared (pr-lifecycle.md, Stuck worker), with this line after its
first:

```text
You held this ticket before a clear; your notes file has where you were. Carry on in that worktree and branch, and
first do: <the item the worker was stuck on, or the answer to the question it waited on>.
```
