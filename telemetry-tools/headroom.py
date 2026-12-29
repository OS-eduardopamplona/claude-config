import argparse
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build_gate  # noqa: E402
from resource_report import BUSY_CORE_SHARE, maxed_flags  # noqa: E402

HOME = Path.home() / ".claude"
SAMPLES = HOME / "telemetry" / "resources"
ORCHESTRATIONS = HOME / "orchestrations"
SNAPSHOTS = HOME / "telemetry" / "headroom"
HISTORY_DAYS = 7
GAUGE_HOURS = 24
LEVEL_MIN_MINUTES = 30
MAXED_SHARE_LIMIT = 0.05
DEFAULT_BUILDS_AT_ONCE = 3
DEFAULT_IDLE_GB = 0.64
MIN_IDLE_SAMPLES = 100
DEFAULT_BUILDER_GB = 2.3
RAM_MARGIN_GB = 4.0
ORCHESTRATOR_QUIET_HOURS = 3
POOL_CAP = 12
BUILD_CATEGORIES = ("build", "test")
NON_CLAUDE_CATEGORIES = {"background": "browsers, Slack, Teams and other apps", "ide": "IDEs",
                         "defender": "Defender scans", "other": "other programs"}


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def read_minutes(samples, since, until):
    day = since.date()
    while day <= until.date():
        f = Path(samples) / f"samples-{day}.jsonl"
        if f.is_file():
            with open(f, encoding="utf-8") as fh:
                for raw in fh:
                    try:
                        d = json.loads(raw)
                        ts = parse_ts(d["ts"])
                    except (ValueError, KeyError):
                        continue
                    if since <= ts <= until:
                        yield ts, d
        day += timedelta(days=1)


def is_building(s):
    cats = s.get("categories") or {}
    return sum(cats.get(c, 0) for c in BUILD_CATEGORIES) >= BUSY_CORE_SHARE * 60


def is_maxed(m):
    return any(maxed_flags(m, m.get("disk_idle_pct_avg") is not None))


def builds_at_once(minutes):
    levels = {}
    for _, d in minutes:
        c = sum(1 for s in d.get("sessions") or [] if is_building(s))
        n, maxed = levels.get(c, (0, 0))
        levels[c] = (n + 1, maxed + is_maxed(d.get("machine") or {}))
    k = 0
    for c in range(1, max(levels, default=0) + 1):
        n, maxed = levels.get(c, (0, 0))
        if n < LEVEL_MIN_MINUTES or maxed / n >= MAXED_SHARE_LIMIT:
            break
        k = c
    n1 = levels.get(1, (0, 0))[0]
    if k == 0 and n1 < LEVEL_MIN_MINUTES:
        return {"value": DEFAULT_BUILDS_AT_ONCE, "measured": False}, levels
    return {"value": k, "measured": True}, levels


def capacity_slots(text):
    m = re.search(r"^Capacity:\s*(\d+)\s+(?:slots?|local workers?)", text, re.M)
    return int(m.group(1)) if m else 0


def running_orchestrations(orchestrations, meta, now):
    quiet_since = (now - timedelta(hours=ORCHESTRATOR_QUIET_HOURS)).timestamp() * 1000
    running = []
    for f in sorted(Path(orchestrations).glob("*/STATE.md")):
        text = f.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^Orchestrator:\s*(local_[\w-]+)", text, re.M)
        if not m:
            continue
        s = meta.get(m.group(1))
        if not s or s.get("isArchived") or (s.get("lastActivityAt") or 0) < quiet_since:
            continue
        running.append({"key": f.parent.name, "orchestrator": m.group(1), "slots": capacity_slots(text)})
    return running


def root_of(sid, meta):
    seen = set()
    while sid and sid not in seen:
        seen.add(sid)
        s = meta.get(sid) or {}
        parent = s.get("parentSessionId") or (s.get("spawnedFrom") or {}).get("sessionId")
        if not parent:
            return sid
        sid = parent
    return sid


def idle_gb(minutes):
    sizes = sorted(s.get("rss_mb_max") or 0 for _, d in minutes for s in d.get("sessions") or []
                   if not is_building(s) and (s.get("cpu_s") or 0) < BUSY_CORE_SHARE * 60)
    if len(sizes) < MIN_IDLE_SAMPLES:
        return {"value": DEFAULT_IDLE_GB, "measured": False}
    return {"value": round(sizes[int(0.95 * (len(sizes) - 1))] / 1024, 3), "measured": True}


def owner_of(sid, meta, keys):
    root = root_of(sid, meta)
    if root in keys:
        return keys[root]
    return (meta.get(root) or {}).get("title") or "unknown session"


def owners_of(latest, meta, keys):
    ram, cpu = {}, {}
    for s in latest.get("sessions") or []:
        o = owner_of(s.get("host_session"), meta, keys)
        ram[o] = ram.get(o, 0) + (s.get("private_mb_max") or s.get("rss_mb_max") or 0) / 1024
        cpu[o] = cpu.get(o, 0) + (s.get("cpu_s") or 0) / 60
    ram["Claude app"] = ((latest.get("app") or {}).get("rss_mb_max") or 0) / 1024
    cpu["Claude app"] = ((latest.get("app") or {}).get("cpu_s") or 0) / 60
    used = (latest.get("machine") or {}).get("mem_used_gb_max") or 0
    ram["everything else"] = max(0.0, used - sum(ram.values()))
    rows = [{"owner": o, "ram_gb": round(ram[o], 3), "cores": round(cpu.get(o, 0), 2)} for o in ram]
    return sorted(rows, key=lambda r: (r["owner"] == "everything else", -r["ram_gb"]))


def frees_of(running, latest, meta, keys, gate, outside):
    if gate is None:
        frees = [{"what": f"{o['key']} slots", "builds": o["slots"]} for o in running if o["slots"]]
    else:
        builds = {}
        for r in gate["held"] + gate["waiting"]:
            o = owner_of(r.get("session"), meta, keys)
            builds[o] = builds.get(o, 0) + 1
        frees = [{"what": f"{o} builds", "builds": n} for o, n in sorted(builds.items(), key=lambda kv: -kv[1])]
    for s in outside:
        frees.append({"what": f"build in {owner_of(s.get('host_session'), meta, keys)}", "builds": 1})
    for name, c in sorted((latest.get("categories") or {}).items(), key=lambda kv: -(kv[1].get("private_mb_max") or 0)):
        gb = (c.get("private_mb_max") or 0) / 1024
        if name in NON_CLAUDE_CATEGORIES and gb >= 1:
            frees.append({"what": NON_CLAUDE_CATEGORIES[name], "ram_gb": round(gb, 1)})
    return frees


def p95(values):
    values = sorted(values)
    return values[int(0.95 * (len(values) - 1))] if values else None


def builder_gb(minutes):
    sizes = sorted(s.get("private_mb_max") or 0 for _, d in minutes for s in d.get("sessions") or [] if is_building(s))
    if len(sizes) < MIN_IDLE_SAMPLES:
        return {"value": DEFAULT_BUILDER_GB, "measured": False}
    return {"value": round(sizes[len(sizes) // 2] / 1024, 3), "measured": True}


def gauges_of(minutes, now):
    day = [d.get("machine") or {} for ts, d in minutes if ts >= now - timedelta(hours=GAUGE_HOURS)]
    m = day[-1] if day else {}

    def ram(x):
        return 100 * (x.get("mem_used_gb_max") or 0) / (x.get("mem_total_gb") or 1)

    def cpu(x):
        return x.get("cpu_pct_avg") or 0

    def pair(f):
        return {"now": round(f(m), 1), "p95_24h": round(p95(f(x) for x in day) or 0, 1)}

    return {"ram_pct": pair(ram), "cpu_pct": pair(cpu), "ram_total_gb": m.get("mem_total_gb"),
            "cores": m.get("cores"), "disk_free_gb": m.get("disk_free_gb"), "disk_total_gb": m.get("disk_total_gb")}


def verdict_of(slots):
    return "go" if slots >= 2 else "go smaller" if slots == 1 else "wait"


def demand_of(running, latest, meta, gate):
    building = [s for s in latest.get("sessions") or [] if is_building(s)]
    promised = sum(o["slots"] for o in running)
    if gate is None:
        owned = {o["orchestrator"] for o in running}
        outside = [s for s in building if root_of(s.get("host_session"), meta) not in owned]
        return {"counted": "slots", "builds": promised + len(outside), "slots": promised,
                "outside_builds": len(outside), "orchestrations": running}, outside
    holders = {r.get("session") for r in gate["held"]}
    outside = [s for s in building if s.get("host_session") not in holders]
    held, waiting = len(gate["held"]), len(gate["waiting"])
    return {"counted": "tokens", "builds": held + waiting + len(outside), "slots": promised, "tokens_held": held,
            "tokens_waiting": waiting, "outside_builds": len(outside), "orchestrations": running}, outside


def assess(now, samples, orchestrations, meta, key, pickable, gate_dir=None):
    history = list(read_minutes(samples, now - timedelta(days=HISTORY_DAYS), now))
    k, levels = builds_at_once(history)
    latest = history[-1][1] if history else {}
    machine = latest.get("machine") or {}
    running = [o for o in running_orchestrations(orchestrations, meta, now) if o["key"] != key]
    keys = {o["orchestrator"]: o["key"] for o in running}
    gate = build_gate.snapshot(gate_dir, now) if gate_dir else None
    tokens = build_gate.tokens_for(k, gate["override"]) if gate is not None else None
    capacity = tokens["value"] if tokens else k["value"]
    demand, outside = demand_of(running, latest, meta, gate)
    slots = max(0, min(capacity - demand["builds"], pickable))
    idle = idle_gb(history)
    free_gb = (machine.get("mem_total_gb") or 0) - (machine.get("mem_used_gb_max") or 0)
    pool = max(0, min(POOL_CAP, pickable, math.floor((free_gb - RAM_MARGIN_GB) / idle["value"])))
    slots = min(slots, pool)
    pool = max(pool, slots)
    builder = builder_gb(history)
    used = machine.get("mem_used_gb_max") or 0
    projected = used + slots * builder["value"] + (pool - slots) * idle["value"]
    return {
        "key": key,
        "at": now.isoformat(),
        "latest_minute": history[-1][0].isoformat() if history else None,
        "builds_at_once": k,
        "tokens": tokens,
        "demand": demand,
        "idle_gb": idle,
        "builder_gb": builder,
        "free_gb": round(free_gb, 1),
        "gauges": gauges_of(history, now),
        "projected": {"ram_gb": round(projected, 2), "ram_total_gb": machine.get("mem_total_gb"),
                      "builds": demand["builds"] + slots, "builds_at_once": capacity},
        "levels": {str(c): {"minutes": n, "maxed": m} for c, (n, m) in sorted(levels.items())},
        "owners": owners_of(latest, meta, keys),
        "frees": frees_of(running, latest, meta, keys, gate, outside),
        "verdict": verdict_of(slots),
        "slots": slots,
        "pool": pool,
        "line": f"orchestrate {key} slots {slots} pool {pool}" if slots else None,
    }


def main():
    ap = argparse.ArgumentParser(description="Is there room on this machine for one more orchestration?")
    ap.add_argument("key", help="the Jira parent the new orchestration would work")
    ap.add_argument("--pickable", type=int, required=True, help="its sub-tasks a worker could take now")
    ap.add_argument("--no-save", action="store_true", help="skip the snapshot under ~/.claude/telemetry/headroom")
    a = ap.parse_args()
    import rollup
    now = datetime.now(timezone.utc)
    r = assess(now, SAMPLES, ORCHESTRATIONS, rollup.load_metadata(), a.key, a.pickable, build_gate.GATE)
    if not a.no_save:
        SNAPSHOTS.mkdir(parents=True, exist_ok=True)
        path = SNAPSHOTS / f"{a.key}-{now:%Y%m%dT%H%MZ}.json"
        r["snapshot"] = str(path)
        path.write_text(json.dumps(r, indent=1), encoding="utf-8")
    print(json.dumps(r, indent=1))


if __name__ == "__main__":
    main()
