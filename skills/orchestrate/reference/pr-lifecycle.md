# PR lifecycle

Apply to each `working`, `in-review` and `paused` row on every tick. The row's repo profile in
[repos.md](repos.md) says how CI, reruns and merging work there.

## Read

- **No PR yet:** `gh pr list --repo <repo> --search "<SUBKEY> in:title" --state all` in each of the orchestration's
  repos. A PR by OS-eduardopamplona is the worker's: fill `PR`, row → `in-review`. A PR by anyone else means the
  ticket is theirs: stop the worker (`stop_session` when running), row → `skipped` ("yielded to <author>"), archive
  the worker.
- **PR:** `gh pr view <n> --repo <repo> --json state,isDraft,headRefOid,headRefName,mergeable,autoMergeRequest,reviewDecision,reviews`,
  `gh pr checks <n> --repo <repo>`, and unresolved review threads (`gh api graphql`, `pullRequest.reviewThreads` with
  `isResolved`, first comment's author and body).
- **Worker:** `get_session` with its full `local_` id. A slot run sends no turn-end note, so this read is how you
  learn that its turn ended.

Skip the row when `headRefOid` equals `Head`, it isn't CONFLICTING, and no review thread or CHANGES_REQUESTED review is
newer than `Checked`. Pending checks skip CI only.

## React

| PR state | Reaction |
|---|---|
| Opened | the worker binds it and turns on Auto-fix; if it didn't, SendMessage it to; if its notes say the app refused, relay every reaction below yourself by SendMessage |
| Green | `gh pr ready` if draft, or queue it per the profile's ready-PR cap; ticket → In Code Review; one PR-link comment per ticket; merge per the profile |
| Promoted from a queue | the worker turns on auto-merge; the PR's fresh build is its CI from here |
| Red, test failure | failing tests and their first error lines → the worker, verbatim |
| Red, infra (agent lost, timeout, no test failure) | rerun per the profile yourself; `Head` → `—` |
| Conflicting | the worker merges the default branch, resolves, runs the targeted tests, pushes; a draft that waits only on a person's input (a toggle uuid, a decision) skips this and takes one merge right before it goes ready |
| Review | an unresolved thread or a person's CHANGES_REQUESTED → the worker, verbatim; it fixes or replies with the reason, pushes, resolves the thread |
| Merged | ticket → Done; remove the profile's short worktree if it is still on disk (`git -C <clone> worktree remove --force <short path>`); archive the worker (the Start decision); row → `done` |
| Closed unmerged | by the worker or Eduardo: the row follows the worker's RESULT, or a newer PR for the ticket when there is one. By anyone else: row → `dropped` with who closed it and why (from the PR); the ticket back to To Do, unassigned, with a comment linking the PR and that reason; archive the worker. The PR keeps the ticket from being picked again |

A cloud row's reactions go to its relay, which forwards them. Send reactions to a `paused` row's worker only once the
pause lifts.

## Stuck worker

A local worker is **stuck** when its run is `needs_input`, or working with no activity for 45 minutes, or idle one
tick after a reaction with no new head (a message the app held included). Read its transcript's tail; a question it
waits on you answer by SKILL.md's **Without Eduardo**. Archive it (`stop_session` first when it is mid-turn), so it
can't push again; only once it is archived, hand its ticket to a fresh run: with a slot task free, set the row's
Worker to `pending <slot task>`, append `resume from <old id>: <the reaction or your answer>` to its Notes (the repo
profile stays), `run_scheduled_task` it, and write the returned id. While the app refuses the archive, or no slot task
is free, do the reaction yourself (below). A resumed run whose transcript tail stops at the same permission prompt:
row → `waiting-eduardo`. A ticket stuck again after two resumes: row → `blocked` ("stuck after 2 resumes").

To do the reaction yourself:

1. `git worktree add --detach <profile's short path>-orch origin/<headRefName>`.
2. Full build, the targeted tests, a signed commit. If signing fails, leave it staged, row → `waiting-eduardo`
   (signing), and stop.
3. `git push origin HEAD:<headRefName>`, reply on each thread you addressed, `git worktree remove`.
4. Notes: "done by orchestrator, <worker> stuck"; one Log line.

## Record

Set `Head` and `Checked` on every row you read, and keep `Notes` to the current picture.
