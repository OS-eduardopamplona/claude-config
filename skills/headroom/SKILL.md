---
name: headroom
description: Whether this PC has room for one more orchestration, and how many slots and workers it can take, from the resource sampler's last 7 days and the orchestrations running now, with a chart. Use when Eduardo asks if he can start another orchestration or a job for a Jira parent, how much capacity is left, what is taking the room, or when orchestrate Start sizes a new pool.
---

# Headroom

**Room** is the number of builds the machine held at once without maxing out, minus the builds already promised to
running orchestrations and to sessions building outside them. RAM is the binding limit on this PC, and only builds and
test runs move it, so room counts builds, and workers waiting on CI or a review cost only their idle footprint.

## Steps

1. **Count the pickable sub-tasks** of `<KEY>`, as orchestrate's Assign defines pickable: To Do, unassigned or
   Eduardo's, created at least 60 minutes ago, and no PR in OutSystems carrying the sub-task key in its title. One JQL
   (`parent = <KEY> AND status = "To Do"`), then `gh search prs "<SUBKEY> in:title" --owner OutSystems --json number`
   for each candidate. Done when every To Do sub-task is counted in or out.
2. **Assess:** `python ~/.claude/telemetry-tools/headroom.py <KEY> --pickable <n>`. It prints the assessment as JSON
   and saves it under `~/.claude/telemetry/headroom/`. When its `latest_minute` is more than 10 minutes old, the
   sampler has stopped: say so first, since every number is stale, and point to orchestration-telemetry's sampler
   section.
3. **Chart** it on a direct ask; Start skips this step. Load the `dataviz` skill and `mcp__visualize__read_me`
   (chart, data_viz), then one `mcp__visualize__show_widget` with, top to bottom:
   1. The verdict, the `line` to type, and one sentence on why: the build tokens (`tokens`, or `builds_at_once`
      before the gate is in use; flagged when not `measured` or overridden) against builds promised (`demand.builds`).
   2. Gauges for RAM and CPU (`gauges`: now and p95 over 24 h) and free disk.
   3. A bar of RAM by owner now (`owners`), each orchestration its own segment.
   4. The same bar with the new job added (`projected.ram_gb` against `ram_total_gb`).
   5. What would free room (`frees`): builds holding or waiting for tokens, by owner (slots of running orchestrations
      before the gate is in use), builds outside the gate, big non-Claude programs.
   6. A small table from `levels`: minutes seen and maxed at each count of builds at once.
4. **Reply** with the verdict, the line, and the one thing that would free the most room.

Done when the reply names the verdict and either the line to type or what has to finish first.

## The rule

The script holds the numbers; change them there.

- **Builds at once** (`k`): the largest count of sessions building or testing at the same minute (at least half a
  core in build and test processes) that kept maxed minutes under 5% over the last 7 days, scanning up from one and
  stopping at the first count that fails or has under 30 minutes of data. A maxed minute is resource_report's: CPU at
  85% or more, RAM in use at 95% or more, or disk idle under 10%. With no count measured, `k` is 3 and flagged.
- **Tokens:** the build gate (`build_gate.py`, which orchestrate's workers run every build, test run and sweep
  through) holds `k` tokens, at least 1, unless Eduardo overrides the count with `build_gate.py tokens <n>`.
- **Demand:** once the gate is in use (`~/.claude/telemetry/build-gate` exists), the tokens held and waited for now,
  plus the sessions building now without a token. Before that, the slot count on the `Capacity:` line of every
  STATE.md whose orchestrator session is unarchived and was active in the last 3 hours, plus the sessions building
  now outside those orchestrations. A worker belongs to the orchestrator its session record names in `spawnedFrom`.
- **Slots:** the token count (`k` before the gate is in use) minus demand, at most the pickable count. **Go** at 2 or
  more, **go smaller** at 1, **wait** at 0.
- **Pool:** as many idle workers as fit in free RAM minus 4 GB at the measured p95 idle footprint, at most 12 and at
  most the pickable count, and never fewer than the slots.
