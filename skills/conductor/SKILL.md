---
name: conductor
description: The hourly machine-wide run that steers every orchestration unattended. It wakes stalled orchestrators, pauses and reopens ticket claims by machine load, unparks queued orchestrations when room frees, tunes the build tokens and writes the daily digest. Use when the conductor scheduled task fires, when Eduardo asks what the conductor did or how all orchestrations stand, or to park or unpark an orchestration.
---

# Conductor

The **conductor** sits above every orchestration. It runs unattended as the `conductor` scheduled task, so it can read
every STATE.md, change the gate and message orchestrators, but it starts no session: each orchestration and its pool
still begin on Eduardo's typed `orchestrate <KEY>`. It steers what exists through **directives**, which orchestrators
read at Assign, and through messages, which wake them.

## Steps

1. **Decide:** `python ~/.claude/telemetry-tools/conductor.py run`. It prints the plan as JSON and records it in
   `~/.claude/orchestrations/_conductor/` (`directives.json`, `queue.json`, `state.json`).
2. **Message:** send every `messages` entry with `mcp__ccd_session_mgmt__send_message` (`session_id`, `message`). A
   refusal is a line in the reply.
3. **Tune tokens:** when `build_gate.py --help` lists `tokens tune`, run
   `python ~/.claude/telemetry-tools/build_gate.py tokens tune` and keep its JSON line for the reply.
4. **Digest**, when `digest.due`: write `~/.claude/orchestrations/_conductor/digest-<today>.md` with, per orchestration,
   one line of its rows by status and each `waiting_eduardo` row with its notes; then each `gone` key with "type
   `orchestrate <KEY>` in a fresh session to adopt"; the `queue`; `claims` with `load`; the token count; and a warning
   first when `sampler_stale`.
5. **Tidy:** `list_task_runs` for `conductor`, and `archive_session` each run session that is not running.
6. **Reply** with one line per action (resumed, claims paused or reopened with the load, unparked with its slots,
   tokens changed), then the digest when due. With nothing done: `conductor: no change, load <maxed_share>, claims
   <claims>`.

Done when every message is sent or its refusal is in the reply, and the digest file exists when one was due.

## The rule

`conductor.py` holds the numbers; change them there.

- **Live:** a STATE.md with a `Capacity: <n> slots, pool <m>` line and at least one row not `done`, `dropped`,
  `skipped` or `discarded`, whose orchestrator session is unarchived. An archived orchestrator makes its key **gone**.
- **Stalled:** the `Tick cron` line's `last tick` is older than two tick intervals. The message is
  `Resume the <KEY> orchestration: run the orchestrate skill's Resume, then a tick.`
- **Claims:** over the last 60 sampler minutes (at least 30 of them), a maxed share of 20% or more pauses new claims
  in every live orchestration; 5% or less reopens them; in between keeps the last call. A maxed minute is
  resource_report's.
- **Unpark:** while claims are open, the oldest parked live orchestration in `queue.json` gets headroom's slots for its
  key, capped at its pool; one per run, so the next run sees its builds before unparking another.
- **Digest:** the first run at or after 08:00 local time each day.

## Parking

orchestrate's Start parks a job when headroom says wait: it starts with 0 slots and a small pool and runs
`python ~/.claude/telemetry-tools/conductor.py park <KEY> --pool <pool>`. To see what would happen without changing
anything: `conductor.py plan`.
