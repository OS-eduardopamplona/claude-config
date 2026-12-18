"""State command of an orchestration (see ../SKILL.md).

usage: python -I orch.py on <session-id> <name> [--dir D] [--goal G] [--rules FILE] [--status-cmd CMD] [--repo PATH]
       python -I orch.py off <session-id>
       python -I orch.py pass <session-id> "<Eduardo's words>"
       python -I orch.py ticket <dir> <id> <status> [--title T] [--pr REF] [--note N]
       python -I orch.py show <dir> <ticket id>
       python -I orch.py outcome <dir> <agent name or id> done|partial|blocked|redone [--ticket ID] [--note N]
       python -I orch.py running <dir> <agent name or id>
       python -I orch.py note <dir> "<decision>"
       python -I orch.py allow <dir> <script, folder of scripts, or PowerShell Verb-Noun command>
       python -I orch.py status <dir>
       python -I orch.py report <dir>
       python -I orch.py changed <dir>
       python -I orch.py watch-file <dir> <path>
       python -I orch.py wait-change <dir> [--every 300] [--max 14400]
       python -I orch.py reviewed <dir> <owner/repo> <pr> <sha> --report <file>
       python -I orch.py retro <dir>
       python -I orch.py retro-done <dir> "<change made>" [--file F ...] [--ticket ID ...]

`report` is what Eduardo reads: Progress (the build steps, ids b01 to b99, done of total, and the wave in review, CI or running), Needs you
(waiting-eduardo tickets, and a `/compact` request once the window is over budget and the wave has landed) and Watching (blocked tickets, failed
checks of the PRs in review or CI, read with `gh`), with every PR named by its work.

`reviewed` records that head <sha> of a PR was reviewed with no blocking finding (the report file is the review); in orchestrator mode the hook
refuses `gh pr ready <n>` until a record names the PR's current head. `push_round.py` (same folder) pushes a tested head and closes its threads.
`changed` exits 0 and prints a line per change when a tracked PR, a claim or a watched file moved since the last `status`, else exits 1
with no output; `wait-change` loops on it (exit 0 with the lines, 2 at --max). `running` puts back in its slot an agent whose stop was
an interim notification (it waits on its own background work and resumes by itself) until its outcome is recorded. `status` writes
idle.json, the Stop hook's alarm, and caches the pull request states in pr-states.json; each dispatch and each `ticket`, `outcome` and
`running` call rewrites idle.json from those cached states, with no network call. <dir> is the orchestration's name or its state directory. Ticket statuses: queued, dispatched, review, ci,
waiting-eduardo, blocked, done, dropped.
"""
import argparse
import collections
import concurrent.futures
import contextlib
import glob
import json
import os
import re
import subprocess
import sys
import time

MARKERS = os.environ.get("ORCHESTRATOR_HOME") or os.path.join(os.path.expanduser("~"), ".claude", "orchestrators")
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__))).replace("\\", "/")
ORCH = SKILL + "/scripts/orch.py"
PUSH_ROUND = SKILL + "/scripts/push_round.py"
STATUSES = ("queued", "dispatched", "review", "ci", "waiting-eduardo", "blocked", "parked", "done", "dropped")
OPEN_STATUSES = STATUSES[:7]
WORK_STATUSES = ("queued", "dispatched", "review", "ci")
WAITING_STATUSES = ("waiting-eduardo", "blocked", "parked")
DEFAULT_SLOTS = 4
IDLE_FRESH_MINUTES = 30
PR_STATES_CACHE = "pr-states.json"
OUTCOMES = ("done", "partial", "blocked", "redone")
OWN_MODEL_TYPES = ("Explore", "claude-code-guide", "statusline-setup")
EVERY_ORCHESTRATION = ("get-failedtestsfrompipeline",)
WORK_BUDGET = 100_000
AGENT_TOKEN_BUDGET = 150_000
RETRO_EVERY_DISPATCHES = 30
RETRO_EVERY_HOURS = 6
DISPATCHES_AFTER_A_READ_RETRO = 6
UNCHECKED_LIMIT = 4
DEFAULT_STALE_MINUTES = 120
FAILING_CHECKS = ("FAILURE", "ERROR")
GH = os.environ.get("ORCHESTRATOR_GH") or "gh"
COLLISION_ROWS = 8
WORKERS = 4
BUILD_STEP = re.compile(r"b\d{2}(?!\d)")
PR_LINK = re.compile(r"https?://(?:www\.)?github\.com/[^/\s]+/[^/\s]+/pull/\d+\S*")
PR_NUMBER = re.compile(r"[\w./-]*(?<!&)#\d{3,}\b")
FAILED_CONCLUSIONS = ("FAILURE", "TIMED_OUT", "CANCELLED", "STARTUP_FAILURE", "ACTION_REQUIRED")
WATCHING_LINES = 4
LEARNINGS = os.environ.get("ORCHESTRATOR_LEARNINGS") or os.path.join(os.path.expanduser("~"), ".claude", "learnings")


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def epoch(stamp):
    try:
        return time.mktime(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except (ValueError, TypeError):
        return 0.0


def local(stamp):
    return time.strftime("%d %b %H:%M", time.localtime(epoch(stamp))) if stamp else "never"


def marker_path(session):
    return os.path.join(MARKERS, f"{session}.json")


def read_marker(session):
    try:
        with open(marker_path(session), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_marker(marker):
    os.makedirs(MARKERS, exist_ok=True)
    with open(marker_path(marker["session"]), "w", encoding="utf-8") as f:
        json.dump(marker, f, indent=1)


def markers_of(state_dir):
    found = []
    if os.path.isdir(MARKERS):
        for name in os.listdir(MARKERS):
            if name.endswith(".json"):
                marker = read_marker(name[:-5])
                if marker and marker.get("dir") == state_dir:
                    found.append(marker)
    return sorted(found, key=lambda m: m.get("started", ""))


def marker_of(state_dir):
    return (markers_of(state_dir) or [None])[-1]


def cleared_here(transcript):
    """Names of the orchestrations whose session's transcript lives in the same project folder as this one."""
    project = os.path.dirname(os.path.abspath(transcript or "")) if transcript else ""
    names = set()
    if project and os.path.isdir(MARKERS):
        for name in os.listdir(MARKERS):
            marker = read_marker(name[:-5]) if name.endswith(".json") else None
            if marker and marker.get("transcript") and os.path.dirname(os.path.abspath(marker["transcript"])) == project:
                names.add(marker.get("name", ""))
    return sorted(names - {""})


def where(name):
    """The state directory an orchestration of that name was started with, when it is not the default one."""
    try:
        with open(os.path.join(MARKERS, f"{name}.where"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def config_of(state_dir):
    """What `on` and `allow` were given for this orchestration; it outlives every session's marker."""
    try:
        with open(os.path.join(state_dir, "orchestration.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_config(state_dir, config):
    with open(os.path.join(state_dir, "orchestration.json"), "w", encoding="utf-8") as f:
        json.dump(config, f, indent=1)


def tools_of(state_dir):
    """Scripts and commands the orchestrator may run itself, lower case: its own state command and what `allow` registered."""
    return [ORCH.lower(), PUSH_ROUND.lower(), *EVERY_ORCHESTRATION] + [str(tool).lower() for tool in config_of(state_dir).get("tools") or []]


def resolve(dir_or_name):
    path = dir_or_name if os.path.isdir(dir_or_name) else where(dir_or_name) or os.path.join(MARKERS, dir_or_name)
    if not os.path.isdir(path):
        sys.exit(f"no orchestration state at {dir_or_name}: start one with `orch.py on`")
    return path.replace("\\", "/").rstrip("/")


def append(state_dir, name, record):
    record = {"ts": now(), **record}
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, name), "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read(state_dir, name):
    rows = []
    try:
        with open(os.path.join(state_dir, name), encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def window_in(line):
    if '"usage"' not in line or '"isSidechain":true' in line:
        return 0
    try:
        usage = json.loads(line).get("message", {}).get("usage") or {}
    except (ValueError, AttributeError):
        return 0
    return sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def window_of(transcript):
    """Tokens in the main agent's window at its newest reply, read from the transcript's tail."""
    try:
        with open(transcript, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 600_000))
            tail = f.read().decode("utf-8", errors="replace").splitlines()
    except (OSError, TypeError):
        return 0
    return next((total for total in map(window_in, reversed(tail)) if total), 0)


def typed_texts(transcript):
    """The messages Eduardo typed in this session, oldest first: not tool results, agent reports or summaries."""
    try:
        with open(transcript, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 6_000_000))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except (OSError, TypeError):
        return []
    typed = []
    for line in lines:
        if '"user"' not in line and "queue-operation" not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") == "queue-operation":
            content = row.get("content")
        elif row.get("type") == "user" and not (row.get("isSidechain") or row.get("isMeta") or row.get("isCompactSummary")):
            content = (row.get("message") or {}).get("content")
        else:
            continue
        texts = [content] if isinstance(content, str) else [b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
        typed.extend(t for t in texts if isinstance(t, str) and "<task-notification>" not in t and "SYSTEM NOTIFICATION" not in t[:200])
    return typed


def typed_by_eduardo(transcript, words):
    """Whether those words are in a message Eduardo typed in this session. A quote under 12 characters
    must be his latest typed message, whole, so that it cannot match an older one."""
    needle = " ".join(words.lower().split())
    if not needle:
        return False
    typed = typed_texts(transcript)
    if len(needle) < 12:
        return bool(typed) and " ".join(typed[-1].lower().split()) == needle
    return any(needle in " ".join(text.lower().split()) for text in typed)


def baseline_of(transcript):
    """Tokens in the window at the session's first reply: the system prompt, tools, CLAUDE.md, rules and skill list."""
    try:
        with open(transcript, "rb") as f:
            head = f.read(4_000_000).decode("utf-8", errors="replace").splitlines()
    except (OSError, TypeError):
        return 0
    return next((total for total in map(window_in, head) if total), 0)


def card(marker):
    with open(os.path.join(SKILL, "reference", "role-card.md"), encoding="utf-8") as f:
        text = f.read()
    rules = marker.get("rules")
    values = {"name": marker["name"], "session": marker["session"], "dir": marker["dir"], "orch": ORCH, "skill": SKILL,
              "goal": marker.get("goal") or "(set one with `orch.py on ... --goal`)",
              "rules": f"Every brief opens with `Follow {rules}`." if rules else ""}
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def tickets_of(state_dir):
    tickets = collections.OrderedDict()
    for row in read(state_dir, "state.jsonl"):
        if row.get("kind") != "ticket":
            continue
        ticket = tickets.setdefault(row["id"], {"id": row["id"], "since": row["ts"], "history": []})
        if ticket.get("status") != row["status"]:
            ticket["since"] = row["ts"]
            ticket["history"].append(f"{local(row['ts'])} {row['status']}")
        ticket.update({k: v for k, v in row.items() if k in ("status", "title", "pr", "note", "until") and v})
    return tickets


def agents_of(state_dir):
    """One record per dispatch, joined with its newest stop, the result it claimed and the outcome recorded for it."""
    agents = collections.OrderedDict()
    by_agent_id = {}
    for row in read(state_dir, "agents.jsonl"):
        event = row.get("event")
        if event == "dispatch":
            agents[row["tool_use_id"]] = {**row, "dispatched": row["ts"], "active_at": row["ts"]}
        elif event == "stop":
            agent = agents.setdefault(row.get("tool_use_id") or row["agent_id"],
                                      {"dispatched": row["ts"], "name": row.get("name", ""), "type": row.get("type")})
            agent.update({k: row[k] for k in ("agent_id", "tool_uses", "tokens", "minutes", "ran_model", "ran_effort", "description") if row.get(k) is not None})
            agent["stopped"] = agent["active_at"] = row["ts"]
            agent.pop("lost", None)
            agent.pop("resumed", None)
            if row.get("result"):
                agent.update(claimed=row["result"], claimed_ticket=row.get("ticket"))
            by_agent_id[row["agent_id"]] = agent
        elif event == "lost":
            agent = agents.get(row.get("tool_use_id"))
            if agent is not None and "stopped" not in agent:
                agent.update(lost=row["ts"], last=row.get("last", ""), transcript=row.get("transcript", ""), active_at=row["ts"])
        elif event == "running":
            agent = by_agent_id.get(row["agent"]) or outcome_target(agents, row["agent"])
            if agent is not None and "stopped" in agent and "outcome" not in agent:
                del agent["stopped"]
                agent["active_at"] = agent["resumed"] = row["ts"]
        elif event == "outcome":
            key = row["agent"]
            agent = by_agent_id.get(key) or outcome_target(agents, key)
            if agent is not None:
                agent.update(outcome=row["outcome"], ticket=row.get("ticket"))
                if agent.pop("resumed", None):
                    agent["stopped"] = row["ts"]
    return list(agents.values())


def resumable(agents, key):
    """The agent `running` puts back in its slot: of the agents with that id or name, the newest that stopped with no outcome yet."""
    return next((a for a in reversed(agents) if key in (a.get("agent_id"), a.get("name"), a.get("description"))
                 and "stopped" in a and "outcome" not in a), None)


def outcome_target(agents, key):
    """The dispatch an outcome given by name belongs to: of the agents of that name, the newest one that finished with no outcome yet.

    Two dispatches can share a name. The outcome used to go to the newest of them, so the older one's claim stayed to check and record."""
    named = [a for a in reversed(agents.values()) if key in (a.get("name"), a.get("description"))]
    return next((a for a in named if "stopped" in a and "outcome" not in a), named[0] if named else None)


def called(agent):
    return str(agent.get("name") or agent.get("description") or agent.get("agent_id") or "?")


def idle_minutes(agent):
    """Minutes since the agent's latest event in the log: its dispatch, or its stop or loss. An outcome is the orchestrator's event, not the agent's."""
    return int((time.time() - epoch(agent.get("active_at") or agent["dispatched"])) / 60)


def unstopped(agents):
    return [a for a in agents if "stopped" not in a and "lost" not in a and "tool_use_id" in a]


def running(agents, stale_minutes=DEFAULT_STALE_MINUTES):
    """Dispatched agents with no stop whose latest event is under `stale_minutes` old; they fill the slots."""
    return [a for a in unstopped(agents) if idle_minutes(a) < stale_minutes]


def stale(agents, stale_minutes=DEFAULT_STALE_MINUTES):
    """Agents with no stop and no outcome whose latest event is `stale_minutes` old or more: their stop was lost, so they hold no slot."""
    return [a for a in unstopped(agents) if idle_minutes(a) >= stale_minutes and "outcome" not in a]


def unchecked(agents):
    """Agents this orchestration dispatched that finished and have no outcome recorded."""
    return [a for a in agents if "stopped" in a and "tool_use_id" in a and "outcome" not in a and a.get("type") not in OWN_MODEL_TYPES]


def lost(agents):
    """Agents that ended with their session, not yet handled by an outcome or a newer dispatch of the same name."""
    names_after = lambda agent: {called(a) for a in agents if a["dispatched"] > agent["dispatched"]}
    return [a for a in agents if "lost" in a and "outcome" not in a and called(a) not in names_after(a)]


def last_words(tool_use_id, transcripts):
    """The transcript of the subagent a dispatch started, and the end of its last message."""
    for transcript in transcripts:
        for meta_path in glob.glob(os.path.join(re.sub(r"\.jsonl$", "", transcript or ""), "subagents", "agent-*.meta.json")):
            try:
                with open(meta_path, encoding="utf-8") as f:
                    if json.load(f).get("toolUseId") != tool_use_id:
                        continue
                path = meta_path[:-len(".meta.json")] + ".jsonl"
                with open(path, "rb") as f:
                    f.seek(0, os.SEEK_END)
                    f.seek(max(0, f.tell() - 300_000))
                    tail = f.read().decode("utf-8", errors="replace").splitlines()
            except (OSError, ValueError):
                continue
            for line in reversed(tail):
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("type") == "assistant":
                    text = " ".join(b.get("text", "") for b in row.get("message", {}).get("content") or [] if isinstance(b, dict) and b.get("type") == "text")
                    if text.strip():
                        return path.replace("\\", "/"), " ".join(text.split())[-280:]
            return path.replace("\\", "/"), ""
    return "", ""


def lose_agents(state_dir, session, transcripts, same_session=False):
    """Record as lost the agents an ended session left running: a clear, an exit or a restart ends them with it."""
    count = 0
    for agent in agents_of(state_dir):
        if "stopped" in agent or "lost" in agent or "tool_use_id" not in agent:
            continue
        if same_session or agent.get("session") != session:
            path, last = last_words(agent["tool_use_id"], transcripts)
            append(state_dir, "agents.jsonl", {"event": "lost", "tool_use_id": agent["tool_use_id"], "name": called(agent), "last": last, "transcript": path})
            count += 1
    return count


def label(agent):
    model = agent.get("ran_model") or agent.get("model") or "?"
    model = re.sub(r"^claude-|-\d.*$", "", model)
    return f"{agent.get('type') or '?'} {model}/{agent.get('ran_effort') or agent.get('effort') or '?'}"


def median(values):
    values = sorted(values)
    return values[len(values) // 2] if values else 0


def last_of(state_dir, kind):
    done = [r["ts"] for r in read(state_dir, "state.jsonl") if r.get("kind") == kind]
    return done[-1] if done else ""


def retro_due(state_dir, agents):
    """(dispatches, hours) since the last retro when one is due, else None."""
    since = last_of(state_dir, "retro")
    dispatched = [a for a in agents if a.get("dispatched", "") > since and "tool_use_id" in a]
    if not dispatched:
        return None
    hours = (time.time() - epoch(since or dispatched[0]["dispatched"])) / 3600
    return (len(dispatched), hours) if len(dispatched) >= RETRO_EVERY_DISPATCHES or hours >= RETRO_EVERY_HOURS else None


def dispatch_gate(state_dir):
    """Why the next dispatch has to wait, or an empty string."""
    agents = agents_of(state_dir)
    waiting = unchecked(agents)
    if len(waiting) >= UNCHECKED_LIMIT:
        return (f"{len(waiting)} finished agents have no outcome recorded ({', '.join(called(a) for a in waiting[:6])}). Check each by its "
                f"evidence and record `python -I {ORCH} outcome {state_dir} <agent> done|partial|blocked|redone` before the next dispatch.")
    if retro_due(state_dir, agents):
        read_at = last_of(state_dir, "retro-read")
        if read_at <= last_of(state_dir, "retro"):
            return f"A retro is due. Run `python -I {ORCH} retro {state_dir}` and follow {SKILL}/reference/retro.md before the next dispatch."
        if sum(1 for a in agents if a.get("dispatched", "") > read_at and "tool_use_id" in a) >= DISPATCHES_AFTER_A_READ_RETRO:
            return f"The retro was read at {local(read_at)} and never recorded. Make its changes and run `python -I {ORCH} retro-done`."
    return ""


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def open_prs(repo):
    """Eduardo's open pull requests in the repository, oldest first."""
    out = subprocess.run(["gh", "pr", "list", "--author", "@me", "--state", "open", "--limit", "60", "--json", "number,headRefOid,headRefName,baseRefName,mergeable,isDraft"],
                         cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return sorted(json.loads(out.stdout or "[]"), key=lambda pr: pr["number"])


def merge_pair(repo, first, second):
    """The files two heads conflict on (empty when they merge), or None when git could not say."""
    out = git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", first, second)
    if out.returncode not in (0, 1):
        return None
    return sorted(set(filter(None, map(str.strip, out.stdout.split("\n")[1:])))) if out.returncode else []


def changed_files(repo, base, head):
    return [path for path in map(str.strip, git(repo, "diff", "--name-only", f"{base}...{head}").stdout.split("\n")) if path]


def collisions_of(repo, prs, trunk, known=None, files_known=None):
    """What the open pull request heads do to each other: the pairs that conflict with their files, the files two or more edit, and every pair's merge.

    `known` maps "<head> <head> <master head>" to the files that pair conflicted on at an earlier status, and `files_known` maps
    "<base head> <head>" to the files a PR changed, so only a pair or a PR whose heads moved is computed again. What git has to compute runs in a pool."""
    head_of, number_of = {pr["headRefName"]: pr["headRefOid"] for pr in prs}, {pr["headRefName"]: pr["number"] for pr in prs}
    master = git(repo, "rev-parse", trunk).stdout.strip()
    known, files_known = known or {}, files_known or {}
    base_of = {pr["number"]: head_of.get(pr["baseRefName"]) or master for pr in prs}
    files_now = {f"{base_of[pr['number']]} {pr['headRefOid']}": files_known.get(f"{base_of[pr['number']]} {pr['headRefOid']}") for pr in prs}
    todo = [key for key, value in files_now.items() if value is None]
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for key, changed in zip(todo, pool.map(lambda key: changed_files(repo, *key.split()), todo)):
            files_now[key] = changed
    editors = collections.defaultdict(list)
    for pr in prs:
        for path in files_now[f"{base_of[pr['number']]} {pr['headRefOid']}"]:
            editors[path].append(pr["number"])
    stacked_on = {pr["number"]: number_of.get(pr["baseRefName"]) for pr in prs}
    shared = {path: [n for n in numbers if stacked_on[n] not in numbers] for path, numbers in editors.items()}
    keys = {(first["number"], second["number"]): f"{first['headRefOid']} {second['headRefOid']} {master}"
            for index, first in enumerate(prs) for second in prs[index + 1:]}
    merged = {key: known[key] for key in keys.values() if key in known}
    fresh = [key for key in keys.values() if key not in merged]
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for key, files in zip(fresh, pool.map(lambda key: merge_pair(repo, *key.split()[:2]), fresh)):
            if files is not None:
                merged[key] = files
    pairs = [(first, second, merged[key]) for (first, second), key in keys.items() if merged.get(key)]
    return pairs, {path: numbers for path, numbers in shared.items() if len(numbers) > 1}, merged, files_now


def ready_pair_lines(prs, pairs):
    """Every pair of ready (not draft) pull requests whose heads conflict, with all its files, or the line that says none does."""
    ready = {pr["number"] for pr in prs if not pr.get("isDraft")}
    found = [(first, second, files) for first, second, files in pairs if first in ready and second in ready]
    return [f"ready pairs: #{first} x #{second}: " + ", ".join(os.path.basename(f) for f in files) for first, second, files in found] or ["ready pairs: none conflict"]


def collision_report(repo_name, prs, pairs, shared):
    numbered = lambda numbers: ", ".join(f"#{n}" for n in numbers)
    dirty = [pr["number"] for pr in prs if pr.get("mergeable") == "CONFLICTING"]
    lines = [f"open PRs in {repo_name}: {len(prs)}" + (f"; conflict with master: {numbered(dirty)} (each resolves once, when it next needs CI)" if dirty else "")]
    lines += ready_pair_lines(prs, pairs)
    if pairs:
        counts = collections.Counter(n for first, second, _ in pairs for n in (first, second))
        most = min(counts, key=lambda n: (-counts[n], n))
        lines.append(f"collisions between open PRs: {len(pairs)} pair(s)"
                     + (f"; #{most} collides with {counts[most]}: merge it after them, so it resolves once" if counts[most] > 1 else ""))
        for first, second, files in pairs[:COLLISION_ROWS]:
            lines.append(f"  #{first} x #{second}: " + ", ".join(os.path.basename(f) for f in files[:4]) + (f" +{len(files) - 4}" if len(files) > 4 else ""))
    if shared:
        lines.append(f"files two or more open PRs edit ({len(shared)}): a ticket on one starts from that PR's head")
        for path, numbers in sorted(shared.items(), key=lambda item: (-len(item[1]), item[0]))[:COLLISION_ROWS]:
            lines.append(f"  {os.path.basename(path)}: {numbered(numbers)}")
    return lines


def pending_learnings(repo, learnings=LEARNINGS):
    """How many instruction lines dispatched agents left for the repository's docs PR, and the file that holds them."""
    origin = git(repo, "remote", "get-url", "origin").stdout.strip().rstrip("/")
    name = os.path.basename(origin)[:-4] if origin.endswith(".git") else os.path.basename(origin or repo.rstrip("/"))
    path = os.path.join(learnings, f"{name}.pending.md").replace("\\", "/")
    try:
        with open(path, encoding="utf-8") as f:
            return sum(1 for line in f if line.startswith("- [")), path
    except OSError:
        return 0, path


def read_cache(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_cache(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(path + ".tmp", path)


def repo_lines(state_dir, repo, only_ready=False):
    """One repository's block of `status`: its open pull requests, the ready pairs and the collisions; the cache of pair results is one file per repository."""
    trunk = git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").stdout.strip() or "origin/master"
    prs = open_prs(repo)
    if only_ready:
        prs = [pr for pr in prs if not pr.get("isDraft")]
    git(repo, "fetch", "-q", "origin", trunk.split("/", 1)[-1], *[f"refs/pull/{pr['number']}/head" for pr in prs])
    name = os.path.basename(repo.rstrip("/"))
    cache = os.path.join(state_dir, f"collisions-{name}.json" if only_ready else "collisions.json")
    saved = read_cache(cache)
    pairs, shared, merged, files = collisions_of(repo, prs, trunk, saved.get("pairs"), saved.get("files"))
    write_cache(cache, {"pairs": merged, "files": files})
    if only_ready:
        return [f"open ready PRs in {name}: {len(prs)}"] + ready_pair_lines(prs, pairs)
    return collision_report(name, prs, pairs, shared)


def collision_lines(state_dir, repo):
    """What `status` says about the repositories' open pull requests and pending learnings; it merges only the pairs of heads it has not seen."""
    lines = repo_lines(state_dir, repo)
    for other in config_of(state_dir).get("also_repos") or []:
        try:
            lines += repo_lines(state_dir, other, only_ready=True)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            lines.append(f"collision check failed in {other}: {error}")
    count, path = pending_learnings(repo)
    if count:
        lines.append(f"learnings pending: {count} line(s) in {path}: one clerk ticket lands them as a docs PR")
    return lines


def claim_key(agent):
    return str(agent.get("tool_use_id") or agent.get("agent_id") or called(agent))


def done_files(state_dir):
    """The registered watch files that now hold a line `DONE`."""
    found = []
    for path in read_cache(os.path.join(state_dir, "watch-files.json")).get("files") or []:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                if any(line.strip() == "DONE" for line in f):
                    found.append(path)
        except OSError:
            continue
    return found


def local_changes(state_dir):
    """`WATCH` lines for what `status` has not shown yet: a claim from a finished agent, a watched file that holds `DONE`."""
    out = []
    seen = read_cache(os.path.join(state_dir, "watch-seen.json")).get("claims")
    if seen is not None:
        out += [f"WATCH claim: {called(a)} claims {a['claimed']}" for a in agents_of(state_dir) if a.get("claimed") and "outcome" not in a and claim_key(a) not in seen]
    return out + [f"WATCH file {path} holds DONE" for path in done_files(state_dir)]


def pr_changes_cmd(state_dir):
    """The command that prints the PRs' `WATCH` lines: the status command's pr_lines.py beside its pr_status.py, or `changes_cmd` in the config."""
    config = config_of(state_dir)
    if config.get("changes_cmd"):
        return config["changes_cmd"]
    extra = config.get("status_cmd") or ""
    return re.sub(r"pr_status\.py", "pr_lines.py", extra) + f" --changes {state_dir}" if "pr_status.py" in extra else ""


def pr_status_cmd(state_dir, keys):
    """The command that prints the current status line of the named PRs (`pr_lines.py --only`), or `lines_cmd` in the config followed by the keys."""
    config = config_of(state_dir)
    joined = ",".join(keys)
    if config.get("lines_cmd"):
        return f"{config['lines_cmd']} {joined}"
    extra = config.get("status_cmd") or ""
    return re.sub(r"pr_status\.py", "pr_lines.py", extra) + f" {state_dir} --only {joined}" if "pr_status.py" in extra else ""


def wake_text(state_dir, found, max_file_lines=60):
    """What follows the WATCH lines of a wake: the status line of each PR they name (its thread and failed lines too), and each watched file that gained `DONE`."""
    out = []
    keys = sorted({m.group(1) for line in found for m in [re.match(r"WATCH ((?:ME|M)#\d+) ", line)] if m})
    cmd = pr_status_cmd(state_dir, keys) if keys else ""
    if cmd:
        try:
            run = subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
            if run.returncode == 0 and run.stdout.strip():
                out += run.stdout.rstrip().splitlines()
        except (OSError, subprocess.SubprocessError):
            pass
    for line in found:
        m = re.match(r"WATCH file (.*) holds DONE$", line)
        if m:
            try:
                with open(m.group(1), encoding="utf-8", errors="replace") as f:
                    content = f.read().splitlines()
            except OSError:
                continue
            out.append(f"file {m.group(1)}:")
            out += ["  " + row for row in content[-max_file_lines:]]
    return out


def pr_changes(state_dir):
    """What the tracked pull requests did since the last full `status`: ready to merge (approved, green, clean), more unresolved
    review threads, checks turned to failure; and each parked ticket whose condition holds."""
    tickets = tickets_of(state_dir)
    states = pr_states(tracked_prs(tickets))
    seen = read_cache(os.path.join(state_dir, "watch-seen.json"))
    shown = set(seen.get("merge") or [])
    out = [f"WATCH merge-now {t['id']} {t['pr']}" for t in tickets.values()
           if t.get("status") in WORK_STATUSES and t.get("pr") and t["pr"] not in shown and merge_now(states.get(t["pr"]) or {})]
    threads = seen.get("threads") or {}
    out += [f"WATCH threads {ticket_of_pr(tickets, pr)} {pr} {state['unresolved']}" for pr, state in sorted(states.items())
            if (state.get("unresolved") or 0) > (threads.get(pr) or 0)]
    failed = set(seen.get("ci_failed") or [])
    out += [f"WATCH ci-failed {ticket_of_pr(tickets, pr)} {pr}" for pr, state in sorted(states.items()) if checks_failing(state) and pr not in failed]
    out += [f"WATCH parked {t['id']} woke: {t['until']}" for t in tickets.values() if t.get("status") == "parked" and parked_ready(t, states)]
    return out


def changed_lines(state_dir):
    """Every change since the last full `status`; it reads the seen state and updates none of it. One GraphQL call per repository, as a status run makes."""
    out = local_changes(state_dir) + pr_changes(state_dir)
    cmd = pr_changes_cmd(state_dir)
    if cmd:
        try:
            run = subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
            if run.returncode == 0:
                out += [line for line in run.stdout.splitlines() if line.startswith("WATCH ")]
        except (OSError, subprocess.SubprocessError):
            pass
    return out


def wait_change(state_dir, every, longest, sleep=time.sleep, clock=time.time):
    """Loop on `changed_lines`: the lines at the first change, or None once `longest` seconds have passed."""
    started = clock()
    while True:
        found = changed_lines(state_dir)
        if found:
            return found
        left = longest - (clock() - started)
        if left <= 0:
            return None
        sleep(min(every, left))


@contextlib.contextmanager
def watcher(state_dir, longest):
    """While `wait-change` runs, <state dir>/watcher.json names its PID, so the Stop hook can tell that a watcher is up."""
    path = os.path.join(state_dir, "watcher.json")
    until = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + longest + 60))
    write_cache(path, {"pid": os.getpid(), "started": now(), "until": until})
    try:
        yield
    finally:
        if read_cache(path).get("pid") == os.getpid():
            try:
                os.remove(path)
            except OSError:
                pass


def watch_file(state_dir, path):
    path = os.path.abspath(path).replace("\\", "/")
    cache = os.path.join(state_dir, "watch-files.json")
    write_cache(cache, {"files": sorted(set(read_cache(cache).get("files") or []) | {path})})
    print(f"watching {path} for a line DONE; `status` drops it once it reports it")


def note_seen(state_dir, agents, run_status_cmd):
    """A full `status` is what `changed` compares with: it records the claims shown and drops the watch files it reports."""
    if not run_status_cmd:
        return []
    path = os.path.join(state_dir, "watch-seen.json")
    write_cache(path, {**read_cache(path), "claims": sorted(claim_key(a) for a in agents if a.get("claimed")), "at": now()})
    cache = os.path.join(state_dir, "watch-files.json")
    done = done_files(state_dir)
    if done:
        write_cache(cache, {"files": [p for p in read_cache(cache).get("files") or [] if p not in done]})
    return [f"watched file holds DONE: {path}" for path in done]


def holds(agent, ticket):
    """An agent holds a ticket's work when it is named after the ticket or after the ticket's pull request number."""
    name = called(agent)
    number = (ticket.get("pr") or "").rpartition("#")[2]
    return name == ticket["id"] or (number.isdigit() and number in re.findall(r"\d+", name))


def merge_now(state):
    return (state.get("state") == "OPEN" and not state.get("isDraft") and state.get("reviewDecision") == "APPROVED"
            and state.get("mergeStateStatus") == "CLEAN")


def parked_ready(ticket, states):
    """Whether a parked ticket's `--until` holds: a pull request in the named state, or a file holding a line DONE."""
    until = ticket.get("until") or ""
    if until.startswith("file:"):
        try:
            with open(until[5:], encoding="utf-8", errors="replace") as f:
                return any(line.strip() == "DONE" for line in f)
        except OSError:
            return False
    pr, _, want = until.rpartition(":")
    state = states.get(pr) or {}
    return bool(state) and (merge_now(state) if want == "MERGE_NOW" else state.get("state") == want)


def tracked_prs(tickets):
    """The pull requests open tickets name as owner/repo#n, and the ones parked tickets wait on."""
    prs = {t["pr"] for t in tickets.values() if t.get("status") in OPEN_STATUSES and "#" in (t.get("pr") or "") and "/" in t["pr"]}
    prs |= {t["until"].rpartition(":")[0] for t in tickets.values() if t.get("status") == "parked" and "#" in (t.get("until") or "")}
    return sorted(prs)


PR_FIELDS = ("state isDraft reviewDecision mergeStateStatus reviewThreads(first:100){nodes{isResolved}} "
             "commits(last:1){nodes{commit{statusCheckRollup{state}}}}")


def run_gh(command):
    """The output of one `gh` call; a GraphQL answer with errors still carries the data of the pull requests it found."""
    run = subprocess.run([GH, *command], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return run.stdout


def repo_states(repo, numbers, gh):
    owner, _, name = repo.partition("/")
    fields = " ".join(f"p{n}: pullRequest(number:{n}){{{PR_FIELDS}}}" for n in numbers)
    answer = json.loads(gh(["api", "graphql", "-f", f'query=query{{repository(owner:"{owner}",name:"{name}"){{{fields}}}}}']) or "{}")
    found = (answer.get("data") or {}).get("repository") or {}
    states = {}
    for n in numbers:
        pr = found.get(f"p{n}")
        if not pr:
            continue
        rollup = [(node.get("commit") or {}).get("statusCheckRollup") or {} for node in (pr.get("commits") or {}).get("nodes") or []]
        states[f"{repo}#{n}"] = {"state": pr.get("state"), "isDraft": pr.get("isDraft"), "reviewDecision": pr.get("reviewDecision") or "",
                                 "mergeStateStatus": pr.get("mergeStateStatus") or "",
                                 "unresolved": sum(1 for t in (pr.get("reviewThreads") or {}).get("nodes") or [] if not t.get("isResolved")),
                                 "checks": (rollup[-1].get("state") if rollup else "") or ""}
    return states


def pr_states(prs, gh=run_gh):
    """Each pull request's state, review decision, merge state, unresolved review threads and head checks: one GraphQL call per repository."""
    by_repo = collections.defaultdict(list)
    for pr in prs:
        repo, _, number = pr.rpartition("#")
        if repo and number.isdigit():
            by_repo[repo].append(int(number))
    states = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for future in [pool.submit(repo_states, repo, sorted(set(numbers)), gh) for repo, numbers in sorted(by_repo.items())]:
            try:
                states.update(future.result())
            except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
                continue
    return states


def checks_failing(state):
    return (state or {}).get("state", "OPEN") == "OPEN" and (state or {}).get("checks") in FAILING_CHECKS


def ticket_of_pr(tickets, pr):
    """The open ticket that names the pull request, else the parked ticket that waits on it."""
    named = [t["id"] for t in tickets.values() if t.get("status") in OPEN_STATUSES and t.get("pr") == pr]
    waiting = [t["id"] for t in tickets.values() if t.get("status") == "parked" and (t.get("until") or "").rpartition(":")[0] == pr]
    return (named + waiting + ["?"])[0]


def waiting_prs(tickets):
    """The pull requests an open ticket names while it waits on Eduardo, on another pull request or on a condition its note or `--until` states."""
    return {t["pr"] for t in tickets.values() if t.get("status") in WAITING_STATUSES and t.get("pr") and (t.get("note") or t.get("until"))}


def idle_lines(tickets, active, slots, states):
    """The alarm for idle capacity: free slots with the work no agent holds, and every pull request ready to merge.

    A pull request with unresolved review threads or failing checks is work whatever its ticket's status, until an agent holds it or a
    ticket naming it waits on Eduardo or on a condition."""
    lines = []
    state_of = lambda t: states.get(t["pr"]) or {}
    waiting = waiting_prs(tickets)
    unheld_open = [t for t in tickets.values() if t.get("status") in OPEN_STATUSES and t.get("pr") and state_of(t).get("state", "OPEN") == "OPEN"
                   and t["pr"] not in waiting and not any(holds(a, t) for a in active)]
    threads = [t for t in unheld_open if state_of(t).get("unresolved")]
    failing = [t for t in unheld_open if checks_failing(state_of(t))]
    flagged = {t["id"] for t in threads + failing}
    work = [t for t in tickets.values() if t.get("status") in WORK_STATUSES]
    unheld = [t for t in work if t.get("pr") and not any(holds(a, t) for a in active) and t["id"] not in flagged
              and not merge_now(state_of(t)) and state_of(t).get("state", "OPEN") == "OPEN"]
    queued = [t["id"] for t in work if t.get("status") == "queued" and not t.get("pr")]
    free = slots - len(active)
    if free > 0 and (unheld or queued or threads or failing):
        lines.append(f"IDLE: {free} free slots")
        if threads:
            lines.append("  threads unanswered: " + ", ".join(f"{t['id']} ({t['pr']}) {state_of(t)['unresolved']}" for t in threads))
        if failing:
            lines.append("  ci failing: " + ", ".join(f"{t['id']} ({t['pr']})" for t in failing))
        if unheld:
            lines.append("  no agent holds: " + ", ".join(f"{t['id']} ({t['pr']})" for t in unheld))
        if queued:
            lines.append("  queued: " + ", ".join(queued))
    ready = [t for t in work if t.get("pr") and merge_now(states.get(t["pr"]) or {})]
    if ready:
        lines.append("MERGE NOW: " + ", ".join(f"{t['id']} ({t['pr']})" for t in ready))
    return lines


def idle_refusal(state_dir):
    """What the Stop hook says when the last `status` saw free slots and work nobody holds; None when it saw none or is stale."""
    record = read_cache(os.path.join(state_dir, "idle.json"))
    if not record or not record.get("free") or not record.get("items"):
        return None
    if time.time() - epoch(record.get("at") or "1970-01-01T00:00:00Z") > IDLE_FRESH_MINUTES * 60:
        return None
    return (f"{record['free']} free slots and work no agent holds: " + ", ".join(record["items"][:8])
            + ". Dispatch it, or park each item with `ticket <id> parked --until <condition>`, before ending the turn.")


IDLE_ITEM_SUFFIX = {"threads unanswered": " unresolved threads", "ci failing": " ci failing"}


def idle_items(idle):
    """The work an IDLE block names, as idle.json keeps it for the Stop hook."""
    items = []
    for line in idle:
        if line.startswith("  "):
            kind, _, listed = line.strip().partition(": ")
            items += [part.strip() + IDLE_ITEM_SUFFIX.get(kind, "") for part in listed.split(", ")]
    return items


def write_idle(state_dir, slots, active, items):
    write_cache(os.path.join(state_dir, "idle.json"), {"at": now(), "free": max(0, slots - len(active)) if items else 0, "items": items})


def still_unheld(item, tickets, active):
    """Whether an idle.json item names a ticket that is still open and that no running agent holds; a bare id is a queued ticket.
    Threads and failing checks are no longer work once a ticket naming their pull request waits."""
    ticket_id, _, rest = item.partition(" ")
    ticket = tickets.get(ticket_id)
    if not ticket or ticket.get("status") not in (OPEN_STATUSES if rest else ("queued",)):
        return False
    if item.endswith(tuple(IDLE_ITEM_SUFFIX.values())) and ticket.get("pr") in waiting_prs(tickets):
        return False
    return not any(holds(a, ticket) for a in active)


def refresh_idle(state_dir):
    """Rewrite idle.json from the state on disk, with no network call, so a dispatch, an outcome or a ticket change reaches the Stop hook
    before the next `status`. The pull request states are the ones the last `status` cached; with none cached, the previous items stay
    while their tickets are open and unheld."""
    marker = {**config_of(state_dir), **(marker_of(state_dir) or {})}
    active = running(agents_of(state_dir), int(marker.get("stale_minutes") or DEFAULT_STALE_MINUTES))
    slots = int(marker.get("slots") or DEFAULT_SLOTS)
    tickets = tickets_of(state_dir)
    cached = read_cache(os.path.join(state_dir, PR_STATES_CACHE))
    if isinstance(cached.get("states"), dict):
        items = idle_items(idle_lines(tickets, active, slots, cached["states"]))
    else:
        previous = read_cache(os.path.join(state_dir, "idle.json")).get("items") or []
        items = [item for item in previous if still_unheld(item, tickets, active)]
    write_idle(state_dir, slots, active, items)


def tick_line(marker, state_dir):
    """The age of the last tick, and the order to run it when stale; empty unless the orchestration names `tick_cmd`."""
    command = marker.get("tick_cmd")
    if not command:
        return ""
    stale_after = int(marker.get("tick_stale_minutes") or 45)
    try:
        with open(os.path.join(state_dir, marker.get("tick_file") or "last-tick.txt"), encoding="utf-8") as f:
            stamp = f.read().strip()
    except OSError:
        stamp = ""
    then = epoch(stamp)
    if not then:
        return f"TICK STALE: no tick recorded. Run `{command}` before anything else."
    minutes = int((time.time() - then) / 60)
    if minutes > stale_after:
        return f"TICK STALE: last tick {minutes} min ago (limit {stale_after}). Run `{command}` before anything else."
    return f"last tick: {minutes} min ago"


def status_text(state_dir, run_status_cmd=True):
    started = time.time()
    marker = {**config_of(state_dir), **(marker_of(state_dir) or {})}
    lines = [f"{marker.get('name', os.path.basename(state_dir))}: {marker.get('goal', '')}".rstrip(": ")]
    tick = tick_line(marker, state_dir)
    if tick:
        lines.append(tick)
    window, baseline = window_of(marker.get("transcript")), baseline_of(marker.get("transcript"))
    if window:
        work = max(0, window - baseline)
        lines.append(f"window: {window // 1000}k = {baseline // 1000}k fixed + {work // 1000}k of work, against a budget of {WORK_BUDGET // 1000}k of work" + (
            ". OVER: record this tick's outcomes, tickets and decisions now. Compaction keeps your agents and the hook reprints "
            "the card after it; ask Eduardo once for a `/compact` if it has not happened, and keep working whatever the answer." if work > WORK_BUDGET else ""))
    agents = agents_of(state_dir)
    reported_files = note_seen(state_dir, agents, run_status_cmd)
    stale_minutes = int(marker.get("stale_minutes") or DEFAULT_STALE_MINUTES)
    active = running(agents, stale_minutes)
    lines.append(f"agents running: {len(active)}")
    for agent in active:
        lines.append(f"  {called(agent)}: {label(agent)}, {int((time.time() - epoch(agent['dispatched'])) / 60)} min")
    lines += [f"STALE (not counted): {called(agent)} {idle_minutes(agent)}" for agent in stale(agents, stale_minutes)]
    gone = lost(agents)
    if gone:
        lines.append(f"lost with their session ({len(gone)}): each is a fresh ticket whose brief points at the worktree and at this transcript")
        for agent in gone:
            lines.append(f"  {called(agent)}: \"...{agent.get('last', '')[-160:]}\" {agent.get('transcript', '')}")
    lines += reported_files
    waiting = unchecked(agents)
    claims = [f"{called(a)} claims {a['claimed']}" for a in waiting if a.get("claimed")]
    silent = [called(a) for a in waiting if not a.get("claimed")]
    if claims:
        lines.append(f"to check and record ({len(claims)}): " + "; ".join(claims[-8:]))
    if silent:
        lines.append(f"finished with no RESULT block, to check and record ({len(silent)}): " + ", ".join(silent[-8:]))
    tickets = tickets_of(state_dir)
    counts = collections.Counter(t.get("status") for t in tickets.values())
    if tickets:
        lines.append("tickets: " + " | ".join(f"{s} {counts[s]}" for s in STATUSES if counts[s]))
        for status in OPEN_STATUSES:
            group = [t for t in tickets.values() if t.get("status") == status]
            if status in ("queued", "waiting-eduardo"):
                for ticket in group:
                    age = int((time.time() - epoch(ticket["since"])) / 3600)
                    detail = " ".join(str(ticket[k]) for k in (("note", "title") if status == "waiting-eduardo" else ("pr", "title")) if ticket.get(k))
                    lines.append(f"  {status:<12} {ticket['id']:<20} {age}h  {detail}"[:150])
            elif group:
                lines.append(f"  {status}: " + ", ".join(t["id"] for t in group))
        lines.append(f"  one ticket in full: `python -I {ORCH} show {marker.get('name', state_dir)} <id>`")
    if counts["queued"]:
        lines.append(f"dispatch now: {counts['queued']} queued ticket(s), {len(active)} agent(s) running")
    if run_status_cmd:
        states = pr_states(tracked_prs(tickets))
        write_cache(os.path.join(state_dir, PR_STATES_CACHE), {"at": now(), "states": states})
        for ticket in [t for t in tickets.values() if t.get("status") == "parked" and parked_ready(t, states)]:
            append(state_dir, "state.jsonl", {"kind": "ticket", "id": ticket["id"], "status": "queued", "note": f"woke: {ticket['until']}"})
            ticket["status"] = "queued"
            lines.append(f"WOKE: {ticket['id']} ({ticket['until']}) is queued again")
        slots = int(marker.get("slots") or DEFAULT_SLOTS)
        idle = idle_lines(tickets, active, slots, states)
        lines += idle
        lines += [f"THREADS: {ticket_of_pr(tickets, pr)} ({pr}) {state['unresolved']} unresolved" for pr, state in sorted(states.items()) if state.get("unresolved")]
        write_idle(state_dir, slots, active, idle_items(idle))
        seen = read_cache(os.path.join(state_dir, "watch-seen.json"))
        seen["merge"] = sorted(t["pr"] for t in tickets.values() if t.get("pr") and merge_now(states.get(t["pr"]) or {}))
        tracked = set(tracked_prs(tickets))
        seen["threads"] = {**{pr: n for pr, n in (seen.get("threads") or {}).items() if pr in tracked and pr not in states},
                           **{pr: state.get("unresolved") or 0 for pr, state in states.items()}}
        seen["ci_failed"] = sorted(pr for pr, state in states.items() if checks_failing(state))
        write_cache(os.path.join(state_dir, "watch-seen.json"), seen)
    gate = dispatch_gate(state_dir)
    if gate:
        lines.append("DISPATCH HELD: " + gate)
    else:
        due = retro_due(state_dir, agents)
        if due:
            lines.append(f"RETRO DUE: {due[0]} dispatches and {due[1]:.0f}h since the last one.")
    if marker.get("repo") and run_status_cmd:
        try:
            lines += collision_lines(state_dir, marker["repo"])
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            lines.append(f"collision check failed: {error}")
    extra = marker.get("status_cmd")
    if extra and not run_status_cmd:
        lines.append(f"`python -I {ORCH} status {marker.get('name', state_dir)}` adds the output of the status command.")
    elif extra:
        try:
            out = subprocess.run(extra, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
            lines += ["", f"$ {extra}", with_wall_time((out.stdout or out.stderr).rstrip(), started)]
        except (OSError, subprocess.SubprocessError) as error:
            lines.append(f"status command failed: {error}")
    return "\n".join(lines)


def plain(text):
    """Text for Eduardo: a pull request link or number (`#2064`, `owner/repo#2064`) reads "the PR", and whitespace collapses."""
    text = PR_LINK.sub("the PR", str(text or ""))
    return " ".join(PR_NUMBER.sub("the PR", text).split())


def clipped(text, words):
    found = text.split()
    return " ".join(found[:words]) + ("..." if len(found) > words else "")


def what_it_does(ticket):
    """A ticket named by its work: a build step's slug as words ("Build 03-members-five-kinds (...)" is "members five kinds"), else its title."""
    title = re.sub(r"\s*\([^)]*\)", "", str(ticket.get("title") or ticket["id"]))
    step = re.match(r"Build \d+-([\w-]+)", title)
    return clipped(step.group(1).replace("-", " "), 5) if step else clipped(plain(title), 8)


def failed_checks(pr):
    """How many checks of the PR (`owner/repo#n`) failed, from one `gh pr view` call; None when `gh` gives no answer."""
    ref = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", str(pr or "").strip())
    if not ref:
        return None
    command = [os.environ.get("ORCHESTRATOR_GH") or "gh", "pr", "view", ref.group(2), "--repo", ref.group(1), "--json", "statusCheckRollup"]
    try:
        out = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if out.returncode != 0:
            return None
        checks = json.loads(out.stdout).get("statusCheckRollup") or []
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return None
    return sum(1 for c in checks if c.get("conclusion") in FAILED_CONCLUSIONS or c.get("state") in ("FAILURE", "ERROR"))


def report_text(state_dir, checks=failed_checks):
    """What Eduardo reads: Progress (the goal's build steps, the wave), Needs you (his decisions), Watching (risks the orchestrator handles)."""
    marker = {**config_of(state_dir), **(marker_of(state_dir) or {})}
    tickets = [t for t in tickets_of(state_dir).values() if t.get("status") != "dropped"]
    steps = [t for t in tickets if BUILD_STEP.match(t["id"])]
    counted, noun = (steps, "build steps") if steps else (tickets, "tickets")
    by_status = collections.defaultdict(list)
    for ticket in counted:
        by_status[ticket.get("status")].append(ticket)
    landing = [t for t in counted if t.get("status") in ("review", "ci")]
    held = len(by_status["waiting-eduardo"]) + len(by_status["blocked"])
    if counted:
        parts = [f"{len(landing)} in review or CI", f"{len(by_status['dispatched'])} running", f"{len(by_status['queued'])} queued"] + (
            [f"{held} held"] if held else [])
        lines = [f"Progress: {len(by_status['done'])} of {len(counted)} {noun} done; " + ", ".join(parts) + "."]
    else:
        lines = ["Progress: no tickets yet."]
    wave = ", ".join(f"{what_it_does(t)} ({'CI' if t['status'] == 'ci' else 'review'})" for t in landing)
    running_now = ", ".join(what_it_does(t) for t in by_status["dispatched"])
    if wave or running_now:
        lines.append("Wave: " + "; ".join(part for part in (wave, running_now and f"running: {running_now}") if part) + ".")

    window, baseline = window_of(marker.get("transcript")), baseline_of(marker.get("transcript"))
    over = bool(window) and window - baseline > WORK_BUDGET
    needs = [f"- {what_it_does(t)}: {clipped(plain(t.get('note') or 'a decision'), 20)}" for t in tickets if t.get("status") == "waiting-eduardo"]
    if over and not landing:
        needs.append(f"- Window over budget: a `/compact` would help; the work continues either way.")
    lines += ["Needs you:", *needs] if needs else ["Needs you: nothing."]

    watching = [f"- {what_it_does(t)}: blocked, {clipped(plain(t.get('note') or 'no note'), 10)}" for t in tickets if t.get("status") == "blocked"]
    in_ci = [t for t in tickets if t.get("status") in ("review", "ci") and t.get("pr")]
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        counts = list(pool.map(lambda t: checks(t["pr"]), in_ci))
    watching += [f"- {what_it_does(t)}: {n} failed check{'s' if n > 1 else ''}" for t, n in zip(in_ci, counts) if n]
    unread = [what_it_does(t) for t, n in zip(in_ci, counts) if n is None]
    if unread:
        watching.append("- Checks unread (gh gave no answer): " + ", ".join(unread))
    if over and landing:
        watching.append("- Window over budget: state is recorded; a `/compact` is asked once the wave lands.")
    if len(watching) > WATCHING_LINES:
        watching = watching[:WATCHING_LINES - 1] + [f"- and {len(watching) - WATCHING_LINES + 1} more: `orch.py status`"]
    lines += ["Watching:", *watching] if watching else ["Watching: nothing."]
    return "\n".join(lines)


def with_wall_time(output, started):
    """The status command's `now` line with the seconds this whole tick took, its own pull request lines and the collisions included."""
    text = f"tick took {int(round(time.time() - started))}s"
    rows = output.split("\n")
    for index, row in enumerate(rows):
        if row.startswith("now "):
            rows[index] = f"{row} | {text}"
            return "\n".join(rows)
    return "\n".join([f"now: {text}"] + rows)


def retro_text(state_dir):
    since = last_of(state_dir, "retro")
    calls = [c for c in read(state_dir, "calls.jsonl") if c["ts"] > since]
    agents = [a for a in agents_of(state_dir) if a.get("dispatched", "") > since]
    dispatched = [a for a in agents if "tool_use_id" in a]
    own = [c for c in calls if c.get("decision") != "deny"]
    refused = [c for c in calls if c.get("decision") == "deny"]
    passes = [c for c in calls if c.get("decision") == "pass"]
    lines = [f"retro window: since {local(since) if since else 'the start'}",
             f"own calls: {len(own)} against {len(dispatched)} dispatches"
             + (f" ({len(own) / len(dispatched):.0f} own calls per dispatch)" if dispatched else "")]
    by_word = collections.Counter(c.get("shape", "?").split(" ")[0] for c in own)
    lines.append("  by command: " + ", ".join(f"{k} {v}" for k, v in by_word.most_common(8)))
    repeated = [(k, v) for k, v in collections.Counter(c.get("shape", "?") for c in own).most_common(12) if v >= 3 and "orch.py" not in k]
    if repeated:
        lines.append("  repeated 3+ times (each one a status column, a registered script or a clerk ticket): "
                     + "; ".join(f"`{k}` x{v}" for k, v in repeated))
    if refused:
        kinds = collections.Counter(c.get("kind", "?") for c in refused)
        lines.append(f"refused calls: {len(refused)} (" + ", ".join(f"{k} {v}" for k, v in kinds.most_common()) + ")")
        shapes = collections.Counter(c.get("shape", "?") for c in refused if c.get("shape"))
        lines.append("  refused shapes: " + "; ".join(f"`{k}` x{v}" for k, v in shapes.most_common(8)))
    if passes:
        lines.append(f"passes used: {len(passes)} (" + ", ".join(sorted({c.get('kind', '?') for c in passes})) + "): each is a call the guard refused and Eduardo allowed")
    registered = [r["text"] for r in read(state_dir, "state.jsonl") if r.get("kind") == "note" and r["ts"] > since and r.get("text", "").startswith("tool registered")]
    if registered:
        lines.append(f"tools registered ({len(registered)}): " + "; ".join(registered))
    groups = collections.defaultdict(list)
    for agent in agents:
        if "stopped" in agent:
            groups[label(agent)].append(agent)
    if groups:
        lines.append("finished agents by role, model and effort (median tokens, tool uses, minutes; recorded outcomes, claims in brackets):")
    for key, group in sorted(groups.items()):
        outcomes = collections.Counter(a.get("outcome") or f"[{a.get('claimed', 'none')}]" for a in group)
        lines.append(f"  {key}: n={len(group)} {median([a.get('tokens', 0) for a in group]) // 1000}k tok, "
                     f"{median([a.get('tool_uses', 0) for a in group])} tools, {median([a.get('minutes', 0) for a in group])} min; "
                     + ", ".join(f"{k} {v}" for k, v in outcomes.most_common()))
    finished = [a for a in agents if "stopped" in a]
    big = [a for a in finished if a.get("tokens", 0) > AGENT_TOKEN_BUDGET]
    if big:
        lines.append(f"over {AGENT_TOKEN_BUDGET // 1000}k tokens: {len(big)} of {len(finished)} (the brief held more than one ticket): "
                     + ", ".join(called(a) for a in big[:6]))
    light = [a for a in finished if a.get("tool_uses", 99) <= 12 and re.search("opus|fable", str(a.get("ran_model") or a.get("model")))]
    if light:
        lines.append(f"12 tool uses or fewer on Opus or Fable: {len(light)} (a cheaper role could take this kind): "
                     + ", ".join(called(a) for a in light[:6]))
    gone = [a for a in agents if "lost" in a]
    if gone:
        lines.append(f"lost with their session: {len(gone)} (" + ", ".join(called(a) for a in gone[:6]) + ")")
    no_pointer = [a for a in dispatched if not a.get("pointer") and a.get("type") not in OWN_MODEL_TYPES]
    if no_pointer:
        lines.append(f"briefs with no pointer to the state or the rules file: {len(no_pointer)} of {len(dispatched)}")
    long_briefs = [a for a in dispatched if a.get("prompt_chars", 0) > 2500]
    if long_briefs:
        lines.append(f"briefs over 2,500 characters: {len(long_briefs)} of {len(dispatched)} (several tickets, or a retelling)")
    marker = marker_of(state_dir) or {}
    baseline = baseline_of(marker.get("transcript"))
    windows = [a.get("window", 0) for a in dispatched]
    if windows:
        over = sum(1 for w in windows if w - baseline > WORK_BUDGET)
        lines.append(f"your window at dispatch: max {max(windows) // 1000}k, of which {baseline // 1000}k is fixed; "
                     f"over the {WORK_BUDGET // 1000}k work budget on {over} of {len(windows)}")
    for ticket in tickets_of(state_dir).values():
        if ticket.get("status") in ("waiting-eduardo", "blocked"):
            lines.append(f"  {ticket['status']} since {local(ticket['since'])}: {ticket['id']} {str(ticket.get('note', ''))[:120]}")
    lines.append(f"Next: {SKILL}/reference/retro.md")
    return "\n".join(lines)


def turn_on(args):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.name):
        sys.exit("name: letters, digits, dots and hyphens only")
    if not re.fullmatch(r"[0-9a-f-]{36}", args.session):
        sys.exit("session id: the 36-character id this skill printed as CLAUDE_SESSION_ID")
    previous = read_marker(args.session) or {}
    state_dir = (args.dir or previous.get("dir") or where(args.name) or os.path.join(MARKERS, args.name)).replace("\\", "/").rstrip("/")
    os.makedirs(state_dir, exist_ok=True)
    config = config_of(state_dir)
    ended = [m for m in markers_of(state_dir) if m["session"] != args.session]
    marker = {"session": args.session, "name": args.name, "dir": state_dir, "started": now(),
              "goal": args.goal or previous.get("goal") or config.get("goal") or next((m["goal"] for m in ended if m.get("goal")), ""),
              "rules": (args.rules or previous.get("rules") or config.get("rules") or next((m["rules"] for m in ended if m.get("rules")), "")).replace("\\", "/"),
              "status_cmd": args.status_cmd or previous.get("status_cmd") or config.get("status_cmd") or next((m["status_cmd"] for m in ended if m.get("status_cmd")), ""),
              "repo": (args.repo or previous.get("repo") or config.get("repo") or next((m["repo"] for m in ended if m.get("repo")), "")).replace("\\", "/"),
              "transcript": previous.get("transcript", "")}
    write_marker(marker)
    write_config(state_dir, {**config, **{k: marker[k] for k in ("name", "goal", "rules", "status_cmd", "repo")}})
    with open(os.path.join(MARKERS, f"{args.name}.where"), "w", encoding="utf-8") as f:
        f.write(state_dir)
    if ended:
        lose_agents(state_dir, args.session, [m.get("transcript") for m in ended])
        for other in ended:
            os.remove(marker_path(other["session"]))
    append(state_dir, "state.jsonl", {"kind": "session", "session": args.session})
    print(card(marker))
    print(status_text(state_dir))


def record_review(state_dir, repo, pr, sha, report):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        sys.exit("the repository is <owner>/<name>")
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", sha):
        sys.exit("the sha is the PR head that was reviewed: 7 to 40 hex characters")
    if not os.path.isfile(report) or os.path.getsize(report) == 0:
        sys.exit(f"{report} is not a review report: a review is recorded with the file that holds it")
    append(state_dir, "reviews.jsonl", {"repo": repo, "pr": int(pr), "sha": sha.lower(), "report": os.path.abspath(report).replace("\\", "/")})
    print(f"review recorded: {repo}#{pr} head {sha[:9].lower()}")


def review_recorded(state_dir, repo, pr, head):
    """The record of a review of this head of the PR, or None: a sha matches when one is the start of the other."""
    head = str(head).lower()
    for row in reversed(read(state_dir, "reviews.jsonl")):
        sha = str(row.get("sha") or "")
        if str(row.get("repo")).lower() == repo.lower() and row.get("pr") == int(pr) and sha and (head.startswith(sha) or sha.startswith(head)):
            return row
    return None


def register(state_dir, tool):
    if re.search(r"[/\\:]", tool):
        path = os.path.abspath(tool).replace("\\", "/")
        if not os.path.exists(path) or not (os.path.isdir(path) or path.lower().endswith((".py", ".sh", ".ps1", ".js", ".mjs"))):
            sys.exit("a tool is an existing .py, .sh, .ps1, .js or .mjs script, or a folder of them")
        tool = path
    elif not re.fullmatch(r"[A-Za-z]+-[A-Za-z][\w-]*", tool):
        sys.exit("a tool is a script path, a folder of scripts, or a PowerShell Verb-Noun command")
    config = config_of(state_dir)
    config["tools"] = sorted(set(config.get("tools") or []) | {tool})
    write_config(state_dir, config)
    append(state_dir, "state.jsonl", {"kind": "note", "text": f"tool registered: {tool}"})
    print(f"registered: {tool}")


def record_retro(state_dir, args):
    since = last_of(state_dir, "retro") or next((r["ts"] for r in read(state_dir, "state.jsonl")), "")
    tickets = tickets_of(state_dir)
    if not args.file and not args.ticket and not args.text.lower().startswith("nothing to change"):
        sys.exit("a retro's change lives in a file: pass --file <the file you changed> or --ticket <the clerk ticket that makes it>, "
                 "or start the text with \"nothing to change\" and the counts that show it")
    for path in args.file or []:
        if not os.path.isfile(path):
            sys.exit(f"{path} does not exist")
        if os.path.getmtime(path) <= epoch(since):
            sys.exit(f"{path} has not changed since {local(since)}")
    for ticket in args.ticket or []:
        if ticket not in tickets:
            sys.exit(f"no ticket {ticket}")
    append(state_dir, "state.jsonl", {"kind": "retro", "text": args.text, "files": args.file or [], "tickets": args.ticket or []})
    print("retro recorded; the next one counts from now")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    on = sub.add_parser("on")
    on.add_argument("session"), on.add_argument("name")
    on.add_argument("--dir"), on.add_argument("--goal"), on.add_argument("--rules"), on.add_argument("--status-cmd"), on.add_argument("--repo")
    sub.add_parser("off").add_argument("session")
    allow = sub.add_parser("pass")
    allow.add_argument("session"), allow.add_argument("reason")
    ticket = sub.add_parser("ticket")
    ticket.add_argument("dir"), ticket.add_argument("id"), ticket.add_argument("status", choices=STATUSES)
    ticket.add_argument("--title"), ticket.add_argument("--pr"), ticket.add_argument("--note")
    ticket.add_argument("--until", help="parked only: <owner/repo>#<n>:<STATE> (OPEN, MERGED, CLOSED, MERGE_NOW) or file:<path> holding DONE")
    show = sub.add_parser("show")
    show.add_argument("dir"), show.add_argument("id")
    outcome = sub.add_parser("outcome")
    outcome.add_argument("dir"), outcome.add_argument("agent"), outcome.add_argument("outcome", choices=OUTCOMES)
    outcome.add_argument("--ticket"), outcome.add_argument("--note")
    resumed = sub.add_parser("running")
    resumed.add_argument("dir"), resumed.add_argument("agent")
    note = sub.add_parser("note")
    note.add_argument("dir"), note.add_argument("text")
    tool = sub.add_parser("allow")
    tool.add_argument("dir"), tool.add_argument("tool")
    retro_done = sub.add_parser("retro-done")
    retro_done.add_argument("dir"), retro_done.add_argument("text")
    retro_done.add_argument("--file", action="append"), retro_done.add_argument("--ticket", action="append")
    sub.add_parser("changed").add_argument("dir")
    reviewed = sub.add_parser("reviewed")
    reviewed.add_argument("dir"), reviewed.add_argument("repo"), reviewed.add_argument("pr", type=int), reviewed.add_argument("sha")
    reviewed.add_argument("--report", required=True)
    watching = sub.add_parser("watch-file")
    watching.add_argument("dir"), watching.add_argument("path")
    waiting = sub.add_parser("wait-change")
    waiting.add_argument("dir"), waiting.add_argument("--every", type=int, default=300), waiting.add_argument("--max", type=int, default=14400)
    for name in ("status", "retro", "report"):
        sub.add_parser(name).add_argument("dir")
    args = parser.parse_args()

    if args.command == "on":
        turn_on(args)
    elif args.command == "off":
        try:
            os.remove(marker_path(args.session))
            print("orchestrator mode is off for this session; the state stays where it is")
        except OSError:
            print("this session was not in orchestrator mode")
    elif args.command == "pass":
        marker = read_marker(args.session) or sys.exit("this session is not in orchestrator mode")
        if not typed_by_eduardo(marker.get("transcript"), args.reason):
            sys.exit("no pass: those words are not in a message Eduardo typed in this session. A pass quotes him exactly; a quote under 12 characters must be his latest message, whole. "
                     "without his instruction, the refused call is a ticket for the role the hook named.")
        with open(os.path.join(MARKERS, f"{args.session}.pass"), "w", encoding="utf-8") as f:
            json.dump({"reason": args.reason, "ts": now()}, f)
        append(marker["dir"], "state.jsonl", {"kind": "note", "text": f"pass for one refused call. Eduardo: {args.reason}"})
        print("the next refused call goes through once")
    else:
        state_dir = resolve(args.dir)
        if args.command == "ticket":
            append(state_dir, "state.jsonl", {"kind": "ticket", "id": args.id, "status": args.status, "title": args.title, "pr": args.pr, "note": args.note, "until": args.until})
            refresh_idle(state_dir)
            print(f"{args.id}: {args.status}")
        elif args.command == "show":
            found = tickets_of(state_dir).get(args.id) or sys.exit(f"no ticket {args.id}")
            print("\n".join(f"{k}: {found[k]}" for k in ("id", "status", "pr", "title", "note") if found.get(k)))
            print("history: " + "; ".join(found["history"]))
            print("agents: " + ("; ".join(f"{called(a)} {label(a)} {a.get('outcome') or a.get('claimed') or ('lost' if 'lost' in a else 'running')}"
                                          for a in agents_of(state_dir) if args.id in (called(a), a.get("ticket"), a.get("claimed_ticket"))) or "none"))
        elif args.command == "outcome":
            append(state_dir, "agents.jsonl", {"event": "outcome", "agent": args.agent, "outcome": args.outcome, "ticket": args.ticket, "note": args.note})
            refresh_idle(state_dir)
            print(f"{args.agent}: {args.outcome}")
        elif args.command == "running":
            if not resumable(agents_of(state_dir), args.agent):
                sys.exit(f"no agent {args.agent} stopped with no outcome: `running` is for an agent whose notification was interim")
            append(state_dir, "agents.jsonl", {"event": "running", "agent": args.agent})
            refresh_idle(state_dir)
            print(f"{args.agent}: running")
        elif args.command == "note":
            append(state_dir, "state.jsonl", {"kind": "note", "text": args.text})
            print("noted")
        elif args.command == "allow":
            register(state_dir, args.tool)
        elif args.command == "retro-done":
            record_retro(state_dir, args)
        elif args.command == "status":
            print(status_text(state_dir))
        elif args.command == "reviewed":
            record_review(state_dir, args.repo, args.pr, args.sha, args.report)
        elif args.command == "changed":
            found = changed_lines(state_dir)
            if found:
                print("\n".join(found))
            sys.exit(0 if found else 1)
        elif args.command == "watch-file":
            watch_file(state_dir, args.path)
        elif args.command == "wait-change":
            with watcher(state_dir, args.max):
                found = wait_change(state_dir, max(1, args.every), args.max)
            if found:
                print("\n".join(found + wake_text(state_dir, found)))
            sys.exit(0 if found else 2)
        elif args.command == "report":
            print(report_text(state_dir))
        elif args.command == "retro":
            append(state_dir, "state.jsonl", {"kind": "retro-read"})
            print(retro_text(state_dir))


if __name__ == "__main__":
    main()
