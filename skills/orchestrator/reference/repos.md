# Repo profiles

The default rules file every brief opens with (`orch.py on --rules`): a role reads the shared sections and the section
of its repo before its first command.

## Jira RDMST

cloudId `3755dbe1-fa22-4c37-956e-59bea84af9cf`. Transitions: To Do 11, In Progress 31, Discarded 41, Done 51, In Code
Review 61. Eduardo's account `712020:fa0241f3-5314-4e06-8cf8-dd975bf1bb12`. Issue text follows
`C:/Users/U005017/.claude/rules/jira-conventions.md`.

## Shared machine

- Agents share one machine: stop a process by its PID only (an agent that killed by image name took down every
  dotnet process).
- Each worker builds locally: the full `dotnet build -m:3` once, then only the tests its change touches, by
  `--filter`. The full suite and every wider regression run go to the PR pipeline.
- Heavy work (builds, tests, sweeps) runs on two agents at once; [dispatch.md](dispatch.md) says how to queue the rest.

## Ready and auto-merge

- A PR goes ready once its CI is green and a whole-PR review of its head is recorded (`orch.py reviewed`).
- Auto-merge goes on only for a PR whose base is the repo's default branch. A PR stacked on another PR (someone
  else's, or one of a stack) is marked ready only.

## OutSystems.ModelExtensions

- **Worker rules:**
  - Work in a short worktree `C:/git/me-<n>` from `C:/git/OutSystems.ModelExtensions`; a longer worktree path breaks
    GitVersion (LibGit2 "path too long"). Remove it once its PR merges or the work is dropped.
  - Before each push: `dotnet format whitespace . --folder --exclude '**/Results/**' localpackages '**/bin/**' '**/obj/**'`.
  - Never commit `GitVersion.yml`.
- **CI:** Azure pipeline, project ArtifactRepository, definition 432. Green when every Azure check passes, including
  `OutSystems.ModelExtensions`. Failed tasks: `az devops invoke --organization https://dev.azure.com/OutSystemsRD --area build --resource timeline --route-parameters project=ArtifactRepository buildId=<id> --api-version 7.1`,
  then `--resource logs ... logId=<id>`. Infra rerun, and the build of a draft:
  `az pipelines build queue --organization https://dev.azure.com/OutSystemsRD --project ArtifactRepository --definition-id 432 --branch <headRefName>`.
- **Ready-PR cap:** at most `MAX_READY_PRS` PRs are ready at once (a repository variable, 50 when unset;
  `.github/workflows/pr-limit.yml`). A PR marked ready over the cap first drafts the most idle ready PR labeled
  `inactive` (24 h without a person's activity, `pr-inactive.yml`); with none to draft it goes back to draft itself,
  its build is canceled and its auto-merge is off. A draft gets no PR build (`pr.drafts: false`), so it is validated
  with a 432 build queued on its branch (the command above). Once that build is green, while the cap is reached, the
  PR gets the `waiting-for-pr-slot` label instead of `gh pr ready`; `pr-promote.yml` marks labeled drafts ready,
  oldest created first. Count ready PRs only with
  `gh pr list --repo OutSystems/OutSystems.ModelExtensions --state open --limit 300 --json isDraft,author --jq '[.[]|select(.isDraft==false and (.author.login|test("dependabot")|not))]|length'`
  (Dependabot's PRs don't count, and the default limit of 30 truncates the list); `scripts/pr_status.py` prints it.
  Never apply `bypass-pr-limit` without Eduardo.
- **Merge:** a draft can't carry auto-merge. Turn it on as soon as the PR is ready (promoted or marked), without
  waiting for CI: auto-merge waits for the required checks itself.

## OutSystems.Model

- **Worker rules:** work in a short worktree `C:/git/om-<n>` from `C:/git/OutSystems.Model`; the rules in
  `C:/Users/U005017/.claude/rules/outsystems-model.md` and the repo's `.claude/CLAUDE.md` apply.
- **CI:** GitHub checks; green when all pass. Infra rerun: `gh run rerun <run-id> --failed`.
- **Merge:** turn on auto-merge once the PR is ready; a recorded decision may hold one back.
- **Release:** consumers see a change once a Model release carrying it is on the feed (pipeline 298's tag run); hold
  dependent tickets until then.

## Owner-merged (rd-ai-agents-evals, rd-ai-agent-lib)

- Track the PR by the URL the worker reports. Code owners merge: never turn on auto-merge.
