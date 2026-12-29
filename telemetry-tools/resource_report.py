import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import rollup  # noqa: E402

HOME = Path.home() / ".claude"
SAMPLES = HOME / "telemetry" / "resources"
DAILY = SAMPLES / "daily"
REPORT = SAMPLES / "report"
STATE = REPORT / "state.json"
TEMPLATE = Path(__file__).with_name("resource_report.html")
CUSTOMER_NAMES = HOME / "customer-names.txt"
CPU_MAXED_PCT = 85.0
MEM_MAXED_PCT = 95.0
DISK_MAXED_IDLE_PCT = 10.0
BUSY_CORE_SHARE = 0.5
LEFTOVER_MIN = 30
SATURATION_SHARE = 0.5
SATURATION_MIN_MINUTES = 10
DEFENDER_SUGGEST_PCT = 10.0
DEFENDER_SUGGEST_DAYS = 5
TREND_DAYS = 7


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def local_tz():
    return datetime.now().astimezone().tzinfo


def lines_for(day):
    tz = local_tz()
    for offset in (-1, 0, 1):
        f = SAMPLES / f"samples-{day + timedelta(days=offset)}.jsonl"
        if not f.is_file():
            continue
        with open(f, encoding="utf-8") as fh:
            for raw in fh:
                try:
                    d = json.loads(raw)
                    ts = parse_ts(d["ts"]).astimezone(tz)
                except (ValueError, KeyError):
                    continue
                if ts.date() == day:
                    yield ts, d


def session_index():
    meta = rollup.load_metadata()
    by_cli = {}
    for sid, s in meta.items():
        for key in ("cliSessionId", "lastAssistantCliSessionId"):
            if s.get(key):
                by_cli[s[key].lower()] = sid
    return meta, by_cli


def describe(sid, cwd, meta):
    s = meta.get(sid) or {}
    path = s.get("worktreePath") or s.get("cwd") or s.get("originCwd") or cwd
    return {
        "title": s.get("title"),
        "ticket": rollup.ticket_of(s, {}, None) if s else None,
        "repo": rollup.repo_of(path) if path else "unknown",
    }


def maxed_flags(m, disk_known):
    cpu = (m.get("cpu_pct_avg") or 0) >= CPU_MAXED_PCT
    mem = (m.get("mem_used_gb_max") or 0) >= MEM_MAXED_PCT / 100 * (m.get("mem_total_gb") or 1e9)
    idle = m.get("disk_idle_pct_avg")
    disk = disk_known and idle is not None and idle < DISK_MAXED_IDLE_PCT
    return cpu, mem, disk


def machine_cpu_s(d):
    m = d["machine"]
    if m.get("cpu_s") is not None:
        return m["cpu_s"]
    return (m.get("cpu_pct_avg") or 0) / 100 * (m.get("cores") or 0) * (d.get("interval_s") or 60)


def accounted_cpu_s(d):
    m = d["machine"]
    if m.get("accounted_cpu_s") is not None:
        return m["accounted_cpu_s"]
    return (sum(s.get("cpu_s") or 0 for s in d.get("sessions") or [])
            + (d.get("app") or {}).get("cpu_s", 0) + (d.get("unattributed") or {}).get("cpu_s", 0))


def summarize_day(day, meta, by_cli):
    hours = [{"cpu_s": 0.0, "minutes": 0, "categories": Counter(), "uncategorized_s": 0.0,
              "maxed": Counter(), "commit_gb_max": 0.0, "mem_gb_max": 0.0, "busy_max": 0} for _ in range(24)]
    totals = Counter()
    maxed = Counter()
    cat_cpu = Counter()
    cat_peak = Counter()
    spawn_images = Counter()
    sessions = {}
    concurrency = defaultdict(Counter)
    leftovers = {}
    pages, queue, idle_min = [], [], None
    peak = {"mem_gb": 0.0, "commit_gb": 0.0, "commit_limit_gb": 0.0, "mem_total_gb": 0.0, "pagefile_pct": 0.0}
    cores = 0
    first = last = None
    for ts, d in lines_for(day):
        m = d["machine"]
        interval = d.get("interval_s") or 60
        categorized = "categories" in d
        disk_known = m.get("disk_idle_pct_avg") is not None
        cores = m.get("cores") or cores
        first, last = first or ts, ts
        mcpu, acpu = machine_cpu_s(d), accounted_cpu_s(d)
        totals["minutes"] += 1
        totals["machine_cpu_s"] += mcpu
        totals["accounted_cpu_s"] += acpu
        totals["sampler_cpu_s"] += m.get("sampler_cpu_s") or 0
        if categorized:
            totals["categorized_minutes"] += 1
            totals["categorized_machine_cpu_s"] += mcpu
            totals["categorized_accounted_cpu_s"] += acpu
        if disk_known:
            totals["disk_minutes"] += 1
            pages.append(m.get("pages_per_s_avg") or 0)
            queue.append(m.get("disk_queue_avg") or 0)
            v = m.get("disk_idle_pct_min")
            idle_min = v if idle_min is None or (v is not None and v < idle_min) else idle_min
        cpu, mem, disk = maxed_flags(m, disk_known)
        flags = {"cpu": cpu, "memory": mem, "disk": disk}
        any_maxed = cpu or mem or disk
        for k, v in flags.items():
            maxed[k] += v
        maxed["any"] += any_maxed
        peak["mem_gb"] = max(peak["mem_gb"], m.get("mem_used_gb_max") or 0)
        peak["commit_gb"] = max(peak["commit_gb"], m.get("commit_gb_max") or 0)
        peak["commit_limit_gb"] = max(peak["commit_limit_gb"], m.get("commit_limit_gb") or 0)
        peak["mem_total_gb"] = max(peak["mem_total_gb"], m.get("mem_total_gb") or 0)
        peak["pagefile_pct"] = max(peak["pagefile_pct"], m.get("pagefile_pct_max") or 0)
        h = hours[ts.hour]
        h["minutes"] += 1
        h["cpu_s"] += mcpu
        h["commit_gb_max"] = max(h["commit_gb_max"], m.get("commit_gb_max") or 0)
        h["mem_gb_max"] = max(h["mem_gb_max"], m.get("mem_used_gb_max") or 0)
        for k, v in flags.items():
            h["maxed"][k] += v
        h["maxed"]["any"] += any_maxed
        if categorized:
            for cat, c in d["categories"].items():
                cat_cpu[cat] += c.get("cpu_s") or 0
                cat_peak[cat] = max(cat_peak[cat], c.get("private_mb_max") or 0)
                h["categories"][cat] += c.get("cpu_s") or 0
            for exe, n in d.get("spawns") or []:
                spawn_images[exe] += n
            totals["spawns"] += m.get("spawns") or 0
        else:
            h["uncategorized_s"] += mcpu
        busy = 0
        for s in d.get("sessions") or []:
            sid = s.get("host_session") or by_cli.get((s.get("cli_session") or "").lower()) or f"cli:{s.get('cli_session') or s.get('cli_pid')}"
            r = sessions.get(sid)
            if r is None:
                r = sessions[sid] = {"session": sid, "cwd": s.get("cwd"), "cpu_s": 0.0, "private_gb_max": 0.0,
                                     "busy_minutes": 0, "minutes": 0, "categories": Counter()}
            r["cpu_s"] += s.get("cpu_s") or 0
            r["private_gb_max"] = max(r["private_gb_max"], (s.get("private_mb_max") or 0) / 1024)
            r["minutes"] += 1
            for cat, v in (s.get("categories") or {}).items():
                r["categories"][cat] += v
            if (s.get("cpu_s") or 0) >= BUSY_CORE_SHARE * interval:
                busy += 1
                r["busy_minutes"] += 1
        h["busy_max"] = max(h["busy_max"], busy)
        c = concurrency[busy]
        c["minutes"] += 1
        c["any"] += any_maxed
        for k, v in flags.items():
            c[k] += v
        for lo in d.get("leftovers") or []:
            ended = lo.get("ended")
            if not ended or ts - parse_ts(ended) < timedelta(minutes=LEFTOVER_MIN):
                continue
            sid = lo.get("host_session") or f"cli:{lo.get('cli_session') or lo.get('cli_pid')}"
            r = leftovers.get(sid)
            if r is None:
                r = leftovers[sid] = {"session": sid, "cwd": lo.get("cwd"), "ended": ended, "minutes": 0,
                                      "cpu_s": 0.0, "private_gb_max": 0.0, "images": Counter()}
            r["minutes"] += 1
            r["cpu_s"] += lo.get("cpu_s") or 0
            r["private_gb_max"] = max(r["private_gb_max"], (lo.get("private_mb_max") or 0) / 1024)
            for exe, n in lo.get("images") or []:
                r["images"][exe] = max(r["images"][exe], n)
    if not totals["minutes"]:
        return None
    for r in list(sessions.values()) + list(leftovers.values()):
        r.update(describe(r["session"], r["cwd"], meta))
        r["cpu_h"] = round(r.pop("cpu_s") / 3600, 3)
        r["private_gb_max"] = round(r["private_gb_max"], 2)
    for r in sessions.values():
        r["categories"] = {c: round(v / 3600, 3) for c, v in r["categories"].most_common(4)}
    for r in leftovers.values():
        r["images"] = r["images"].most_common()
    cm = totals["categorized_machine_cpu_s"]
    return {
        "date": day.isoformat(),
        "complete": day < datetime.now().astimezone().date(),
        "first": first.isoformat(timespec="minutes"),
        "last": last.isoformat(timespec="minutes"),
        "cores": cores,
        "minutes": totals["minutes"],
        "categorized_minutes": totals["categorized_minutes"],
        "disk_minutes": totals["disk_minutes"],
        "machine_cpu_h": round(totals["machine_cpu_s"] / 3600, 2),
        "categorized_machine_cpu_h": round(cm / 3600, 2),
        "accounted_cpu_h": round(totals["accounted_cpu_s"] / 3600, 2),
        "coverage_pct": round(100 * totals["accounted_cpu_s"] / totals["machine_cpu_s"], 1) if totals["machine_cpu_s"] else None,
        "categorized_coverage_pct": round(100 * totals["categorized_accounted_cpu_s"] / cm, 1) if cm else None,
        "sampler_cpu_h": round(totals["sampler_cpu_s"] / 3600, 3),
        "maxed": dict(maxed),
        "peak": {k: round(v, 2) for k, v in peak.items()},
        "pages_per_s_avg": round(sum(pages) / len(pages)) if pages else None,
        "disk_queue_avg": round(sum(queue) / len(queue), 2) if queue else None,
        "disk_idle_pct_min": idle_min,
        "categories": {c: {"cpu_h": round(v / 3600, 3), "share_pct": round(100 * v / cm, 1) if cm else None,
                           "private_gb_max": round(cat_peak[c] / 1024, 2)}
                       for c, v in cat_cpu.most_common()},
        "spawns": totals["spawns"],
        "spawns_per_min": round(totals["spawns"] / totals["categorized_minutes"], 1) if totals["categorized_minutes"] else None,
        "spawn_images": spawn_images.most_common(10),
        "sessions": sorted(sessions.values(), key=lambda r: -r["cpu_h"]),
        "concurrency": {str(k): dict(v) for k, v in sorted(concurrency.items())},
        "leftovers": sorted(leftovers.values(), key=lambda r: -r["private_gb_max"]),
        "hours": [{"hour": i, "minutes": h["minutes"], "cores_avg": round(h["cpu_s"] / (h["minutes"] * 60), 2) if h["minutes"] else None,
                   "categories": {c: round(v / (h["minutes"] * 60), 3) for c, v in h["categories"].items()} if h["minutes"] else {},
                   "uncategorized": round(h["uncategorized_s"] / (h["minutes"] * 60), 2) if h["minutes"] else 0,
                   "maxed": dict(h["maxed"]), "commit_gb_max": round(h["commit_gb_max"], 1), "mem_gb_max": round(h["mem_gb_max"], 1),
                   "busy_max": h["busy_max"]} for i, h in enumerate(hours)],
    }


def sample_days():
    today = datetime.now().astimezone().date()
    days = set()
    for f in SAMPLES.glob("samples-*.jsonl"):
        d = date.fromisoformat(f.stem[len("samples-"):])
        days.update(x for x in (d - timedelta(days=1), d, d + timedelta(days=1)) if x <= today)
    return days


def refresh_daily():
    DAILY.mkdir(parents=True, exist_ok=True)
    meta, by_cli = session_index()
    out = {}
    for day in sorted(sample_days()):
        f = DAILY / f"{day}.json"
        cached = None
        if f.is_file():
            try:
                cached = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                cached = None
        if cached and cached.get("complete"):
            out[day] = cached
            continue
        summary = summarize_day(day, meta, by_cli)
        if summary is None:
            continue
        f.write_text(json.dumps(summary, separators=(",", ":")), encoding="utf-8")
        out[day] = summary
    for f in DAILY.glob("*.json"):
        day = date.fromisoformat(f.stem)
        if day not in out:
            try:
                out[day] = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                pass
    return out


def merge_sessions(days, key):
    rows = {}
    for d in days:
        for s in d["sessions"]:
            k = s.get(key) or ("unmapped" if key == "ticket" else s["session"])
            r = rows.setdefault(k, {"title": s.get("title"), "ticket": s.get("ticket"), "repo": s.get("repo"),
                                    "cpu_h": 0.0, "private_gb_max": 0.0, "busy_minutes": 0, "sessions": set(), key: k})
            r["cpu_h"] += s["cpu_h"]
            r["private_gb_max"] = max(r["private_gb_max"], s["private_gb_max"])
            r["busy_minutes"] += s["busy_minutes"]
            r["sessions"].add(s["session"])
    out = []
    for r in rows.values():
        r["sessions"] = len(r["sessions"])
        r["cpu_h"] = round(r["cpu_h"], 2)
        out.append(r)
    return sorted(out, key=lambda r: -r["cpu_h"])


def build_report(daily, since, through):
    window = [daily[d] for d in sorted(daily) if since <= d <= through]
    trend_days = [daily[d] for d in sorted(daily) if through - timedelta(days=TREND_DAYS - 1) <= d <= through]
    minutes = sum(d["minutes"] for d in window)
    maxed = Counter()
    for d in window:
        maxed.update(d["maxed"])
    cat = defaultdict(lambda: {"cpu_h": 0.0, "private_gb_max": 0.0})
    cat_machine = 0.0
    for d in window:
        cat_machine += d.get("categorized_machine_cpu_h") or 0
        for c, v in d["categories"].items():
            cat[c]["cpu_h"] += v["cpu_h"]
            cat[c]["private_gb_max"] = max(cat[c]["private_gb_max"], v["private_gb_max"])
    categories = sorted(({"category": c, "cpu_h": round(v["cpu_h"], 2), "share_pct": round(100 * v["cpu_h"] / cat_machine, 1) if cat_machine else None,
                          "private_gb_max": v["private_gb_max"]} for c, v in cat.items()), key=lambda r: -r["cpu_h"])
    conc = defaultdict(Counter)
    for d in trend_days:
        for k, v in d["concurrency"].items():
            conc[int(k)].update(v)
    concurrency = [{"busy": k, "minutes": v["minutes"], "maxed_pct": round(100 * v["any"] / v["minutes"], 1),
                    "cpu_pct": round(100 * v.get("cpu", 0) / v["minutes"], 1), "memory_pct": round(100 * v.get("memory", 0) / v["minutes"], 1),
                    "disk_pct": round(100 * v.get("disk", 0) / v["minutes"], 1)} for k, v in sorted(conc.items())]
    saturation = next((r["busy"] for r in concurrency
                       if r["minutes"] >= SATURATION_MIN_MINUTES and r["maxed_pct"] >= 100 * SATURATION_SHARE), None)
    defender = [{"date": d["date"], "share_pct": (d["categories"].get("defender") or {}).get("share_pct")}
                for d in trend_days if d["categorized_minutes"]]
    over = [x for x in defender if (x["share_pct"] or 0) > DEFENDER_SUGGEST_PCT]
    leftovers = sorted((lo for d in window for lo in d["leftovers"]), key=lambda r: -r["private_gb_max"])
    spawn_images = Counter()
    for d in window:
        for exe, n in d["spawn_images"]:
            spawn_images[exe] += n
    spawn_minutes = sum(d["categorized_minutes"] for d in window)
    peak_commit = max((d["peak"]["commit_gb"] for d in window), default=0)
    ram = max((d["peak"]["mem_total_gb"] for d in window), default=0)
    notes = []
    for d in window:
        expected = 1440 if d["complete"] else None
        if expected and d["minutes"] < expected * 0.95:
            notes.append(f"{d['date']}: sampled {d['minutes']} of {expected} minutes (PC asleep, off, or the receiver was down).")
        if d["categorized_minutes"] < d["minutes"]:
            notes.append(f"{d['date']}: {d['minutes'] - d['categorized_minutes']} minutes come from the old sampler, which saw about half the CPU "
                         "and recorded no categories, disk or leftovers.")
    return {
        "generated": datetime.now().astimezone().isoformat(timespec="minutes"),
        "window": {"since": since.isoformat(), "through": through.isoformat(), "days": [d["date"] for d in window]},
        "thresholds": {"cpu_pct": CPU_MAXED_PCT, "mem_pct": MEM_MAXED_PCT, "disk_idle_pct": DISK_MAXED_IDLE_PCT, "busy_core_share": BUSY_CORE_SHARE,
                       "leftover_min": LEFTOVER_MIN, "defender_pct": DEFENDER_SUGGEST_PCT},
        "cores": max((d["cores"] for d in window), default=0),
        "ram_gb": ram,
        "minutes": minutes,
        "maxed": {k: maxed.get(k, 0) for k in ("any", "cpu", "memory", "disk")},
        "machine_cpu_h": round(sum(d["machine_cpu_h"] for d in window), 1),
        "coverage_pct": round(100 * sum(d["accounted_cpu_h"] for d in window) / max(1e-9, sum(d["machine_cpu_h"] for d in window)), 1) if window else None,
        "peak_commit_gb": peak_commit,
        "peak_mem_gb": max((d["peak"]["mem_gb"] for d in window), default=0),
        "pages_per_s_avg": round(sum((d["pages_per_s_avg"] or 0) * d["disk_minutes"] for d in window) / max(1, sum(d["disk_minutes"] for d in window))) if any(d["disk_minutes"] for d in window) else None,
        "categories": categories,
        "tickets": merge_sessions(window, "ticket")[:10],
        "repos": merge_sessions(window, "repo")[:8],
        "sessions": merge_sessions(window, "session")[:10],
        "concurrency": concurrency,
        "saturation_busy_sessions": saturation,
        "leftovers": leftovers[:15],
        "spawns_per_min": round(sum(d["spawns"] for d in window) / spawn_minutes, 1) if spawn_minutes else None,
        "spawn_images": spawn_images.most_common(10),
        "defender": {"days": defender, "over_days": len(over),
                     "suggest_dev_drive": len(defender) >= DEFENDER_SUGGEST_DAYS and len(over) == len(defender)},
        "hours": [{"date": d["date"], **h} for d in window for h in d["hours"] if h["minutes"]],
        "trend": [{"date": d["date"], "minutes": d["minutes"], "machine_cpu_h": d["machine_cpu_h"], "coverage_pct": d["coverage_pct"],
                   "maxed": d["maxed"], "peak_commit_gb": d["peak"]["commit_gb"], "ram_gb": d["peak"]["mem_total_gb"],
                   "busy_max": max((h["busy_max"] for h in d["hours"]), default=0),
                   "defender_pct": (d["categories"].get("defender") or {}).get("share_pct"),
                   "categorized": d["categorized_minutes"] == d["minutes"]} for d in trend_days],
        "notes": notes,
    }


def pct(n, d):
    return f"{100 * n / d:.0f}%" if d else "n/a"


def digest(r):
    out = [f"# Machine load {r['window']['since']} to {r['window']['through']}",
           f"Sampled {r['minutes']} min on {len(r['window']['days'])} day(s); {r['cores']} cores, {r['ram_gb']:.0f} GB RAM; "
           f"sampler saw {r['coverage_pct']}% of machine CPU.",
           f"Maxed out {r['maxed']['any']} min ({pct(r['maxed']['any'], r['minutes'])}): CPU>={CPU_MAXED_PCT:.0f}% {r['maxed']['cpu']} min, "
           f"RAM>={MEM_MAXED_PCT:.0f}% {r['maxed']['memory']} min, disk idle<{DISK_MAXED_IDLE_PCT:.0f}% {r['maxed']['disk']} min.",
           f"Peak RAM used {r['peak_mem_gb']} GB; peak commit {r['peak_commit_gb']} GB; paging avg {r['pages_per_s_avg']} pages/s.",
           f"Machine CPU {r['machine_cpu_h']} core-hours.", "", "## CPU by category (categorized minutes only)"]
    out += [f"- {c['category']}: {c['cpu_h']} h ({c['share_pct']}%), peak private {c['private_gb_max']} GB" for c in r["categories"]]
    out += ["", f"## Busy sessions vs maxed minutes (last {TREND_DAYS} days; busy = >= {BUSY_CORE_SHARE} core)"]
    out += [f"- {c['busy']} busy: {c['minutes']} min, maxed {c['maxed_pct']}% (cpu {c['cpu_pct']}%, mem {c['memory_pct']}%, disk {c['disk_pct']}%)"
            for c in r["concurrency"]]
    out.append(f"Saturation point (first count with >= {SATURATION_MIN_MINUTES} min and >= {SATURATION_SHARE:.0%} maxed): "
               f"{r['saturation_busy_sessions'] if r['saturation_busy_sessions'] is not None else 'not reached'}")
    out += ["", "## Top tickets by CPU"]
    out += [f"- {t['ticket']}: {t['cpu_h']} h, {t['sessions']} session(s), peak {t['private_gb_max']} GB, busy {t['busy_minutes']} min" for t in r["tickets"]]
    out += ["", "## Top repos"]
    out += [f"- {t['repo']}: {t['cpu_h']} h, peak {t['private_gb_max']} GB" for t in r["repos"]]
    out += ["", "## Top sessions"]
    out += [f"- {s['title'] or s['session']} [{s['ticket'] or '-'} / {s['repo']}]: {s['cpu_h']} h, peak {s['private_gb_max']} GB" for s in r["sessions"]]
    out += ["", f"## Leftovers (>= {LEFTOVER_MIN} min after their session ended)"]
    out += [f"- {lo['title'] or lo['session']} ended {lo['ended']}: {lo['minutes']} min, {lo['cpu_h']} h CPU, peak {lo['private_gb_max']} GB, "
            f"{', '.join(f'{e} x{n}' for e, n in lo['images'][:5])}" for lo in r["leftovers"]] or ["- none"]
    out += ["", f"## Process starts: {r['spawns_per_min']} per minute seen; top: "
            + ", ".join(f"{e} {n}" for e, n in r["spawn_images"][:8])]
    d = r["defender"]
    out += ["", f"## Defender share by day: " + ", ".join(f"{x['date']} {x['share_pct']}%" for x in d["days"])
            + f"; suggest Dev Drive: {d['suggest_dev_drive']}"]
    out += ["", "## 7-day trend"]
    out += [f"- {t['date']}: {t['machine_cpu_h']} core-h, maxed {t['maxed'].get('any', 0)} min (cpu {t['maxed'].get('cpu', 0)}, "
            f"mem {t['maxed'].get('memory', 0)}, disk {t['maxed'].get('disk', 0)}), peak commit {t['peak_commit_gb']} GB, "
            f"busy max {t['busy_max']}, defender {t['defender_pct']}%" for t in r["trend"]]
    if r["notes"]:
        out += ["", "## Data notes"] + [f"- {n}" for n in r["notes"]]
    return "\n".join(out)


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cmd_build(a):
    today = datetime.now().astimezone().date()
    yesterday = today - timedelta(days=1)
    state = load_state()
    through = date.fromisoformat(a.through) if a.through else yesterday
    if a.since:
        since = date.fromisoformat(a.since)
    elif state.get("through"):
        since = date.fromisoformat(state["through"]) + timedelta(days=1)
    else:
        since = yesterday
    since = min(since, through)
    daily = refresh_daily()
    report = build_report(daily, since, through)
    REPORT.mkdir(parents=True, exist_ok=True)
    (REPORT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(digest(report))


def redact(text):
    try:
        lines = CUSTOMER_NAMES.read_text(encoding="utf-8").splitlines()
    except OSError:
        return text
    for name in (line.split("#", 1)[0].strip() for line in lines):
        if name:
            text = re.sub(re.escape(name) + r"\w*", "the customer app", text, flags=re.I)
    return text


def cmd_render(a):
    report = json.loads((REPORT / "report.json").read_text(encoding="utf-8"))
    findings_file = REPORT / "findings.json"
    findings = json.loads(findings_file.read_text(encoding="utf-8")) if findings_file.is_file() else {}
    if findings.get("window") and findings["window"] != report["window"]["through"]:
        findings = {}
    payload = json.dumps({"report": report, "findings": findings}, separators=(",", ":")).replace("</", "<\\/")
    payload = redact(payload)
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/null", payload)
    out = REPORT / "index.html"
    out.write_text(html, encoding="utf-8")
    print(out)


def cmd_mark(a):
    report = json.loads((REPORT / "report.json").read_text(encoding="utf-8"))
    today = datetime.now().astimezone().date()
    through = min(date.fromisoformat(report["window"]["through"]), today - timedelta(days=1))
    state = load_state()
    state.update({"through": through.isoformat(), "marked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")
    print(f"reported through {through}")


def main():
    ap = argparse.ArgumentParser(description="Daily machine-load summary and report from the resource sampler's samples.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="refresh daily summaries, write report.json and print a digest")
    b.add_argument("--since", help="first local day (YYYY-MM-DD); default: the day after the last marked report, else yesterday")
    b.add_argument("--through", help="last local day (YYYY-MM-DD); default yesterday")
    sub.add_parser("render", help="write report/index.html from report.json and findings.json")
    sub.add_parser("mark", help="record the report's last full day as reported")
    a = ap.parse_args()
    {"build": cmd_build, "render": cmd_render, "mark": cmd_mark}[a.cmd](a)


if __name__ == "__main__":
    main()
