# Repo profiles

## Jira RDMST

cloudId `3755dbe1-fa22-4c37-956e-59bea84af9cf`. Transitions: To Do 11, In Progress 31, Discarded 41, Done 51, In Code
Review 61. Eduardo's account `712020:fa0241f3-5314-4e06-8cf8-dd975bf1bb12`.

## Shared machine

- Workers share one machine: stop a process by its PID only (a worker that killed by image name took down every
  dotnet process).
- **Busy** for pickup: free RAM under 8 GB (`(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB`), or,
  when STATE.md's Rules allow one build at a time, a `dotnet.exe` running ` build`, ` test` or `vstest.console`.
- One build at a time: a worker whose ready PR waits on its reaction (a review thread, red CI) takes the slot first.
  It writes `gate-<name>` in the family folder while it waits and deletes it when its build ends; any other worker's
  waiter also waits while a `gate-*` file other than its own exists.

## OutSystems.ModelExtensions

- **Worker rules:**
  - Work in a short worktree `C:\git\me-<n>` from `C:\git\OutSystems.ModelExtensions`; the app's worktree path is too
    long for GitVersion (LibGit2 "path too long").
  - Full `dotnet build` first.
  - While STATE.md's Rules allow one build at a time, run locally only the tests your change touches (the new tests
    and their classes, red and green); a wider regression run goes to a 432 build queued on your branch (the Infra
    rerun command), not the machine.
  - Before each push: `dotnet format whitespace . --folder --exclude '**/Results/**' localpackages '**/bin/**' '**/obj/**'`.
  - Never commit `GitVersion.yml`.
- **CI:** Azure pipeline, project ArtifactRepository, definition 432. Green when every Azure check passes, including
  `OutSystems.ModelExtensions`. Failed tasks: `az devops invoke --organization https://dev.azure.com/OutSystemsRD --area build --resource timeline --route-parameters project=ArtifactRepository buildId=<id> --api-version 7.1`,
  then `--resource logs ... logId=<id>`. Infra rerun:
  `az pipelines build queue --organization https://dev.azure.com/OutSystemsRD --project ArtifactRepository --definition-id 432 --branch <headRefName>`.
- **Ready-PR cap:** at most `MAX_READY_PRS` PRs are ready at once (a repository variable, 50 when unset since #2314;
  `.github/workflows/pr-limit.yml`). A PR marked ready over the cap first drafts the most idle ready PR labeled
  `inactive` (24 h without a person's activity, `pr-inactive.yml`); with none to draft it goes back to draft itself,
  its build is canceled and its auto-merge is off. A draft gets no PR build
  (`pr.drafts: false`), so the worker validates it with a 432 build queued on its branch (the Infra rerun command).
  Once that build is green, while the cap is reached (`gh pr list --state open --limit 300 --json isDraft,author --jq '[.[]|select(.isDraft==false and (.author.login|test("dependabot")|not))]|length'`;
  Dependabot's PRs don't count, and the default limit of 30 truncates the list; count with that command only, since
  a plain count of ready PRs includes Dependabot's), the worker adds the `waiting-for-pr-slot` label instead of
  marking it ready. `pr-promote.yml` marks labeled drafts ready, oldest
  created first. Never apply `bypass-pr-limit` without Eduardo.
- **Merge:** a draft can't carry auto-merge. The worker turns it on as soon as the PR is ready (promoted or marked),
  without waiting for CI, since auto-merge waits for the required checks itself; the orchestrator pings it on promotion.
- **Cloud:** environment `ts-agent-p1`. Restore needs the private NuGet feed, the `@outsystems` npm packages and Node
  22.18+; a restore failure means the ticket goes to a local worker.

## OutSystems.Model

- **Worker rules:** work in a short worktree `C:\git\om-<n>` from `C:\git\OutSystems.Model`; the
  `outsystems-model` rule applies.
- **CI:** GitHub checks; green when all pass. Infra rerun: `gh run rerun <run-id> --failed`.
- **Merge:** the worker turns on auto-merge once the PR is ready (Eduardo's choice in both December 2026
  orchestrations); a Decision may hold one back.
- **Release:** consumers see a change once a Model release carrying it is on the feed (pipeline 298's tag run); hold
  dependent tickets until then.

## Owner-merged (rd-ai-agents-evals, rd-ai-agent-lib)

- Track the PR by the URL the worker reports. Code owners merge: never turn on auto-merge.
