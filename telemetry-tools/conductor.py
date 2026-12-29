import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import headroom  # noqa: E402

HOME = Path.home() / ".claude"
ORCHESTRATIONS = HOME / "orchestrations"
STATE = ORCHESTRATIONS / "_conductor"
GATE = HOME / "telemetry" / "build-gate"
ENDED = {"done", "dropped", "skipped", "discarded"}
DEFAULT_TICK_MIN = 30
STALLED_TICKS = 2
PRESSURE_MIN_MINUTES = 30
PAUSE_SHARE = 0.20
OPEN_SHARE = 0.05
SAMPLER_STALE_MIN = 10
DIGEST_HOUR = 8


def parse_time(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def ticket_rows(text):
    section = text.split("\n## Tickets", 1)[1].split("\n## ", 1)[0] if "\n## Tickets" in text else ""
    rows = []
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] not in ("Ticket", "") and not set(cells[0]) <= set("-:"):
            rows.append({"ticket": cells[0], "status": cells[1], "notes": cells[-1]})
    return rows


def read_orchestration(f):
    text = f.read_text(encoding="utf-8", errors="replace")
    cap = re.search(r"^Capacity:\s*(\d+)\s+slots?\b[^,\n]*,\s*pool\s+(\d+)", text, re.M)
    orch = re.search(r"^Orchestrator:\s*(local_[\w-]+)", text, re.M)
    if not cap or not orch:
        return None
    tick = re.search(r"^Tick cron:.*?every\s+(\d+)\s*min.*?last tick\s+(\d{4}-\d\d-\d\dT[\d:]+Z?)", text, re.M)
    rows = ticket_rows(text)
    return {"key": f.parent.name, "orchestrator": orch.group(1), "slots": int(cap.group(1)),
            "pool": int(cap.group(2)), "tick_min": int(tick.group(1)) if tick else DEFAULT_TICK_MIN,
            "last_tick": parse_time(tick.group(2)) if tick else None, "rows": rows,
            "open": any(r["status"] not in ENDED for r in rows)}


def classify(orchestrations, meta, now):
    live, gone = [], []
    for f in sorted(Path(orchestrations).glob("*/STATE.md")):
        o = read_orchestration(f)
        if not o or not o["open"]:
            continue
        s = meta.get(o["orchestrator"])
        if not s or s.get("isArchived"):
            gone.append(o["key"])
            continue
        o["stalled"] = o["last_tick"] is None or now - o["last_tick"] > timedelta(minutes=STALLED_TICKS * o["tick_min"])
        live.append(o)
    return live, gone


def resume_message(o):
    return {"session_id": o["orchestrator"],
            "message": f"Resume the {o['key']} orchestration: run the orchestrate skill's Resume, then a tick."}


def read_json(path, empty):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def park(state_dir, key, pool, now):
    queue = read_json(Path(state_dir) / "queue.json", [])
    if all(q["key"] != key for q in queue):
        queue.append({"key": key, "pool": pool, "parked_at": now.isoformat()})
        write_json(Path(state_dir) / "queue.json", queue)


def pressure(samples, now, previous):
    hour = [d.get("machine") or {} for _, d in headroom.read_minutes(samples, now - timedelta(minutes=60), now)]
    share = sum(headroom.is_maxed(m) for m in hour) / len(hour) if hour else None
    claims = previous
    if len(hour) >= PRESSURE_MIN_MINUTES:
        claims = "paused" if share >= PAUSE_SHARE else "open" if share <= OPEN_SHARE else previous
    return {"minutes": len(hour), "maxed_share": round(share, 3) if share is not None else None}, claims


def sampler_stale(samples, now):
    recent = list(headroom.read_minutes(samples, now - timedelta(minutes=SAMPLER_STALE_MIN), now))
    return not recent


def unpark_message(key, slots):
    return f"Conductor: {key} may run {slots} slot{'s' if slots != 1 else ''} now (directives.json). Run a tick."


def unpark(queue, live, claims, now, orchestrations, meta, samples, gate_dir):
    if claims == "paused":
        return None, None
    by_key = {o["key"]: o for o in live}
    for q in queue:
        o = by_key.get(q["key"])
        if not o:
            continue
        r = headroom.assess(now, samples, orchestrations, meta, q["key"], q["pool"], gate_dir)
        if r["slots"] >= 1:
            return {"key": q["key"], "slots": r["slots"]}, {"session_id": o["orchestrator"],
                                                            "message": unpark_message(q["key"], r["slots"])}
        return None, None
    return None, None


def digest_of(live, state, now, tz):
    local = now.astimezone(tz) if tz else now.astimezone()
    due = local.hour >= DIGEST_HOUR and state.get("last_digest") != local.date().isoformat()
    orchestrations = []
    for o in live:
        counts = {}
        for r in o["rows"]:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        orchestrations.append({"key": o["key"], "by_status": counts, "waiting_eduardo": [
            {"ticket": r["ticket"], "notes": r["notes"][:160]} for r in o["rows"] if r["status"] == "waiting-eduardo"]})
    return {"due": due, "orchestrations": orchestrations}, local.date().isoformat()


def decide(now, orchestrations, meta, samples, gate_dir, state_dir, tz=None):
    state_dir = Path(state_dir)
    state = read_json(state_dir / "state.json", {})
    queue = read_json(state_dir / "queue.json", [])
    live, gone = classify(orchestrations, meta, now)
    messages = [resume_message(o) for o in live if o["stalled"]]
    load, claims = pressure(samples, now, state.get("claims", "open"))
    unparked, message = unpark(queue, live, claims, now, orchestrations, meta, samples, gate_dir)
    if message:
        messages.append(message)
    digest, today = digest_of(live, state, now, tz)
    return {
        "at": now.isoformat(),
        "live": [{"key": o["key"], "orchestrator": o["orchestrator"], "slots": o["slots"], "pool": o["pool"],
                  "last_tick": o["last_tick"].isoformat() if o["last_tick"] else None, "stalled": o["stalled"]}
                 for o in live],
        "gone": gone,
        "load": load,
        "claims": claims,
        "unpark": unparked,
        "queue": [q for q in queue if not unparked or q["key"] != unparked["key"]],
        "sampler_stale": sampler_stale(samples, now),
        "digest": digest,
        "today": today,
        "messages": messages,
    }


def apply(plan, state_dir, gate=None, samples=headroom.SAMPLES):
    state_dir = Path(state_dir)
    directives = read_json(state_dir / "directives.json", {})
    for o in plan["live"]:
        d = directives.setdefault(o["key"], {"slots": None})
        if d.get("claims") != plan["claims"]:
            d.update(claims=plan["claims"], at=plan["at"])
    if plan["unpark"]:
        d = directives.setdefault(plan["unpark"]["key"], {})
        d.update(slots=plan["unpark"]["slots"], claims=plan["claims"], at=plan["at"])
    write_json(state_dir / "directives.json", directives)
    write_json(state_dir / "queue.json", plan["queue"])
    state = read_json(state_dir / "state.json", {})
    state.update(claims=plan["claims"], last_run=plan["at"])
    if plan["digest"]["due"]:
        state["last_digest"] = plan["today"]
    write_json(state_dir / "state.json", state)
    if gate:
        import build_gate
        plan["tokens"] = build_gate.tune(Path(gate), parse_time(plan["at"]), samples=samples)


def main():
    ap = argparse.ArgumentParser(description="Steer every running orchestration from the machine's load.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan", help="print what this run would do, change nothing")
    sub.add_parser("run", help="decide, record directives, queue and state, print the plan")
    p = sub.add_parser("park", help="queue an orchestration Start sized to 0 slots")
    p.add_argument("key")
    p.add_argument("--pool", type=int, required=True)
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    if a.cmd == "park":
        park(STATE, a.key, a.pool, now)
        print(json.dumps(read_json(STATE / "queue.json", []), indent=1))
        return
    import rollup
    plan = decide(now, ORCHESTRATIONS, rollup.load_metadata(), headroom.SAMPLES, GATE if GATE.is_dir() else None, STATE)
    if a.cmd == "run":
        apply(plan, STATE, GATE if GATE.is_dir() else None)
    print(json.dumps(plan, indent=1))


if __name__ == "__main__":
    main()
