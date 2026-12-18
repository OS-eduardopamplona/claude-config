"""Hooks of orchestrator mode (see ../SKILL.md), one entry point for four events.

A session is in orchestrator mode while <home>/<session id>.json exists (`orch.py on` writes it); <home> is
~/.claude/orchestrators. For every other session this script reads its input and exits.

PreToolUse        lets the main agent run only an orchestrator's commands (status reads, one-call GitHub, Jira and
                  Azure DevOps actions, registered tools) and names the role every other call goes to; holds a
                  dispatch to a role, its model and effort, the rules pointer, and the outcome and retro gates;
                  logs every own call and every dispatch.
SubagentStop      logs the agent's model, effort, tool uses, tokens, minutes and the RESULT block it reported.
SessionStart      prints the role card and the status after a compaction, a resume or a clear.
UserPromptSubmit  one line: the mode's reminder in an orchestrator session, the skill's pointer in a session whose
                  prompt names the role.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HOME = os.environ.get("ORCHESTRATOR_HOME") or os.path.join(os.path.expanduser("~"), ".claude", "orchestrators")
AGENTS = os.environ.get("ORCHESTRATOR_AGENTS") or os.path.join(os.path.expanduser("~"), ".claude", "agents")

RUNNER = "the runner agent (a named build, test or sweep), or the implementer whose change it checks"
KEEPER = "the keeper agent (merges, cascades, re-signs, pushes), or the implementer who owns the branch"
CLERK = "the clerk agent (tracking, queries, scripts)"
REVIEWER = "the reviewer agent"
READER = "an Explore agent to locate code, or the reviewer agent to read it"
IMPLEMENTER = "the implementer agent (or the clerk agent for a script)"

BUILD = ("a build or test run", RUNNER)
BRANCH = ("branch work", KEEPER)
INLINE = ("an inline script", CLERK + "; state goes through `orch.py ticket|outcome|note`, a query through `--jq`, `--query` or a piped "
          "`python -I -c` filter, a task's output through `tail`, and a wait through a registered watcher")
DIFF = ("reading a diff", REVIEWER + "; `--stat` or `--name-only` tells you what changed")
CODE = ("reading code or a log", READER)
SCRIPT_WRITE = ("writing a script file", CLERK)

NOTE_EXTENSIONS = (".md", ".txt", ".json", ".jsonl", ".tsv")
SCRIPT_EXTENSIONS = (".py", ".sh", ".ps1", ".mjs", ".js", ".ts", ".tsx", ".cs", ".csproj", ".props", ".targets", ".yml", ".yaml")
SOURCE_EXTENSIONS = SCRIPT_EXTENSIONS + (".jsx", ".sln", ".xml", ".oml", ".css", ".html", ".cake", ".sql", ".log", ".trx")
OWN_MODEL_TYPES = ("Explore", "claude-code-guide", "statusline-setup")
NAMES_THE_ROLE = re.compile(r"\borchestrator\b|\bcoordinator\b", re.I)

HEREDOC = re.compile(r"(<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n).*?\n\s*\2\b", re.S)
SCRIPT_REDIRECT = re.compile(r">\s*[^\s;&|<>]+\.(?:py|sh|ps1|mjs|js|ts|tsx|cs|csproj|props|targets|yml|yaml)(?=[\"'\s;&|]|$)")
ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=(.*)", re.S)
VARIABLE = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")

PREFIXES = {"do", "then", "else", "elif", "if", "while", "until", "!", "time"}
WRAPPERS = {"xargs", "timeout", "env", "nohup"}
DECLARATIONS = {"export", "local", "declare", "readonly"}
BUILDERS = {"dotnet", "msbuild", "npm", "pnpm", "yarn", "npx", "tsc", "vitest"}
READERS = {"cat", "head", "tail", "grep", "sed", "awk", "less", "more", "diff", "cut", "sort", "uniq", "wc", "tr", "jq"}
COPIERS = {"cp", "tee"}
GLUE = {"for", "in", "done", "fi", "case", "esac", "break", "continue", "set", "unset", "shift", "return", "exit", "true",
        "false", ":", "[", "[[", "test", "{", "}", "echo", "printf", "read", "date", "sleep", "seq", "basename", "dirname",
        "realpath", "cygpath", "ls", "mkdir", "touch", "df", "du", "stat", "file", "comm", "paste", "fold", "column", "nl",
        "rev", "expr", "cd", "pwd", "base64", "ps", "tasklist", "taskkill", "kill", "which", "type", "wait", "find"}
GIT_READS = {"fetch", "log", "status", "branch", "merge-base", "merge-tree", "rev-parse", "rev-list", "ls-remote", "ls-tree",
             "ls-files", "for-each-ref", "cherry", "describe", "remote", "shortlog", "reflog", "name-rev", "count-objects",
             "check-ignore", "version", "help"}
REACHES_OUT = re.compile(r"subprocess|os\.(?:system|popen|remove|unlink|rename|exec)|open\(|exec\(|eval\(|__import__|socket|urllib|requests|shutil|pathlib|write_text")
GIT_SUMMARY = re.compile(r"--(?:stat|shortstat|numstat|name-only|name-status|quiet|no-patch|exit-code)\b|^-s$")
GIT_LISTING = re.compile(r"^-[A-Za-z]*[lcLq][A-Za-z]*$|^--(?:count|files-with-matches|files-without-match|quiet)$")
GH_PR = {"view", "checks", "list", "ready", "merge", "edit", "comment", "close", "reopen", "create", "status"}
GH_TOP = {"api", "search", "label", "stack", "run", "issue", "auth", "workflow", "release", "status", "cache", "extension"}


def git(args):
    index = 0
    while index < len(args) and args[index].startswith("-"):
        index += 2 if args[index] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    sub, rest = (args[index] if index < len(args) else ""), args[index + 1:]
    flags = [a for a in rest if a.startswith("-")]
    positional = [a for a in rest if not a.startswith("-")]
    if sub in ("diff", "show"):
        named = [a for a in positional if ":" in a]
        if sub == "show" and named:
            return None if all(a.lower().endswith(NOTE_EXTENSIONS) for a in named) else CODE
        return None if any(GIT_SUMMARY.search(f) for f in flags) else DIFF
    if sub in ("merge", "pull") and "--ff-only" in flags:
        return None
    if sub == "log":
        return DIFF if any(f in ("-p", "-u", "--patch") for f in flags) else None
    if sub == "grep":
        return None if any(GIT_LISTING.search(f) for f in flags) else ("locating code", READER)
    if sub == "worktree":
        return None if positional[:1] and positional[0] in ("list", "remove", "prune", "move", "lock", "unlock") else BRANCH
    if sub == "tag":
        return None if not positional or any(f in ("-l", "--list", "--contains", "--points-at", "--merged") for f in flags) else BRANCH
    if sub == "config":
        return None if any(f in ("--get", "--get-all", "--get-regexp", "-l", "--list") for f in flags) else BRANCH
    if sub == "cat-file":
        return None if any(f in ("-t", "-e", "-s") for f in flags) else CODE
    if sub == "stash":
        return None if positional[:1] == ["list"] else BRANCH
    return None if sub in GIT_READS or not sub else BRANCH


def gh(args):
    if args[:1] and args[0] in ("-R", "--repo"):
        args = args[2:]
    top = args[0] if args else ""
    sub = next((a for a in args[1:] if not a.startswith("-")), "")
    if top == "pr":
        if sub == "diff":
            return None if "--name-only" in args else DIFF
        if sub == "checkout":
            return BRANCH
        return None if sub in GH_PR else (f"`gh pr {sub}`, which is outside an orchestrator's commands", REVIEWER if sub == "review" else CLERK)
    if top == "repo":
        return None if sub in ("view", "list") else BRANCH
    if top == "api" and any("/contents/" in a for a in args):
        return CODE
    return None if top in GH_TOP or not top else (f"`gh {top}`, which is outside an orchestrator's commands", CLERK)


def registered(path, tools):
    path = path.replace("\\", "/").lower()
    return any(path == tool or path.startswith(tool.rstrip("/") + "/") for tool in tools)


def script(args, tools, extension, piped=False):
    path = next((a for a in args if a.lower().endswith(extension)), None)
    before = args[:args.index(path)] if path else args
    if piped and "-c" in args and args.index("-c") + 1 < len(args) and not REACHES_OUT.search(args[args.index("-c") + 1]):
        return None
    if path is None or any(a in ("-c", "-", "-m", "-e", "-p", "--eval", "--print") for a in before):
        return INLINE
    return None if registered(path, tools) else ("an unregistered script", CLERK)


def powershell(args, tools):
    lowered = [a.lower() for a in args]
    if "-file" in lowered and lowered.index("-file") + 1 < len(args):
        return None if registered(args[lowered.index("-file") + 1], tools) else ("an unregistered script", CLERK)
    for flag in ("-command", "-c"):
        if flag in lowered and lowered.index(flag) + 1 < len(args):
            first = args[lowered.index(flag) + 1].split()[:1]
            if first and first[0].lower() in tools:
                return None
    return INLINE


def classify(words, tools, piped=False):
    """None when the words are an orchestrator's command, else what kind of hands-on work they are and who takes it."""
    words = [w for w in words if not re.match(r"\d*[<>]", w)]
    while words and (words[0] in PREFIXES or re.fullmatch(r"[({]+", words[0]) or ASSIGNMENT.fullmatch(words[0])):
        words = words[1:]
    if words:
        words = [words[0].lstrip("({")] + words[1:]
    if not words or not words[0] or words[0].startswith("#"):
        return None
    name = re.sub(r"\.exe$", "", os.path.basename(words[0].replace("\\", "/").rstrip("/")).lower())
    args = words[1:]
    if name in WRAPPERS:
        rest = args
        while rest and (rest[0].startswith("-") or "=" in rest[0] or rest[0] in ("{}", "%") or re.fullmatch(r"[\d.]+[smhd]?", rest[0])):
            rest = rest[1:]
        return classify(rest, tools)
    if name == "git":
        return git(args)
    if name == "gh":
        return gh(args)
    if name in ("az", "acli", "koda"):
        return None
    if name == "curl":
        return None if not any(re.fullmatch(r"-[A-Za-z]*[oOdXFT].*|--(?:output|data.*|request|form|upload-file)", a) for a in args) else (
            "`curl` that writes or posts, which is outside an orchestrator's commands", CLERK)
    if name == "rm":
        return None if not any(re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*|--recursive", a) or a.lower().endswith(SCRIPT_EXTENSIONS) for a in args) else (
            "deleting a folder or a source file", IMPLEMENTER)
    if name in ("python", "python3", "py"):
        return script(args, tools, ".py", piped)
    if name in ("sh", "bash"):
        return script(args, tools, ".sh")
    if name == "node":
        return script(args, tools, (".js", ".mjs"))
    if name in ("pwsh", "powershell"):
        return powershell(args, tools)
    if name in BUILDERS:
        return BUILD
    if name == "sed" and any(a == "--in-place" or re.fullmatch(r"-[A-Za-z]*i.*", a) for a in args):
        return ("editing a file", IMPLEMENTER)
    if name in READERS:
        return CODE if any(not a.startswith("-") and a.lower().endswith(SOURCE_EXTENSIONS) for a in args) else None
    if name in COPIERS:
        return SCRIPT_WRITE if any(a.lower().endswith(SCRIPT_EXTENSIONS) for a in args) else None
    if name == "find" and any(a in ("-exec", "-execdir", "-delete", "-ok") for a in args):
        return ("`find` with an action, which is outside an orchestrator's commands", CLERK)
    if name in GLUE:
        return None
    if name.endswith((".py", ".sh", ".ps1")):
        return None if registered(words[0], tools) else ("an unregistered script", CLERK)
    return (f"`{name}`, which is outside an orchestrator's commands", CLERK)


def closing(text, start):
    """Index just past the parenthesis that closes the one opened before start; quoted text is skipped."""
    depth, i = 1, start
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            end = text.find("'", i + 1)
            i = (len(text) if end == -1 else end) + 1
            continue
        if c == '"':
            i += 1
            while i < len(text) and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def commands(text, functions):
    """A shell command line as its simple commands, (piped, words) each, quotes removed; every command it
    substitutes ($(...), backticks, <(...)) comes out as a command of its own, before the one that uses it."""
    out, words, piped, depth, i = [], [], False, 0, 0
    word = None

    def add(piece):
        nonlocal word
        word = (word or "") + piece

    def end_word():
        nonlocal word
        if word is not None:
            words.append(word)
            word = None

    def end_command(next_piped=False):
        nonlocal words, piped
        end_word()
        if words:
            out.append((piped, words))
        words, piped = [], next_piped

    def substitute(start, end):
        out.extend(commands(text[start:end], functions))
        add("$()")

    while i < len(text):
        c, two = text[i], text[i:i + 2]
        if c == "\\":
            add(text[i + 1:i + 2])
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            end = len(text) if end == -1 else end
            add(text[i + 1:end])
            i = end + 1
        elif c == '"':
            add("")
            i += 1
            while i < len(text) and text[i] != '"':
                if text[i] == "\\":
                    add(text[i + 1:i + 2])
                    i += 2
                elif text[i:i + 2] == "$(" and text[i:i + 3] != "$((":
                    end = closing(text, i + 2)
                    substitute(i + 2, end - 1)
                    i = end
                elif text[i] == "`":
                    end = text.find("`", i + 1)
                    end = len(text) if end == -1 else end
                    substitute(i + 1, end)
                    i = end + 1
                else:
                    add(text[i])
                    i += 1
            i += 1
        elif text[i:i + 3] == "$((":
            end = text.find("))", i)
            add("0")
            i = len(text) if end == -1 else end + 2
        elif two in ("$(", "<(", ">("):
            end = closing(text, i + 2)
            substitute(i + 2, end - 1)
            i = end
        elif c == "`":
            end = text.find("`", i + 1)
            end = len(text) if end == -1 else end
            substitute(i + 1, end)
            i = end + 1
        elif c == "#" and word is None:
            end = text.find("\n", i)
            i = len(text) if end == -1 else end
        elif c in " \t":
            end_word()
            i += 1
        elif two in ("&&", "||", ";;"):
            end_command()
            i += 2
        elif c == "|":
            end_command(next_piped=True)
            i += 2 if two == "|&" else 1
        elif c in ";\n":
            end_command()
            i += 1
        elif c == "&" and text[i - 1:i] != ">" and text[i + 1:i + 2] != ">":
            end_command()
            i += 1
        elif c == "(":
            if word is not None and text[i + 1:i + 2] == ")":
                functions.add(word)
                word = None
                i += 2
            else:
                end_command()
                depth += 1
                i += 1
        elif c == ")":
            if depth:
                end_command()
                depth -= 1
            else:
                end_word()
                was_piped, words, piped = piped, [], False
                while was_piped and out:
                    was_piped = out.pop()[0]
            i += 1
        else:
            add(c)
            i += 1
    end_command()
    return out


def hands_on_bash(command, tools=()):
    text = HEREDOC.sub(r"\1", command).replace("\\\n", " ")
    if SCRIPT_REDIRECT.search(text):
        return SCRIPT_WRITE
    variables, functions = {}, set()

    def resolve(word):
        return VARIABLE.sub(lambda m: variables.get(m.group(1), m.group(0)), word)

    def assign(word):
        match = ASSIGNMENT.fullmatch(word)
        if match:
            variables[match.group(1)] = resolve(match.group(2))
        return bool(match)

    for piped, words in commands(text, functions):
        while words and (words[0] in PREFIXES or assign(words[0])):
            words = words[1:]
        if not words or words[0] in functions:
            continue
        if words[0] in DECLARATIONS:
            for word in words[1:]:
                assign(word)
            continue
        first = resolve(words[0])
        resolved = (first.split() if words[0].startswith("$") else [first]) + [resolve(w) for w in words[1:]]
        found = classify(resolved, tools, piped)
        if found:
            return found
    return None


def hands_on_edit(path):
    normalized = path.replace("\\", "/").lower()
    if re.search(r"/(?:src|tests?)/", normalized) or not normalized.endswith(NOTE_EXTENSIONS):
        return "editing a source or script file", IMPLEMENTER
    return None


def hands_on_read(tool, tool_input, tools=()):
    path = str(tool_input.get("file_path") or tool_input.get("path") or "").lower()
    if tool == "Read":
        return CODE if path.endswith(SOURCE_EXTENSIONS) and not registered(path, tools) else None
    notes = path.endswith(NOTE_EXTENSIONS) or str(tool_input.get("glob") or "").lower().endswith(NOTE_EXTENSIONS)
    if tool == "Grep" and tool_input.get("output_mode") == "content" and not notes:
        return ("reading code through a search", READER + '; `output_mode: "files_with_matches"` tells you where it is')
    return None


def shape(command):
    command = re.sub(r"^(?:cd\s+\S+\s*&&\s*)+", "", command.strip())
    command = re.sub(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+", "", command)
    words = []
    for word in command.split():
        if len(words) == 3 or word in ("|", "&&", ";", "||", "<<"):
            break
        if word.startswith("-") and words[:1] in (["git"], ["python"]):
            continue
        words.append("<path>" if re.search(r"[/\\]|^\d+$", word) and not word.endswith(".py") else os.path.basename(word)[:28])
    return " ".join(words) or "?"


def role_agents():
    """The role agents' names, each with the model and effort its definition carries."""
    roles = {}
    if os.path.isdir(AGENTS):
        for name in os.listdir(AGENTS):
            if name.endswith(".md"):
                with open(os.path.join(AGENTS, name), encoding="utf-8") as f:
                    head = f.read(1500)
                model, effort = re.search(r"(?m)^model:\s*(\S+)", head), re.search(r"(?m)^effort:\s*(\S+)", head)
                if model and effort:
                    roles[name[:-3]] = (model.group(1).lower(), effort.group(1).lower())
    return roles


def dispatch_problem(orch, marker, tool_input):
    agent_type = tool_input.get("subagent_type") or "general-purpose"
    brief = (tool_input.get("prompt") or "").replace("\\", "/").lower()
    model, effort = str(tool_input.get("model") or "").lower(), str(tool_input.get("effort") or "").lower()
    roles = role_agents()
    listed = ", ".join(sorted(roles)) or "the role agents"
    if agent_type in OWN_MODEL_TYPES:
        return ""
    if agent_type == "fork":
        return f"A fork carries your whole window at your model. Dispatch a role instead: {listed}."
    if agent_type == "general-purpose" and roles:
        named = [role for role in roles if f"/agents/{role}.md" in brief]
        if not named:
            return (f"This dispatch names no role. Set `subagent_type` to one of {listed}; where the Agent tool does not know the role, "
                    f"keep `general-purpose`, open the brief with `Follow {AGENTS.replace(chr(92), '/')}/<role>.md` and pass that role's model and effort.")
        if (model, effort) != roles[named[0]]:
            return f"The brief follows the {named[0]} role, whose definition says model {roles[named[0]][0]}, effort {roles[named[0]][1]}: pass both."
    elif agent_type in roles and ((model and model != roles[agent_type][0]) or (effort and effort != roles[agent_type][1])):
        return (f"The {agent_type} role runs on model {roles[agent_type][0]}, effort {roles[agent_type][1]}: leave `model` and `effort` out. "
                f"Work that fits another model belongs to another role ({listed}).")
    elif agent_type not in roles and not (model and effort):
        return f"This dispatch would run on your model and effort. Dispatch a role ({listed}), or pass both `model` and `effort`."
    rules = marker.get("rules")
    if rules and rules.lower() not in brief:
        return f"The brief does not open with `Follow {rules}`."
    return orch.dispatch_gate(marker["dir"])


def ready_requests(command):
    """(selector, repo) of each `gh pr ready` in the command that marks a PR ready; `--undo` is left alone."""
    found = []
    text = HEREDOC.sub(r"\1", command).replace("\\\n", " ")
    for _, words in commands(text, set()):
        while words and (words[0] in PREFIXES or ASSIGNMENT.fullmatch(words[0])):
            words = words[1:]
        if not words or re.sub(r"\.exe$", "", os.path.basename(words[0].replace("\\", "/")).lower()) != "gh":
            continue
        args, repo, selector, index = words[1:], "", "", 0
        if args[:1] and args[0] in ("-R", "--repo") and len(args) > 1:
            repo, args = args[1], args[2:]
        if args[:2] != ["pr", "ready"] or "--undo" in args:
            continue
        rest = args[2:]
        while index < len(rest):
            word = rest[index]
            if word in ("-R", "--repo") and index + 1 < len(rest):
                repo, index = rest[index + 1], index + 2
            elif word.startswith("--repo="):
                repo, index = word[7:], index + 1
            elif word.startswith("-") or selector:
                index += 1
            else:
                selector, index = word, index + 1
        found.append((selector, repo))
    return found


def view_pr(selector, repo):
    """The PR's number, repository and current head, from one `gh pr view` call; None when it fails."""
    command = [os.environ.get("ORCHESTRATOR_GH") or "gh", "pr", "view"] + ([selector] if selector else []) + (["--repo", repo] if repo else []) + [
        "--json", "number,url,headRefOid"]
    try:
        out = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=60)
        data = json.loads(out.stdout) if out.returncode == 0 else {}
        match = re.match(r"https?://[^/]+/([^/]+/[^/]+)/pull/\d+", data.get("url") or "")
        return {"repo": match.group(1), "pr": int(data["number"]), "head": data["headRefOid"]} if match else None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def ready_problem(orch, state_dir, command, view=view_pr):
    """Why the command may not mark a PR ready, or "": the PR's current head needs a review recorded with `orch.py reviewed`."""
    for selector, repo in ready_requests(command):
        what = f"`gh pr ready {selector}`".replace("  ", " ")
        pr = view(selector, repo)
        if not pr:
            return f"{what} could not be checked: `gh pr view` did not return the PR's head. Run it again once `gh` answers."
        if not orch.review_recorded(state_dir, pr["repo"], pr["pr"], pr["head"]):
            return (f"{what}: no review is recorded for {pr['repo']}#{pr['pr']} at its current head {pr['head'][:9]}. After a whole-PR "
                    f"review of that head with no blocking finding (the implementer's `code-review` or a reviewer ticket's), record it with `python -I {orch.ORCH} reviewed <name> {pr['repo']} "
                    f"{pr['pr']} {pr['head']} --report <the review's file>`, then repeat the call. A push after the review needs a new review.")
    return ""


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))


def take_pass(session):
    path = os.path.join(HOME, f"{session}.pass")
    if os.path.exists(path):
        os.remove(path)
        return True
    return False


def pre_tool_use(orch, payload, marker):
    if payload.get("agent_id"):
        return
    session, state_dir = marker["session"], marker["dir"]
    if marker.get("transcript") != payload.get("transcript_path"):
        marker["transcript"] = payload.get("transcript_path", "")
        orch.write_marker(marker)
    tool, tool_input = payload.get("tool_name"), payload.get("tool_input") or {}
    dispatch_help = f"{orch.SKILL}/reference/dispatch.md"
    pass_help = (f"Only when a message Eduardo typed in this session tells you to do this piece yourself: `python -I {orch.ORCH} pass {session} "
                 "\"<his exact words>\"`, which checks them against the transcript, then repeat the call.")

    if tool in ("Agent", "Task"):
        problem = dispatch_problem(orch, marker, tool_input)
        if problem and not take_pass(session):
            orch.append(state_dir, "calls.jsonl", {"tool": tool, "decision": "deny", "kind": "a dispatch held back"})
            deny(f"Orchestrator mode. {problem} Roles, models and the brief shape: {dispatch_help}")
            return
        brief = (tool_input.get("prompt") or "").replace("\\", "/").lower()
        rules = marker.get("rules")
        agent_type = tool_input.get("subagent_type") or "general-purpose"
        role_model, role_effort = role_agents().get(agent_type, ("", ""))
        orch.append(state_dir, "agents.jsonl", {
            "event": "dispatch", "session": session, "tool_use_id": payload.get("tool_use_id"),
            "type": agent_type, "model": tool_input.get("model") or role_model,
            "effort": tool_input.get("effort") or role_effort, "name": tool_input.get("name") or "", "description": tool_input.get("description") or "",
            "prompt_chars": len(brief), "pointer": state_dir.lower() in brief or bool(rules and rules.lower() in brief),
            "window": orch.window_of(marker["transcript"])})
        orch.refresh_idle(state_dir)
        return

    if tool == "Bash":
        command = tool_input.get("command") or ""
        found, logged = hands_on_bash(command, orch.tools_of(state_dir)), shape(command)
        problem = "" if found else ready_problem(orch, state_dir, command)
        if problem:
            if take_pass(session):
                orch.append(state_dir, "calls.jsonl", {"tool": tool, "decision": "pass", "kind": "a PR marked ready", "shape": logged})
            else:
                orch.append(state_dir, "calls.jsonl", {"tool": tool, "decision": "deny", "kind": "a PR marked ready without a recorded review", "shape": logged})
                deny(f"Orchestrator mode: {problem} {pass_help}")
            return
    elif tool in ("Read", "Grep"):
        found = hands_on_read(tool, tool_input, orch.tools_of(state_dir))
        if not found:
            return
        logged = f"{tool} {os.path.splitext(str(tool_input.get('file_path') or tool_input.get('path') or ''))[1] or '?'}"
    else:
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        found, logged = hands_on_edit(path), f"{tool} {os.path.splitext(path)[1] or '?'}"
    if not found:
        orch.append(state_dir, "calls.jsonl", {"tool": tool, "decision": "allow", "shape": logged})
        return
    kind, role = found
    if take_pass(session):
        orch.append(state_dir, "calls.jsonl", {"tool": tool, "decision": "pass", "kind": kind, "shape": logged})
        return
    orch.append(state_dir, "calls.jsonl", {"tool": tool, "decision": "deny", "kind": kind, "shape": logged})
    register = (f" A status tool you need every tick is registered once: `python -I {orch.ORCH} allow {marker['name']} <script path>`."
                if "unregistered" in kind or "outside" in kind else "")
    deny(f"Orchestrator mode: this is {kind}. Dispatch it as one ticket to {role}. Brief shape: {dispatch_help}{register} {pass_help}")


def subagent_stop(orch, payload, marker):
    transcript = payload.get("agent_transcript_path") or ""
    meta = {}
    try:
        with open(re.sub(r"\.jsonl$", ".meta.json", transcript), encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        pass
    tool_uses, tokens, model, first, last = 0, 0, "", "", ""
    try:
        with open(transcript, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                stamp = row.get("timestamp")
                if stamp:
                    first, last = first or stamp, stamp
                if row.get("type") != "assistant":
                    continue
                message = row.get("message") or {}
                model = message.get("model") or model
                usage = message.get("usage") or {}
                tokens = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")) or tokens
                tool_uses += sum(1 for block in message.get("content") or [] if isinstance(block, dict) and block.get("type") == "tool_use")
    except OSError:
        pass
    report = str(payload.get("last_assistant_message") or "")
    result, ticket = re.search(r"(?m)^RESULT:\s*(done|partial|blocked)\b", report), re.search(r"(?m)^TICKET:\s*(\S+)", report)
    minutes = round((orch.epoch(last) - orch.epoch(first)) / 60) if first and last else 0
    orch.append(marker["dir"], "agents.jsonl", {
        "event": "stop", "agent_id": payload.get("agent_id"), "tool_use_id": meta.get("toolUseId"), "type": payload.get("agent_type"),
        "name": meta.get("name") or "", "description": meta.get("description") or "", "ran_model": model,
        "ran_effort": (payload.get("effort") or {}).get("level") or "", "tool_uses": tool_uses, "tokens": tokens, "minutes": minutes,
        "result": result.group(1) if result else "", "ticket": ticket.group(1).rstrip(".,;") if ticket else ""})


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    session, event = str(payload.get("session_id") or ""), payload.get("hook_event_name")
    in_mode = bool(session) and os.path.isfile(os.path.join(HOME, f"{session}.json"))
    if not in_mode:
        prompt = str(payload.get("prompt") or "")
        typed = not payload.get("agent_id") and "<task-notification>" not in prompt and "SYSTEM NOTIFICATION" not in prompt[:200]
        if event == "UserPromptSubmit" and typed and NAMES_THE_ROLE.search(prompt[:2000]):
            print("This prompt names the orchestrator role. If Eduardo is asking this session to orchestrate or coordinate work "
                  "(not talking about orchestrators), load the `orchestrator` skill and run its step 1 before any other work.")
        elif event == "SessionStart" and payload.get("source") == "clear":
            import orch
            names = orch.cleared_here(payload.get("transcript_path"))
            if names:
                print(f"This project's session was the orchestrator of {', '.join(names)} before the clear, and a clear ends its running agents. "
                      f"If this session continues it, load the `orchestrator` skill and run its step 1 with that name: "
                      f"`python -I {orch.ORCH} on {session} <name>` reprints the card, the status and the agents the clear ended.")
        return
    import orch
    marker = orch.read_marker(session)
    if not marker:
        return
    if event == "PreToolUse":
        pre_tool_use(orch, payload, marker)
    elif event == "SubagentStop":
        subagent_stop(orch, payload, marker)
    elif event == "SessionStart":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        orch.append(marker["dir"], "state.jsonl", {"kind": "card", "source": payload.get("source") or ""})
        if payload.get("source") == "resume":
            orch.lose_agents(marker["dir"], session, [marker.get("transcript")], same_session=True)
        print(orch.card(marker))
        print(orch.status_text(marker["dir"], run_status_cmd=False))
    elif event == "UserPromptSubmit":
        print(f"Orchestrator mode is on ({marker['name']}). Start this tick with `python -I {orch.ORCH} status {marker['name']}`; "
              "whatever the prompt asks for that is hands-on becomes a ticket for a role agent.")


if __name__ == "__main__":
    main()
