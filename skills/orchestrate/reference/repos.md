# Repo profiles

## Jira RDMST

cloudId `3755dbe1-fa22-4c37-956e-59bea84af9cf`. Transitions: To Do 11, In Progress 31, Discarded 41, Done 51, In Code
Review 61. Eduardo's account `712020:fa0241f3-5314-4e06-8cf8-dd975bf1bb12`. Issue text follows
`~/.claude/rules/jira-conventions.md`. Closing a Bug (transition 51) needs `customfield_16044` Escape Identified By as
an array (`[{"id":"44403"}]` Tests), `customfield_16040` Escape Reason (`{"id":"45642"}` Not an Escape, found during
development) and optionally `customfield_16151` (`{"id":"45633"}` test added).

## Shared machine

- Workers share one machine: stop a process by its PID only (a worker that killed by image name took down every
  dotnet process).
- Assign is never gated on machine load. The machine runs each worker's full `dotnet build -m:3` and its targeted
  tests only; the full test suite and every wider regression run go to the PR pipeline.
- Builds wait on the build gate's tokens ([worker.md](worker.md), Building), shared by every session on the machine
  that uses it, across orchestrations. The token count is headroom's `k`, the builds at once the machine held without
  maxing out (at least 1; 3 while unmeasured); only Eduardo overrides it (`build_gate.py tokens <n>`, `tokens auto` to
  clear). A token whose holder died goes to the next waiter at once, a live holder's after its lease (3 hours by
  default). A worker whose ready PR waits on its reaction goes first (`--first`).
- From Git Bash, a `gh` body that starts with `/` (`/azp run`) becomes a Windows path: prefix the command with
  `MSYS_NO_PATHCONV=1`.

## Ready and auto-merge

- A PR goes ready once its whole-PR `/code-review` is clean and its CI is green (Model: see its profile).
- Auto-merge goes on only for a PR whose base is the default branch. `gh pr merge --auto` on a PR based on another
  PR's branch merges it at once into that branch (Model#4873, 2026-12-24): a stacked PR is marked ready only, and
  gets auto-merge once it retargets to the default branch.

## OutSystems.ModelExtensions

- **Worker rules:**
  - Work in a short worktree `C:\git\me-<n>` from `C:\git\OutSystems.ModelExtensions`; the app's worktree path is too
    long for GitVersion (LibGit2 "path too long").
  - Full `dotnet build -m:3` first, with `-p:DisableGitVersionTask=true -p:Version=1.0.0 -p:AssemblyVersion=1.0.0.0 -p:FileVersion=1.0.0.0`
    (or `OSVersionFromTag=true` once ME#2573 merges): GitVersion's lock is per clone and stalls the other worktrees'
    builds.
  - Run locally only the tests your change touches (the new tests and their classes, red and green); a wider
    regression run goes to a 432 build queued on your branch (the Infra rerun command), not the machine.
  - Before each push: `dotnet format whitespace . --folder --exclude '**/Results/**' localpackages '**/bin/**' '**/obj/**'`.
  - Never commit `GitVersion.yml`.
  - Before pushing a TypeScript dialect change, run three guard tests locally: `KindRuleTests` (a type test added,
    moved or removed, or a method holding one renamed: add or rename its `<Code>` partition entry),
    `RuntimeSurfaceTests` (a type that a signature uses) and `TypeScriptAppStrategyTests.EmptyAppGeneratedFiles` (any
    emitted-file change: copy Obtained over Expected only when the diff is intended).
  - After any edit under `src/OutSystems.ModelExtensions.TextualRepresentation.TypeScript/Template/libs/platform/*.ts`,
    run `GeneratedFilesTests.TheTemplatesDeclarationsAreWhatTheRuntimeBuildDeclares`; when red, refresh with
    `REFRESH_TEMPLATE_DECLARATIONS=true` (the `@outsystems` npm feed reachable) and commit every `.reflet/types` file
    it writes, new ones included.
- **CI:** Azure pipeline, project ArtifactRepository, definition 432. Green when every Azure check passes, including
  `OutSystems.ModelExtensions`. Failed tasks: `az devops invoke --organization https://dev.azure.com/OutSystemsRD --area build --resource timeline --route-parameters project=ArtifactRepository buildId=<id> --api-version 7.1`,
  then `--resource logs ... logId=<id>`. Infra rerun, and the build of a draft:
  `az pipelines build queue --organization https://dev.azure.com/OutSystemsRD --project ArtifactRepository --definition-id 432 --branch <headRefName>`.
- **Release label:** every PR carries one before it merges: `patch` when it changes `src/`, `skip-release` when it
  changes only tests or docs, `minor` for a new public surface. A PR merged without one gets no release tag.
- **Ready-PR cap:** at most `MAX_READY_PRS` PRs are ready at once (a repository variable, 50 when unset since #2314;
  `.github/workflows/pr-limit.yml`). A PR marked ready over the cap first drafts the most idle ready PR labeled
  `inactive` (24 h without a person's activity, `pr-inactive.yml`); with none to draft it goes back to draft itself,
  its build is canceled and its auto-merge is off. A draft gets no PR build (`pr.drafts: false`), so the worker
  validates it with a 432 build queued on its branch (the Infra rerun command). Once that build is green, while the
  cap is reached, the worker adds the `waiting-for-pr-slot` label instead of marking it ready; `pr-promote.yml` marks
  labeled drafts ready, oldest created first, without auto-merge (the tick turns it on). Count ready PRs only with
  `gh pr list --repo OutSystems/OutSystems.ModelExtensions --state open --limit 300 --json isDraft,author --jq '[.[]|select(.isDraft==false and (.author.login|test("dependabot")|not))]|length'`
  (Dependabot's PRs don't count, and the default limit of 30 truncates the list); `pr_status.py` prints it. Never
  apply `bypass-pr-limit` without Eduardo.
- **Merge:** a draft can't carry auto-merge. Turn it on as soon as the PR is ready (promoted or marked), without
  waiting for CI: auto-merge waits for the required checks itself.

## OutSystems.Model

- **Worker rules:** work in a short worktree `C:\git\om-<n>` from `C:\git\OutSystems.Model`; the rules in
  `~/.claude/rules/outsystems-model.md` and the repo's `.claude/CLAUDE.md` apply. Build with
  `-p:Version=13.1584.1 -p:AssemblyVersion=13.0.0.0 -p:FileVersion=13.1584.1.0` (or `OSVersionFromTag=true` once
  Model#4831 merges).
- **CI:** GitHub checks; green when all pass. A draft gets no full pipeline run: once its `/code-review` is clean, it
  goes ready and its CI starts there. Infra rerun: `gh run rerun <run-id> --failed`. A failure on a test outside the
  diff: check `git merge-base --is-ancestor <master fix> <build sourceVersion>` first; a merge ref built on an older
  master keeps failing on flakes master already fixed, and a master merge fixes it (Model#4869).
- **Merge:** auto-merge once the PR is ready (Eduardo's choice in the December 2026 orchestrations); a Decision may
  hold one back.
- **Release:** consumers see a change once a Model release carrying it is on the feed (pipeline 298's tag run); hold
  dependent tickets until then.

## Owner-merged (rd-ai-agents-evals, rd-ai-agent-lib)

- Track the PR by the URL the worker reports. Code owners merge: never turn on auto-merge.
