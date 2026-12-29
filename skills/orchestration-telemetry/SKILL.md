---
name: orchestration-telemetry
description: Tokens, cost, active time, CI minutes, review rounds, CPU, RAM, disk and tool time per Claude session and per ticket, from local files, plus a capacity sizing for a dedicated agent machine. Use when asked for "telemetry for this session" or for session `local_…`, what a session and the sessions it started, a ticket or an orchestrator's family cost or used, what every session on this machine used since a date, how big a machine for the agents should be, to refresh the ledger dashboard, what is maxing out this PC (the daily machine-load report), or when the OTel export or the resource sampler stops writing.
---

# Orchestration telemetry

Everything lives under `~/.claude`: the scripts in `telemetry-tools/`, the data in `telemetry/` (git-ignored). Python 3, no packages.

| Piece | What it does | Output |
|---|---|---|
| `otlp_receiver.py` | OTLP/HTTP JSON receiver on `127.0.0.1:14318`, started at logon by the `claude-otlp-receiver` Startup shortcut (pythonw) | `telemetry/otel/{logs,metrics}-<date>.jsonl` |
| `settings.json` `env` | `CLAUDE_CODE_ENABLE_TELEMETRY` and the `OTEL_*` vars point every new session at the receiver | — |
| `resource_sampler.py` | started by the receiver: every 2 s reads every process, protected ones such as Defender included, in one `NtQuerySystemInformation` call (no admin): CPU, memory, I/O. Attributes each to the CLI session above it in the process tree, or after that CLI exits to it as a leftover; sorts it into a kind; adds disk idle and queue, paging and process starts. Writes one line a minute (machine, kinds, sessions, leftovers, desktop app, unattributed); `--once` prints a line | `telemetry/resources/samples-<date>.jsonl` |
| `process_categories.json` | first-match rules from image name (and, for `dotnet.exe`, command line) to a kind: build, test, node, defender, system, background, ...; the sampler reloads it each minute | — |
| `resource_report.py` + `resource_report.html` | `build` sums samples into one summary per local day (kept forever), then a report for the days since the last `mark` with a 7-day trend, and prints a digest; `render` writes the page from it and `findings.json`, redacting names in `~/.claude/customer-names.txt`; `mark` records the window as reported | `telemetry/resources/daily/<date>.json`, `telemetry/resources/report/` |
| `hooks/telemetry-register.sh` | `SessionStart` and `UserPromptSubmit` hook: maps a CLI's pid to its desktop session | `telemetry/pids/<pid>.json` |
| `backfill.py` | tokens by type and model, list-price cost, idle-capped active minutes per CLI session, from `projects/**/*.jsonl` (subagents folded into their parent) | `telemetry/backfill/sessions.json` |
| `rollup.py` + `capacity.py` | one row per ticket for a session and its descendants (`--root`), or per ticket, repo or family for every session on the machine (`--all`): sessions, local or cloud, cost, active and wall time, tool time by kind (build, test, git, ...), CPU hours, peak RAM, worktree disk, PRs, CI runs/minutes/reruns, human review rounds, Jira state; and a `capacity` block (concurrency, peaks, footprint per session, `sizing`) | `telemetry/rollup/<root>.json` (or `all-<group>-<date>.json`) and `.csv` |
| `dashboard.py` + `dashboard.html` | renders a roll-up as one page, whose title and copy follow its shape: one session, a family, or all sessions | `telemetry/dashboard/<root>.html` |

## Telemetry for one session, on demand

1. `python ~/.claude/telemetry-tools/rollup.py --root self --report` for the session asking (`CLAUDE_CODE_HOST_SESSION_ID`, else `telemetry/pids/<CLAUDE_PID>.json`), or `--root <local_ id or prefix>` for another. It takes that session and every session it started, recursively, since the root started (`--since` overrides); `--state` and `--root-ticket` are optional. `--report` prints a Markdown summary per row: cost, tokens, active and wall time, tool time by kind, CPU, RAM, disk, PRs, CI and review rounds.
2. Answer from that summary. Say "not measured" with its reason for a value the roll-up has none for, never 0.
3. When a page helps, `python ~/.claude/telemetry-tools/dashboard.py telemetry/rollup/<root>.json` and publish `telemetry/dashboard/<root>.html` as a new artifact. Never publish it over the ledger below.

## Every session on the machine

`python ~/.claude/telemetry-tools/rollup.py --all --since <YYYY-MM-DD> --group ticket|repo|family --report`: every desktop session active since then, and every CLI transcript with no desktop record, one row per ticket, repo or family (the top session's ticket or title). Its `capacity` counts every local session on the machine, so size a machine request from this view, not from one family.

## Refresh the ledger

1. Refresh the Jira cache when statuses matter: run the Atlassian MCP `searchJiraIssuesUsingJql` (cloudId `3755dbe1-fa22-4c37-956e-59bea84af9cf`, `parent = <epic> OR key = <epic>`, fields `summary,status,created,resolutiondate,statuscategorychangedate,assignee,parent`) and write `telemetry/jira/issues.json` as `{fetched_at, source, issues: {KEY: {summary, status, status_category, created, resolutiondate, statuscategorychangedate, assignee, parent}}}`. Summary fields only: a changelog costs ~10K tokens per issue.
2. `python ~/.claude/telemetry-tools/rollup.py --root <local_ id or prefix> --state <orchestrator state file> --root-ticket <epic> --since <YYYY-MM-DD>`; `--no-remote` skips `gh` and `az`; `--no-disk` skips measuring worktrees (cached 6 h in `telemetry/cache/disk.json`).
3. `python ~/.claude/telemetry-tools/dashboard.py` renders the newest roll-up.
4. Publish `telemetry/dashboard/<root>.html` with the Artifact tool. The RDMST-5555 ledger is `https://claude.ai/code/artifact/2753cc60-a9ae-4fe5-b1f6-6c552b3ceea1`: pass it as `url` from any other session, which keeps the link.

Done when the publish returns a new version and every ticket worked since `--since` has a row.

## Daily machine-load report

The `machine-load-report` scheduled task (weekdays 08:30, Sonnet 5.5; prompt in `~/.claude/scheduled-tasks/machine-load-report/SKILL.md`) runs `resource_report.py build`, writes `report/findings.json` from the digest, runs `render`, publishes `report/index.html` from a scratchpad copy to `https://claude.ai/artifact/6bmnibBoHtSyXDPoYphSdK` (slug in `report/state.json`), then runs `mark`. It only reports. By hand, follow the same steps; `build --since/--through YYYY-MM-DD` picks other days.

- A minute is maxed out when CPU averages 85% or more, RAM in use reaches 95% of physical, or the disk is idle under 10%. Committed memory above physical RAM is normal on this PC and is not a sign of swapping.
- A busy session uses at least half a core in the minute. The tipping point is the first busy count, over 7 days, with at least 10 minutes that are maxed out at least half the time.
- A leftover is a process still running 30 minutes after its session's CLI exited.
- The report suggests a Dev Drive for `C:\git` once Defender is over 10% of CPU on every day, with at least 5 days measured.

## How a session finds its ticket

`rollup.py` walks the desktop session records (`Claude-3p/claude-code-sessions/**/local_*.json`, and `Claude-Data/*/claude-code-sessions/**` for older sessions) down from the root through `spawnedFrom.sessionId`; `--all` takes every record instead. Each `clear_session` starts a new transcript and lists the old one in the record's `clearHistory.left`, so a pool worker has one transcript per ticket. With `--root` or `--all --group ticket`, each transcript is booked under the first `Ticket: <KEY>` line that starts a line of one of its prompts (the orchestrate Ticket brief opens with it). A transcript with none takes the session's ticket: its row in the state file's Worker column, else the first non-epic `RDMST-nnnn` in its title, spawn name, branch or PR branches. A PR belongs to the ticket its title or branch names. The root finds its own ticket the same way; it is `orchestration` only when it started sessions and names no ticket (`--root-ticket` otherwise), and `unmapped` alone.

## Capacity sizing

`capacity.sizing` gives cores, RAM and disk for a machine that runs the local sessions, each input marked measured or missing with its source. Cores and RAM are the 95th percentile of concurrent local sessions times the 95th percentile footprint of one session (plus 4 GB for the OS); disk is the worktrees times 1.2. Multiplying two 95th percentiles overstates RAM, since sessions rarely peak together: compare with the machine's own peak (`capacity.resources`). The footprint needs days of samples before it is a basis for a request.

## Gaps

- Resource data exists only from 2026-11-10 16:12 UTC, when the sampler started; earlier sessions have tool time from their transcripts, not CPU or RAM. A row without samples says "not measured" and why (before the sampler, receiver down, CLI never mapped, cloud), in `resources_notes`; one sampled for under 90% of its active minutes says "partly measured".
- A process that lives under 2 s is missed, and a process's CPU after its last sample is lost: the sampler sees about 85-96% of machine CPU. Before 2026-12-15 12:19 UTC it read every 15 s, could not open protected processes and saw about half; those lines have no kinds, disk, paging or leftovers. A process whose CLI exited before the sampler started is unattributed. A CLI started before the hook maps on its next prompt.
- Cloud sessions have no resource data, and their concurrency counts from their first to their last mention in the transcripts.
- Tool time is wall time, not CPU. A worktree shared by two tickets counts in both rows.
- Cloud sessions have no local transcripts or OTel: counted from `cloudSpawnedTasks` and the state file's `session_` ids, never costed.
- Cost is list price from `PRICES` in `backfill.py`; add a model there when a row lists it under `unpriced_models`. OTel `claude_code.cost.usage` and `active_time.total` show beside the estimate once a session exported them.
- Jira cycle time is created to resolved (or now), with no transitions.
- Repos with no Azure DevOps definition (rd-ai-agent-lib, evals) take CI from `gh run list` on the head branch.

## When the export stops

- The sampler runs inside the receiver and reports its own CPU apart, as `sampler_cpu_s` (about 15 ms per 2 s sample). After changing it, restart the receiver: stop the `pythonw.exe` running `otlp_receiver.py`, then open the Startup shortcut. Once a day it deletes `resources/samples-*` and `otel/*-<date>.jsonl` older than 90 days and `pids/` files untouched for 30 days. A sampler error lands in `telemetry/otel/receiver.log`; `python ~/.claude/telemetry-tools/resource_sampler.py --once` checks it by hand.
- `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:14318/health` answers 200 while the receiver runs; otherwise start the Startup shortcut again. Ports 4317/4318 belong to the os-ts Aspire containers, hence 14318.
- Only sessions started after the `env` change export. `claude -p` with an expired login exports startup events but no `api_request`.
- On Windows, `subprocess` needs `shutil.which` to find `az` (`az.cmd`).
