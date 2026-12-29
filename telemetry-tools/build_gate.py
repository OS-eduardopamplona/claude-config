import argparse
import ctypes
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

HOME = Path.home() / ".claude"
GATE = HOME / "telemetry" / "build-gate"
SAMPLES = HOME / "telemetry" / "resources"
ORCHESTRATIONS = HOME / "orchestrations"
HISTORY_DAYS = 7
DEFAULT_TOKENS = 3
LEASE_HOURS = 3.0
POLL_S = 15.0
MEASURE_EVERY = timedelta(hours=1)
TUNE_WINDOW = timedelta(hours=24)
TUNE_MIN_MINUTES = 30
TUNE_ADD_BELOW = 0.05
TUNE_REMOVE_ABOVE = 0.10
TUNE_MIN_TOKENS = 1
TUNE_MAX_TOKENS = 8
MUTEX_TIMEOUT_S = 60
REPLACE_TRIES = 20
TOKEN_ENV = "BUILD_GATE_TOKEN"
SESSION_ENV = "CLAUDE_CODE_HOST_SESSION_ID"
EXIT_NOT_STARTED = 127
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
UNKNOWN_START = 0

if os.name == "nt":
    import msvcrt
    from ctypes import wintypes as wt

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = wt.HANDLE
    _k32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    _k32.GetExitCodeProcess.argtypes = (wt.HANDLE, ctypes.POINTER(wt.DWORD))
    _k32.GetProcessTimes.argtypes = (wt.HANDLE,) + (ctypes.POINTER(wt.FILETIME),) * 4
    _k32.CloseHandle.argtypes = (wt.HANDLE,)
else:
    import fcntl


def process_start(pid):
    if not pid:
        return None
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except PermissionError:
            return UNKNOWN_START
        except OSError:
            return None
        return UNKNOWN_START
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return UNKNOWN_START if ctypes.get_last_error() == ERROR_ACCESS_DENIED else None
    try:
        code = wt.DWORD()
        if not _k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != STILL_ACTIVE:
            return None
        times = [wt.FILETIME() for _ in range(4)]
        if not _k32.GetProcessTimes(h, *(ctypes.byref(t) for t in times)):
            return UNKNOWN_START
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        _k32.CloseHandle(h)


def alive(pid, start):
    now_start = process_start(pid)
    if now_start is None:
        return False
    return not start or now_start == UNKNOWN_START or now_start == start


def iso(t):
    return t.isoformat()


def parse(s):
    return datetime.fromisoformat(s)


def utcnow():
    return datetime.now(timezone.utc)


@contextmanager
def mutex(gate):
    gate.mkdir(parents=True, exist_ok=True)
    with open(gate / "mutex", "a+b") as fh:
        deadline = time.monotonic() + MUTEX_TIMEOUT_S
        while True:
            try:
                fh.seek(0)
                if os.name == "nt":
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"build gate mutex {gate / 'mutex'} held for {MUTEX_TIMEOUT_S}s")
                time.sleep(0.05)
        try:
            yield
        finally:
            fh.seek(0)
            if os.name == "nt":
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def read_json(path, empty):
    for attempt in range(REPLACE_TRIES):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return empty
        except ValueError:
            return empty
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(0.05)


def write_json(path, data):
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(0.05)


def load(gate):
    state = read_json(gate / "state.json", {})
    return {"held": state.get("held", []), "waiting": state.get("waiting", []), "served": state.get("served", {})}


def log(gate, events):
    if events:
        with open(gate / "events.jsonl", "a", encoding="utf-8") as fh:
            for e in events:
                fh.write(json.dumps(e) + "\n")


def events(gate):
    found = []
    try:
        with open(gate / "events.jsonl", encoding="utf-8") as fh:
            for line in fh:
                try:
                    found.append(json.loads(line))
                except ValueError:
                    continue
    except FileNotFoundError:
        pass
    return found


def event(name, r, at, **extra):
    return {"at": iso(at), "event": name, "id": r["id"], "session": r.get("session"), "owner": r.get("owner"),
            "label": r.get("label"), **extra}


def record(label, session=None, first=False, lease_h=LEASE_HOURS, owner=None):
    pid = os.getpid()
    return {"id": uuid.uuid4().hex, "session": session if session is not None else os.environ.get(SESSION_ENV),
            "owner": owner, "label": label, "cwd": os.getcwd(), "pid": pid, "pid_start": process_start(pid),
            "first": first, "lease_h": lease_h}


def session_records():
    import rollup
    return [str(rollup.LOCAL_APP_DATA / p) for p in rollup.SESSION_RECORDS]


def orchestrators(orchestrations):
    found = {}
    for f in Path(orchestrations).glob("*/STATE.md"):
        m = re.search(r"^Orchestrator:\s*(local_[\w-]+)", f.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            found[m.group(1)] = f.parent.name
    return found


def owner_of(session, orchestrations=ORCHESTRATIONS, patterns=None):
    if not session:
        return None
    keys = orchestrators(orchestrations)
    patterns = session_records() if patterns is None else patterns
    sid, root, seen = session, session, set()
    while sid and sid not in seen:
        if sid in keys:
            return keys[sid]
        seen.add(sid)
        root = sid
        found = [f for p in patterns for f in glob.glob(p.replace("local_*", sid))]
        r = read_json(Path(found[0]), {}) if found else {}
        sid = r.get("parentSessionId") or (r.get("spawnedFrom") or {}).get("sessionId")
    return root


def in_turn(waiting, served):
    firsts = sorted((r for r in waiting if r.get("first")), key=lambda r: (r["queued"], r["id"]))
    groups = {}
    for r in sorted((r for r in waiting if not r.get("first")), key=lambda r: (r["queued"], r["id"])):
        groups.setdefault(r.get("owner") or "", []).append(r)
    turns = sorted(groups, key=lambda g: (served.get(g, ""), groups[g][0]["queued"]))
    order = list(firsts)
    while any(groups.values()):
        order += [groups[g].pop(0) for g in turns if groups[g]]
    return order


def holds(r):
    return alive(r["pid"], r.get("pid_start")) or alive(r.get("child"), r.get("child_start"))


def prune(state, now):
    held, reclaimed = [], []
    for r in state["held"]:
        if not holds(r):
            reclaimed.append(event("reclaimed", r, now, reason="holder gone"))
        elif now - parse(r["acquired"]) > timedelta(hours=r.get("lease_h") or LEASE_HOURS):
            reclaimed.append(event("reclaimed", r, now, reason="lease"))
        else:
            held.append(r)
    waiting = in_turn([r for r in state["waiting"] if alive(r["pid"], r.get("pid_start"))], state["served"])
    return {"held": held, "waiting": waiting, "served": state["served"]}, reclaimed


def enter(gate, me, tokens, now):
    with mutex(gate):
        state, changes = prune(load(gate), now)
        if any(r["id"] == me["id"] for r in state["held"]):
            got = True
        else:
            mine = next((r for r in state["waiting"] if r["id"] == me["id"]), None)
            if mine is None:
                mine = {**me, "queued": iso(now)}
                state["waiting"] = in_turn(state["waiting"] + [mine], state["served"])
            free = tokens - len(state["held"])
            got = free > 0 and mine in state["waiting"][:free]
            if got:
                state["waiting"].remove(mine)
                state["held"].append({**mine, "acquired": iso(now)})
                state["served"][mine.get("owner") or ""] = iso(now)
                waited = (now - parse(mine["queued"])).total_seconds()
                changes.append(event("acquired", mine, now, waited_s=round(waited), tokens=tokens))
        write_json(gate / "state.json", state)
        log(gate, changes)
        return got


def set_child(gate, token, pid, start):
    with mutex(gate):
        state = load(gate)
        for r in state["held"]:
            if r["id"] == token:
                r["child"], r["child_start"] = pid, start
        write_json(gate / "state.json", state)


def leave(gate, token, now, exit_code=None):
    with mutex(gate):
        state = load(gate)
        mine = [r for r in state["held"] if r["id"] == token]
        state["held"] = [r for r in state["held"] if r["id"] != token]
        state["waiting"] = [r for r in state["waiting"] if r["id"] != token]
        write_json(gate / "state.json", state)
        log(gate, [event("released", r, now, held_s=round((now - parse(r["acquired"])).total_seconds()),
                         exit=exit_code) for r in mine])


def snapshot(gate, now):
    if not Path(gate).is_dir():
        return None
    with mutex(gate):
        state, _ = prune(load(gate), now)
        cfg = read_json(gate / "limit.json", {})
    return {"held": state["held"], "waiting": state["waiting"], "override": cfg.get("override"),
            "pinned": bool(cfg.get("pinned")), "tuned": cfg.get("tuned")}


def tokens_for(k, override):
    if override:
        return {"value": int(override), "source": "override", "k": k}
    return {"value": max(1, k["value"]), "source": "measured" if k["measured"] else "default", "k": k}


def measure_k(now):
    import headroom
    history = headroom.read_minutes(SAMPLES, now - timedelta(days=HISTORY_DAYS), now)
    return headroom.builds_at_once(history)[0]


def limit(gate, now, measure=None):
    cfg = read_json(gate / "limit.json", {})
    if cfg.get("override"):
        return tokens_for(cfg.get("k"), cfg["override"])
    k, at = cfg.get("k"), cfg.get("measured_at")
    if not k or not at or now - parse(at) >= MEASURE_EVERY:
        try:
            k = (measure or (lambda: measure_k(now)))()
        except Exception:
            k = {"value": DEFAULT_TOKENS, "measured": False}
        if not Path(gate).is_dir():
            return tokens_for(k, None)
        with mutex(gate):
            cfg = read_json(gate / "limit.json", {})
            cfg.update(k=k, measured_at=iso(now))
            write_json(gate / "limit.json", cfg)
    return tokens_for(k, cfg.get("override"))


def set_override(gate, tokens, pinned=False):
    with mutex(gate):
        cfg = read_json(gate / "limit.json", {})
        cfg["override"], cfg["pinned"] = tokens, pinned
        write_json(gate / "limit.json", cfg)


def tokens_in_use(evs, windows, held):
    if not windows:
        return []
    spans = {}
    for e in evs:
        if e["event"] == "acquired":
            spans[e["id"]] = [parse(e["at"]), None]
        elif e["event"] in ("released", "reclaimed") and e["id"] in spans and spans[e["id"]][1] is None:
            spans[e["id"]][1] = parse(e["at"])
    first, last = windows[0][0], windows[-1][1]
    spans = [(since, until) for token, (since, until) in spans.items()
             if since < last and (until is None and token in held or until is not None and until > first)]
    use = []
    for start, end in windows:
        seconds = sum(max(0.0, (min(end, until or end) - max(start, since)).total_seconds())
                      for since, until in spans)
        use.append(int(seconds / (end - start).total_seconds() + 0.5))
    return use


def tune(gate, now, samples=SAMPLES, measure=None):
    import headroom
    gate = Path(gate)
    with mutex(gate):
        state, reclaimed = prune(load(gate), now)
        write_json(gate / "state.json", state)
        log(gate, reclaimed)
    current = limit(gate, now, measure)["value"]
    decision = {"from": current, "to": current, "minutes": 0, "share": None, "at": iso(now)}
    if read_json(gate / "limit.json", {}).get("pinned"):
        decision["reason"] = "pinned"
    else:
        windows, maxed = [], []
        for ts, d in headroom.read_minutes(samples, now - TUNE_WINDOW, now):
            windows.append((ts - timedelta(seconds=d.get("interval_s") or 60), ts))
            maxed.append(headroom.is_maxed(d.get("machine") or {}))
        held = {r["id"] for r in state["held"]}
        full = [m for n, m in zip(tokens_in_use(events(gate), windows, held), maxed) if n == current]
        decision["minutes"] = len(full)
        if len(full) < TUNE_MIN_MINUTES:
            decision["reason"] = f"under {TUNE_MIN_MINUTES} minutes with all {current} tokens in use"
        else:
            share = sum(full) / len(full)
            decision["share"] = round(share, 3)
            if share < TUNE_ADD_BELOW and current < TUNE_MAX_TOKENS:
                decision["to"], decision["reason"] = current + 1, f"maxed under {TUNE_ADD_BELOW:.0%}"
            elif share > TUNE_REMOVE_ABOVE and current > TUNE_MIN_TOKENS:
                decision["to"], decision["reason"] = current - 1, f"maxed over {TUNE_REMOVE_ABOVE:.0%}"
            else:
                decision["reason"] = "held"
    with mutex(gate):
        cfg = read_json(gate / "limit.json", {})
        if decision["to"] != decision["from"]:
            cfg["override"] = decision["to"]
        cfg["tuned"] = decision
        write_json(gate / "limit.json", cfg)
        log(gate, [{"event": "tuned", **decision}])
    return decision


def say(text):
    print(f"build-gate: {text}", file=sys.stderr, flush=True)


def minutes(seconds):
    return f"{seconds / 60:.0f}m" if seconds >= 60 else f"{seconds:.0f}s"


def inside_token(gate, now):
    token = os.environ.get(TOKEN_ENV)
    if not token:
        return False
    s = snapshot(gate, now)
    return bool(s) and any(r["id"] == token for r in s["held"])


def spawn(argv, env):
    exe = shutil.which(argv[0]) or argv[0]
    try:
        return subprocess.Popen([exe, *argv[1:]], env=env)
    except OSError as e:
        say(f"cannot start {argv[0]}: {e}")
        return None


def resolve_owner(session):
    try:
        return owner_of(session)
    except Exception:
        return None


def run(argv, label, first, lease_h, gate, poll_s, owner=None):
    if inside_token(gate, utcnow()):
        say("inside a held token, no wait")
        p = spawn(argv, os.environ.copy())
        return p.wait() if p else EXIT_NOT_STARTED
    me = record(label or " ".join(argv)[:80], first=first, lease_h=lease_h)
    me["owner"] = owner or resolve_owner(me["session"])
    queued = time.monotonic()
    code = EXIT_NOT_STARTED
    try:
        announced = False
        while True:
            tokens = limit(gate, utcnow())
            if enter(gate, me, tokens["value"], utcnow()):
                break
            if not announced:
                s = snapshot(gate, utcnow())
                ahead = next((i for i, r in enumerate(s["waiting"]) if r["id"] == me["id"]), 0)
                say(f"waiting: {len(s['held'])} of {tokens['value']} tokens held ({tokens['source']}), {ahead} ahead")
                announced = True
            time.sleep(poll_s)
        took = time.monotonic()
        say(f"token taken after {minutes(took - queued)}")
        p = spawn(argv, {**os.environ, TOKEN_ENV: me["id"]})
        if p:
            set_child(gate, me["id"], p.pid, process_start(p.pid))
            code = p.wait()
    finally:
        leave(gate, me["id"], utcnow(), code)
    say(f"released after {minutes(time.monotonic() - took)}, exit {code}")
    return code


def status_lines(gate, now):
    s = snapshot(gate, now) or {"held": [], "waiting": [], "override": None}
    tokens = limit(gate, now)
    k = tokens.get("k") or {}
    lines = [f"tokens {tokens['value']} ({tokens['source']}{', pinned' if s.get('pinned') else ''}; "
             f"headroom k {k.get('value')}{'' if k.get('measured') else ', unmeasured'})"]
    if s.get("tuned"):
        t = s["tuned"]
        lines.append(f"last tune {t['at'][:16]}Z: {t['from']} -> {t['to']}, {t['reason']}")
    for r in s["held"]:
        age = (now - parse(r["acquired"])).total_seconds()
        lines.append(f"held {r.get('owner') or '-'} {r.get('session') or '-'} {minutes(age)} {r['label']!r}"
                     f" in {r.get('cwd')}")
    for i, r in enumerate(s["waiting"], 1):
        age = (now - parse(r["queued"])).total_seconds()
        lines.append(f"waiting {i} {r.get('owner') or '-'} {r.get('session') or '-'} {minutes(age)} {r['label']!r}"
                     f"{' first' if r.get('first') else ''}")
    day = [e["waited_s"] for e in events(gate) if e["event"] == "acquired" and parse(e["at"]) >= now - timedelta(days=1)]
    if day:
        day.sort()
        lines.append(f"last 24h: {len(day)} runs, waited p50 {minutes(day[len(day) // 2])}, "
                     f"p90 {minutes(day[int(0.9 * (len(day) - 1))])}, max {minutes(day[-1])}")
    return lines


def main():
    ap = argparse.ArgumentParser(description="Machine-wide gate for builds, test runs and sweeps.")
    ap.add_argument("--gate", type=Path, default=GATE, help=argparse.SUPPRESS)
    ap.add_argument("--samples", type=Path, default=SAMPLES, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="wait for a build token, run the command, release the token")
    r.add_argument("--label", help="what the command is, shown in status")
    r.add_argument("--first", action="store_true", help="go ahead of other waiters: a ready PR's reaction")
    r.add_argument("--owner", help="whose turn the run takes; default: the session's orchestration, else its root")
    r.add_argument("--lease", type=float, default=LEASE_HOURS, help="hours before a live holder's token is reclaimed")
    r.add_argument("--poll", type=float, default=POLL_S, help=argparse.SUPPRESS)
    r.add_argument("--gate", type=Path, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    r.add_argument("command", nargs=argparse.REMAINDER)
    st = sub.add_parser("status", help="tokens, holders and waiters")
    st.add_argument("--json", action="store_true")
    t = sub.add_parser("tokens", help="show the token count; set it (a number), clear it (auto), or tune it (tune)")
    t.add_argument("value", nargs="?")
    t.add_argument("--pin", action="store_true", help="with a number: tune leaves the count alone until auto")
    a = ap.parse_args()
    if a.cmd == "run":
        argv = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not argv:
            ap.error("run needs a command after --")
        sys.exit(run(argv, a.label, a.first, a.lease, a.gate, a.poll, a.owner))
    if a.cmd == "status":
        now = utcnow()
        if a.json:
            s = snapshot(a.gate, now) or {"held": [], "waiting": [], "override": None, "pinned": False, "tuned": None}
            print(json.dumps({"tokens": limit(a.gate, now), **s}, indent=1))
        else:
            print("\n".join(status_lines(a.gate, now)))
        return
    if a.value == "tune":
        print(json.dumps(tune(a.gate, utcnow(), a.samples)))
        return
    if a.value is not None:
        auto = a.value == "auto"
        set_override(a.gate, None if auto else max(1, int(a.value)), pinned=a.pin and not auto)
    print(json.dumps(limit(a.gate, utcnow())))


if __name__ == "__main__":
    main()
