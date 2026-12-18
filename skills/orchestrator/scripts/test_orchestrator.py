"""Tests of orchestrator mode: the guard's command rules, and the hooks and the state command end to end.

    python -I test_orchestrator.py

Every test runs against a temporary home (ORCHESTRATOR_HOME, ORCHESTRATOR_AGENTS), never ~/.claude/orchestrators.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import guard
import jira_seed
import orch
import pr_status

ORCH = os.path.join(HERE, "orch.py").replace("\\", "/")
TOOLS = ["d:/loop/tools", "get-failedtestsfrompipeline", ORCH.lower()]

ALLOWED = [
    "gh pr view 12 --json state",
    "gh pr checks 12 --repo OutSystems/X",
    "gh pr merge 12 --squash",
    "gh pr diff 12 --name-only",
    "git -C D:/x log --oneline -5",
    "git -C D:/x diff --stat origin/master",
    "git -C D:/x merge --ff-only origin/master",
    "git -C D:/x show origin/map:notes/map.md",
    "git -C D:/x worktree remove D:/Worktrees/y",
    'G="git -C D:/x"; $G fetch -q origin; $G log --oneline -3',
    'for n in 1 2; do sha=$(gh pr view $n --json headRefOid --jq .headRefOid); echo "$n $sha"; done',
    """echo "== $(gh pr view 1 --json isDraft,headRefOid --jq '"draft=\\(.isDraft) \\(.headRefOid[0:9])"')" """,
    'az rest --method get --url "https://dev.azure.com/x" --query "records[?warningCount>\\`0\\`].[type,name]" -o json',
    'case "$s" in CLEAN|UNSTABLE|DIRTY) echo "1640 $s"; exit 0;; esac',
    'acli jira workitem view X-1 --json | python -I -c "import json,sys; print(json.load(sys.stdin)[\'key\'])"',
    f"python -I {ORCH} status model-support",
    "python -I D:/loop/tools/status.py --json | head -20",
    'powershell -NoProfile -Command "Get-FailedTestsFromPipeline -Url https://dev.azure.com/x"',
    'gh pr comment 12 --body "run dotnet test; git push later"',
    "# what is open\ngh pr list --author @me",
    "curl -s https://sonarcloud.io/api/issues/search?pullRequest=1",
    "MSYS_NO_PATHCONV=1 git -C D:/x rev-parse origin/master",
    "tail -5 C:/tmp/tasks/b1.output; ls D:/Worktrees | wc -l",
    "reply() { gh api repos/o/r/pulls/1/comments/2/replies -f body=\"$1\"; }; reply fixed",
    "cat > D:/loop/notes.md <<'EOF'\ndotnet test\ngit push\nEOF",
    """jq -r 'select(.type=="user") | .message.content' C:/x/session.jsonl | tail -5""",
    "node D:/loop/tools/query.js D:/loop/q.sql > D:/loop/q.out",
]

REFUSED = [
    ("dotnet test tests/Foo --filter Bar", "a build or test run"),
    ("cd D:/x && npm ci", "a build or test run"),
    ("ls D:/x | xargs -n 1 dotnet test", "a build or test run"),
    ("git -C D:/x merge origin/master", "branch work"),
    ("git -C D:/x commit -m x", "branch work"),
    ("t=$(git -C D:/x merge-tree --write-tree a b); git -C D:/x commit-tree $t -p a -m scratch", "branch work"),
    ('G="git -C D:/x"; $G push origin b', "branch work"),
    ("timeout 60 git -C D:/x push", "branch work"),
    ('echo "pushed: $(git -C D:/x push 2>&1 | tail -1)"', "branch work"),
    ("gh pr checkout 12", "branch work"),
    ("python -I - <<'EOF'\nimport json\nEOF", "an inline script"),
    ('python -I -c "print(open(\'D:/x/a.cs\').read())"', "an inline script"),
    ('gh pr list --json number | python -I -c "import subprocess,sys; subprocess.run([\'git\',\'push\'])"', "an inline script"),
    ('powershell -Command "Remove-Item D:/x -Recurse"', "an inline script"),
    ("cat > D:/x/tool.py <<'EOF'\nprint(1)\nEOF", "writing a script file"),
    ("cp D:/a/tool.py D:/b/tool.py", "writing a script file"),
    ("gh pr diff 12", "reading a diff"),
    ("git -C D:/x diff origin/master", "reading a diff"),
    ("git -C D:/x log -p -1", "reading a diff"),
    ("git -C D:/x show origin/master:src/Foo.cs", "reading code or a log"),
    ("grep -n Foo D:/x/src/Foo.cs | head", "reading code or a log"),
    ("tail -5 D:/x/test.log", "reading code or a log"),
    ("gh api repos/o/r/contents/src/A.cs --jq .content", "reading code or a log"),
    ("git -C D:/x grep -n Foo", "locating code"),
    ("python -I D:/scratch/x.py", "an unregistered script"),
    ("sh D:/x/cascade.sh", "an unregistered script"),
    ("sed -i s/a/b/ D:/loop/notes.md", "editing a file"),
    ("curl -X POST https://example.com/hook", "outside an orchestrator's commands"),
    ("gh pr review 12 --approve", "outside an orchestrator's commands"),
    ("D:/x/bin/Tool.exe emit out", "outside an orchestrator's commands"),
    ("rm -rf D:/x", "deleting a folder or a source file"),
    ("""node -e "require('fs').writeFileSync('a.cs','')" """, "an inline script"),
    ("node D:/scratch/sum.js", "an unregistered script"),
    ("jq . D:/x/build.log", "reading code or a log"),
]


class CommandRules(unittest.TestCase):
    def test_orchestrator_commands_are_allowed(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertIsNone(guard.hands_on_bash(command, TOOLS))

    def test_hands_on_commands_are_refused_with_their_kind(self):
        for command, kind in REFUSED:
            with self.subTest(command=command):
                found = guard.hands_on_bash(command, TOOLS)
                self.assertIsNotNone(found)
                self.assertIn(kind, found[0])

    def test_edits_and_reads(self):
        self.assertIsNotNone(guard.hands_on_edit(r"D:\Worktrees\x\src\Foo.cs"))
        self.assertIsNotNone(guard.hands_on_edit("D:/Worktrees/x/tools/status.py"))
        self.assertIsNone(guard.hands_on_edit("D:/Worktrees/x/loop.md"))
        self.assertIsNotNone(guard.hands_on_read("Read", {"file_path": "D:/x/src/Foo.cs"}))
        self.assertIsNone(guard.hands_on_read("Read", {"file_path": "D:/x/report.md"}))
        self.assertIsNotNone(guard.hands_on_read("Grep", {"pattern": "Foo", "output_mode": "content"}))
        self.assertIsNone(guard.hands_on_read("Grep", {"pattern": "Foo"}))
        self.assertIsNone(guard.hands_on_read("Grep", {"pattern": "Foo", "output_mode": "content", "path": "D:/x", "glob": "**/*.md"}))
        self.assertIsNone(guard.hands_on_read("Read", {"file_path": r"D:\loop\tools\status.py"}, TOOLS))


class HooksAndState(unittest.TestCase):
    SESSION = "00000000-0000-4000-8000-00000000e2e0"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = self.temp.name.replace("\\", "/")
        self.home, self.agents, self.state = root + "/home", root + "/agents", root + "/state"
        self.rules = self.state + "/AGENT-RULES.md"
        self.transcript = root + f"/project/{self.SESSION}.jsonl"
        os.makedirs(self.agents)
        os.makedirs(os.path.dirname(self.transcript) + f"/{self.SESSION}/subagents")
        for role, model, effort in (("keeper", "sonnet", "high"), ("implementer", "opus", "high")):
            with open(f"{self.agents}/{role}.md", "w", encoding="utf-8") as f:
                f.write(f"---\nname: {role}\nmodel: {model}\neffort: {effort}\n---\nbody\n")
        self.write_transcript(self.transcript, 100_000, 130_000)
        self.env = {**os.environ, "ORCHESTRATOR_HOME": self.home, "ORCHESTRATOR_AGENTS": self.agents}
        self.count = 0

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def write_transcript(path, *windows):
        with open(path, "w", encoding="utf-8") as f:
            for tokens in windows:
                f.write(json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": tokens}, "content": []}}) + "\n")

    def orch(self, *args):
        out = subprocess.run([sys.executable, "-I", ORCH, *args], capture_output=True, text=True, encoding="utf-8", env=self.env)
        return (out.stdout + out.stderr).strip()

    def hook(self, event, session=None, **fields):
        payload = {"session_id": session or self.SESSION, "hook_event_name": event, "transcript_path": self.transcript, "effort": {"level": "high"}, **fields}
        out = subprocess.run([sys.executable, "-I", os.path.join(HERE, "guard.py")], input=json.dumps(payload), capture_output=True,
                             text=True, encoding="utf-8", env=self.env)
        self.assertEqual("", out.stderr.strip())
        return out.stdout.strip()

    def bash(self, command, **more):
        return self.hook("PreToolUse", tool_name="Bash", tool_input={"command": command}, tool_use_id="t-bash", **more)

    def dispatch(self, **tool_input):
        self.count += 1
        tool_input.setdefault("name", f"agent-{self.count}")
        return self.hook("PreToolUse", tool_name="Agent", tool_input=tool_input, tool_use_id=f"t-{self.count}"), f"t-{self.count}", tool_input["name"]

    def brief(self, role=None):
        return (f"Follow {self.agents}/{role}.md\n" if role else "") + f"Follow {self.rules}\nTicket T-1."

    def stop(self, tool_use_id, name, report):
        base = os.path.dirname(self.transcript) + f"/{self.SESSION}/subagents/agent-{tool_use_id}"
        self.write_transcript(base + ".jsonl", 50_000)
        with open(base + ".meta.json", "w", encoding="utf-8") as f:
            json.dump({"toolUseId": tool_use_id, "name": name, "description": name}, f)
        return self.hook("SubagentStop", agent_id=f"a-{tool_use_id}", agent_type="keeper", agent_transcript_path=base + ".jsonl", last_assistant_message=report)

    def turn_on(self, session=None):
        return self.orch("on", session or self.SESSION, "e2e", "--dir", self.state, "--goal", "prove the guard", "--rules", self.rules)

    def test_a_session_without_a_marker_is_left_alone(self):
        self.assertEqual("", self.bash("dotnet test x"))
        self.assertEqual("", self.hook("UserPromptSubmit", prompt="fix the failing test"))
        self.assertIn("load the `orchestrator` skill", self.hook("UserPromptSubmit", prompt="You are the orchestrator of the evals loop"))
        self.assertEqual("", self.hook("UserPromptSubmit", prompt="<task-notification>the orchestrator agent finished</task-notification>"))
        self.assertEqual("", self.hook("UserPromptSubmit", prompt="Run the orchestrate skill's tick for rdmst-6409."),
                         "a prompt for the older orchestrate skill is not one for this role")

    def test_on_prints_the_card_and_the_guard_holds_the_line(self):
        out = self.turn_on()
        self.assertIn("You are the orchestrator of **e2e**", out)
        self.assertNotIn("{{", out)
        self.assertIn("runner agent", self.bash("dotnet test x"))
        self.assertIn("window: 130k = 100k fixed + 30k of work", self.orch("status", "e2e"))
        self.assertEqual("", self.bash("gh pr view 12 --json state"))
        self.assertEqual("", self.bash("dotnet test x", agent_id="a1", agent_type="implementer"))
        self.assertEqual("", self.bash("dotnet test x", session="11111111-1111-4111-8111-111111111111"))
        self.assertIn("implementer agent", self.hook("PreToolUse", tool_name="Edit", tool_input={"file_path": "D:/x/src/Foo.cs"}))
        self.assertEqual("", self.hook("PreToolUse", tool_name="Edit", tool_input={"file_path": "D:/x/loop.md"}))
        self.assertIn("Explore agent", self.hook("PreToolUse", tool_name="Read", tool_input={"file_path": "D:/x/src/Foo.cs"}))
        self.assertEqual("", self.hook("PreToolUse", tool_name="Read", tool_input={"file_path": "D:/x/report.md"}))
        self.assertIn("unregistered script", self.bash("python -I D:/scratch/x.py"))
        self.assertIn("Orchestrator mode is on (e2e)", self.hook("UserPromptSubmit", prompt="status?"))

    def test_a_pass_lets_one_refused_call_through(self):
        self.turn_on()
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "ok, run that  test yourself this once"}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "edit the file yourself please"}]}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": "<task-notification>build it yourself now</task-notification>"}}) + "\n")
        self.assertIn('"deny"', self.bash("dotnet test x"))
        for not_his in ("edit the file yourself please", "build it yourself now", "Eduardo said to do it", "run that"):
            self.assertIn("no pass", self.orch("pass", self.SESSION, not_his))
        self.assertIn('"deny"', self.bash("dotnet test x"))
        self.assertIn("goes through once", self.orch("pass", self.SESSION, "Run that test yourself"))
        self.assertEqual("", self.bash("dotnet test x"))
        self.assertIn('"deny"', self.bash("dotnet test x"))

    def test_a_short_pass_quote_must_be_the_latest_typed_message(self):
        self.turn_on()
        self.bash("dotnet test x")
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "Approve it"}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "Go ahead"}]}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": "go on, fix it"}}) + "\n")
        self.assertIn("no pass", self.orch("pass", self.SESSION, "Approve it"))
        self.assertIn("no pass", self.orch("pass", self.SESSION, "Go ahead"))
        self.assertIn("no pass", self.orch("pass", self.SESSION, "fix"))
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "  Approve   it \n"}}) + "\n")
        self.assertIn("goes through once", self.orch("pass", self.SESSION, "approve it"))
        self.assertIn("goes through once", self.orch("pass", self.SESSION, "go on, fix it"))

    def test_a_dispatch_names_a_role_with_its_model_and_the_rules(self):
        self.turn_on()
        self.assertIn("fork carries", self.dispatch(subagent_type="fork", prompt=self.brief())[0])
        self.assertIn("names no role", self.dispatch(subagent_type="general-purpose", model="opus", effort="high", prompt=self.brief())[0])
        self.assertIn("model sonnet, effort high", self.dispatch(subagent_type="general-purpose", model="opus", effort="high", prompt=self.brief("keeper"))[0])
        self.assertEqual("", self.dispatch(subagent_type="general-purpose", model="sonnet", effort="high", prompt=self.brief("keeper"))[0])
        self.assertEqual("", self.dispatch(subagent_type="keeper", prompt=self.brief())[0])
        self.assertIn("implementer role runs on model opus", self.dispatch(subagent_type="implementer", model="sonnet", prompt=self.brief())[0])
        self.assertIn("  agent-5: keeper sonnet/high", self.orch("status", "e2e"))
        self.assertIn("does not open with", self.dispatch(subagent_type="keeper", prompt="Merge it.")[0])
        self.assertIn("would run on your model", self.dispatch(subagent_type="koda:security-reviewer", prompt=self.brief())[0])
        self.assertEqual("", self.dispatch(subagent_type="Explore", prompt="find Foo")[0])
        self.assertIn("agents running: 3", self.orch("status", "e2e"))

    def test_an_outcome_given_by_name_closes_the_claim_that_is_still_open_when_two_dispatches_share_the_name(self):
        self.turn_on()
        _, first_id, name = self.dispatch(subagent_type="keeper", prompt=self.brief())
        _, second_id, _ = self.dispatch(subagent_type="keeper", prompt=self.brief(), name=name)
        self.stop(second_id, name, "RESULT: blocked\nTICKET: T-1")
        self.orch("outcome", "e2e", name, "blocked", "--ticket", "T-1")
        self.stop(first_id, name, "RESULT: done\nTICKET: T-1")
        self.assertIn(f"to check and record (1): {name} claims done", self.orch("status", "e2e"))
        self.orch("outcome", "e2e", name, "done", "--ticket", "T-1")
        self.assertNotIn("to check and record", self.orch("status", "e2e"))

    def test_a_result_block_is_a_claim_until_the_outcome_is_recorded(self):
        self.turn_on()
        _, tool_use_id, name = self.dispatch(subagent_type="keeper", prompt=self.brief())
        self.stop(tool_use_id, name, "Merged.\n\nRESULT: done\nTICKET: T-1\nEVIDENCE: abc\nOPEN: none")
        self.assertIn(f"to check and record (1): {name} claims done", self.orch("status", "e2e"))
        self.orch("outcome", "e2e", name, "done", "--ticket", "T-1")
        self.assertNotIn("to check and record", self.orch("status", "e2e"))
        _, tool_use_id, name = self.dispatch(subagent_type="keeper", prompt=self.brief())
        self.stop(tool_use_id, name, "I merged it.")
        self.assertIn(f"finished with no RESULT block, to check and record (1): {name}", self.orch("status", "e2e"))

    def test_dispatch_waits_for_unrecorded_outcomes(self):
        self.turn_on()
        for _ in range(4):
            _, tool_use_id, name = self.dispatch(subagent_type="keeper", prompt=self.brief())
            self.stop(tool_use_id, name, "RESULT: done\nTICKET: T-1")
        held = self.dispatch(subagent_type="keeper", prompt=self.brief())[0]
        self.assertIn("4 finished agents have no outcome recorded", held)
        self.assertIn("DISPATCH HELD", self.orch("status", "e2e"))
        self.orch("outcome", "e2e", "agent-1", "done")
        self.assertEqual("", self.dispatch(subagent_type="keeper", prompt=self.brief())[0])

    def test_dispatch_waits_for_a_due_retro_and_a_retro_ends_in_a_file(self):
        self.turn_on()
        for _ in range(30):
            self.assertEqual("", self.dispatch(subagent_type="keeper", prompt=self.brief())[0])
        self.assertIn("A retro is due", self.dispatch(subagent_type="keeper", prompt=self.brief())[0])
        report = self.orch("retro", "e2e")
        self.assertIn("own calls:", report)
        self.assertIn("refused calls: 1", report)
        self.assertEqual("", self.dispatch(subagent_type="keeper", prompt=self.brief())[0])
        self.assertIn("a retro's change lives in a file", self.orch("retro-done", "e2e", "be more careful"))
        self.assertIn("does not exist", self.orch("retro-done", "e2e", "tightened", "--file", self.state + "/missing.md"))
        changed = self.state + "/dispatch-notes.md"
        time.sleep(1.1)
        with open(changed, "w", encoding="utf-8") as f:
            f.write("keeper takes clean conflicts\n")
        self.assertIn("retro recorded", self.orch("retro-done", "e2e", "keeper takes clean conflicts", "--file", changed))
        self.assertEqual("", self.dispatch(subagent_type="keeper", prompt=self.brief())[0])
        self.assertIn("retro recorded", self.orch("retro-done", "e2e", "nothing to change: 1 dispatch, 0 refused"))

    def test_a_new_session_of_the_orchestration_reports_the_agents_the_old_one_lost(self):
        self.turn_on()
        _, tool_use_id, name = self.dispatch(subagent_type="keeper", prompt=self.brief())
        base = os.path.dirname(self.transcript) + f"/{self.SESSION}/subagents/agent-x"
        with open(base + ".jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Merged master, running the tests now."}]}}) + "\n")
        with open(base + ".meta.json", "w", encoding="utf-8") as f:
            json.dump({"toolUseId": tool_use_id, "name": name}, f)
        self.orch("ticket", "e2e", "T-1", "queued", "--title", "first")
        other = "00000000-0000-4000-8000-00000000e2e1"
        resumed = self.orch("on", other, "e2e")
        self.assertIn("prove the guard", resumed)
        self.assertIn("AGENT-RULES.md", resumed)
        self.assertIn("lost with their session (1)", resumed)
        self.assertIn("running the tests now", resumed)
        self.assertIn("queued 1", resumed)
        self.assertEqual("", self.bash("dotnet test x"))
        self.assertIn('"deny"', self.bash("dotnet test x", session=other))

    def test_a_compaction_keeps_the_agents_and_a_resume_or_a_clear_reports_them(self):
        self.turn_on()
        _, _, name = self.dispatch(subagent_type="keeper", prompt=self.brief())
        self.assertIn("agents running: 1", self.hook("SessionStart", source="compact"))
        cleared = self.hook("SessionStart", source="clear", session="00000000-0000-4000-8000-00000000e2e2")
        self.assertIn("orchestrator of e2e before the clear", cleared)
        self.assertEqual("", self.hook("SessionStart", source="startup", session="00000000-0000-4000-8000-00000000e2e2"))
        resumed = self.hook("SessionStart", source="resume")
        self.assertIn("agents running: 0", resumed)
        self.assertIn(f"lost with their session (1)", resumed)
        self.assertIn(name, resumed)

    def test_tickets_tools_and_the_card_after_a_compaction(self):
        self.turn_on()
        self.orch("ticket", "e2e", "T-1", "queued", "--title", "first ticket")
        self.orch("ticket", "e2e", "T-2", "waiting-eduardo", "--note", "merge or wait?")
        self.orch("ticket", "e2e", "T-1", "done")
        self.orch("ticket", "e2e", "T-3", "queued", "--title", "third")
        status = self.orch("status", "e2e")
        for expected in ("queued 1", "waiting-eduardo 1", "done 1", "dispatch now: 1 queued", "merge or wait?"):
            self.assertIn(expected, status)
        self.assertIn("history:", self.orch("show", "e2e", "T-1"))
        tool = self.state + "/status.py"
        with open(tool, "w", encoding="utf-8") as f:
            f.write("print('ok')\n")
        self.assertIn("unregistered script", self.bash(f"python -I {tool}"))
        self.assertIn("registered", self.orch("allow", "e2e", tool))
        self.assertEqual("", self.bash(f"python -I {tool}"))
        self.assertIn("a tool is", self.orch("allow", "e2e", "dotnet"))
        start = self.hook("SessionStart", source="compact")
        self.assertIn("Orchestrator role card", start)
        self.assertIn("tickets:", start)
        with open(self.state + "/state.jsonl", encoding="utf-8") as f:
            self.assertIn('"kind": "card", "source": "compact"', f.read())
        self.assertIn("agents running: 0", start)
        self.orch("off", self.SESSION)
        self.assertEqual("", self.bash("dotnet test x"))
        self.assertIn("e2e: prove the guard", self.orch("status", "e2e"))
        self.assertIn("no orchestration state", self.orch("status", "nope"))

    def test_on_keeps_the_repository_whose_open_pull_requests_status_checks(self):
        self.orch("on", self.SESSION, "e2e", "--dir", self.state, "--repo", "D:\\x\\Repo")
        with open(self.state + "/orchestration.json", encoding="utf-8") as f:
            self.assertEqual("D:/x/Repo", json.load(f)["repo"])


    def code(self, *args):
        out = subprocess.run([sys.executable, "-I", ORCH, *args], capture_output=True, text=True, encoding="utf-8", env=self.env)
        return out.returncode, out.stdout.strip()

    def test_changed_prints_nothing_and_exits_1_right_after_a_status(self):
        self.turn_on()
        self.orch("status", "e2e")
        self.assertEqual((1, ""), self.code("changed", "e2e"))

    def test_changed_reports_a_new_claim_until_a_status_shows_it_and_does_not_mark_it_seen(self):
        self.turn_on()
        self.orch("status", "e2e")
        _, tool_use_id, name = self.dispatch(subagent_type="keeper", prompt=self.brief())
        self.stop(tool_use_id, name, "RESULT: done\nTICKET: T-1")
        for _ in range(2):
            self.assertEqual((0, f"WATCH claim: {name} claims done"), self.code("changed", "e2e"))
        self.orch("status", "e2e")
        self.assertEqual((1, ""), self.code("changed", "e2e"))

    def test_a_watched_file_is_reported_once_it_holds_a_line_done_and_dropped_when_status_reports_it(self):
        self.turn_on()
        path = self.state + "/run.status"
        with open(path, "w", encoding="utf-8") as f:
            f.write("ModelTests=0\n")
        self.assertIn("watching", self.orch("watch-file", "e2e", path))
        self.orch("status", "e2e")
        self.assertEqual((1, ""), self.code("changed", "e2e"))
        with open(path, "a", encoding="utf-8") as f:
            f.write("DONE\n")
        self.assertEqual((0, f"WATCH file {path} holds DONE"), self.code("changed", "e2e"))
        self.assertEqual((0, f"WATCH file {path} holds DONE"), self.code("changed", "e2e"))
        self.assertIn(f"watched file holds DONE: {path}", self.orch("status", "e2e"))
        self.assertEqual((1, ""), self.code("changed", "e2e"))

    def test_the_pull_request_lines_of_the_changes_command_are_added_and_other_output_is_ignored(self):
        self.turn_on()
        stub = self.state + "/stub.py"
        with open(stub, "w", encoding="utf-8") as f:
            f.write("print('noise')\nprint('WATCH M#1 review REVIEW_REQUIRED -> APPROVED')\n")
        config = orch.config_of(self.state)
        orch.write_config(self.state, {**config, "changes_cmd": f"python -I {stub}"})
        self.orch("status", "e2e")
        self.assertEqual((0, "WATCH M#1 review REVIEW_REQUIRED -> APPROVED"), self.code("changed", "e2e"))

    def test_wait_change_returns_the_lines_at_the_first_change_and_exits_2_at_the_maximum(self):
        self.turn_on()
        path = self.state + "/run.status"
        self.orch("watch-file", "e2e", path)
        self.orch("status", "e2e")
        self.assertEqual((2, ""), self.code("wait-change", "e2e", "--every", "1", "--max", "1"))
        with open(path, "w", encoding="utf-8") as f:
            f.write("DONE\n")
        self.assertEqual((0, f"WATCH file {path} holds DONE\nfile {path}:\n  DONE"), self.code("wait-change", "e2e", "--every", "1", "--max", "9"))

    def test_wait_change_sleeps_between_runs_and_never_past_the_maximum(self):
        self.turn_on()
        slept, now = [], [0.0]
        found = orch.wait_change(self.state, 300, 700, sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)), clock=lambda: now[0])
        self.assertIsNone(found)
        self.assertEqual([300, 300, 100], slept)

    def test_changed_stays_silent_on_a_claim_whose_outcome_is_recorded(self):
        self.turn_on()
        self.orch("status", "e2e")
        _, tool_use_id, name = self.dispatch(subagent_type="keeper", prompt=self.brief())
        self.stop(tool_use_id, name, "RESULT: done\nTICKET: T-1")
        self.assertEqual((0, f"WATCH claim: {name} claims done"), self.code("changed", "e2e"))
        self.orch("outcome", "e2e", name, "done")
        self.assertEqual((1, ""), self.code("changed", "e2e"))

    def stubs(self, changes, lines):
        config = orch.config_of(self.state)
        stub = self.state + "/changes_stub.py"
        with open(stub, "w", encoding="utf-8") as f:
            f.write("print(" + repr(changes) + ")\n")
        lines_stub = self.state + "/lines_stub.py"
        with open(lines_stub, "w", encoding="utf-8") as f:
            f.write("import sys\nprint('keys ' + sys.argv[1])\n" + "".join(f"print({row!r})\n" for row in lines))
        orch.write_config(self.state, {**config, "changes_cmd": f"python -I {stub}", "lines_cmd": f"python -I {lines_stub}"})

    def test_wait_change_prints_the_status_lines_of_the_pull_requests_it_named_after_the_watch_lines(self):
        self.turn_on()
        self.stubs("WATCH M#4 review REVIEW_REQUIRED -> APPROVED", ["M#4 ready MERGEABLE aaaaaaaaa APPROVED threads=1 failed=0 pending=0",
                                                                    "  thread PRRT_1 someone a.cs:3 'fix it'"])
        self.orch("status", "e2e")
        code, out = self.code("wait-change", "e2e", "--every", "1", "--max", "9")
        self.assertEqual(0, code)
        self.assertEqual(["WATCH M#4 review REVIEW_REQUIRED -> APPROVED", "keys M#4",
                          "M#4 ready MERGEABLE aaaaaaaaa APPROVED threads=1 failed=0 pending=0", "  thread PRRT_1 someone a.cs:3 'fix it'"],
                         out.splitlines())
        self.assertEqual((0, "WATCH M#4 review REVIEW_REQUIRED -> APPROVED"), self.code("changed", "e2e"), "changed prints only the WATCH lines")

    def test_wait_change_prints_the_content_of_a_watched_file_that_gained_done(self):
        self.turn_on()
        path = self.state + "/run.status"
        self.orch("watch-file", "e2e", path)
        self.orch("status", "e2e")
        with open(path, "w", encoding="utf-8") as f:
            f.write("ModelTests=0\nFAILED=0\nDONE\n")
        code, out = self.code("wait-change", "e2e", "--every", "1", "--max", "9")
        self.assertEqual((0, [f"WATCH file {path} holds DONE", f"file {path}:", "  ModelTests=0", "  FAILED=0", "  DONE"]), (code, out.splitlines()))

    HEAD = "a" * 40

    def fake_gh(self, head):
        """A `gh` that answers `pr view` with a fixed PR, so no call reaches GitHub."""
        self.fake_gh_reply('{"number":7,"url":"https://github.com/o/r/pull/7","headRefOid":"' + head + '"}')

    def fake_gh_reply(self, reply):
        """A `gh` that prints this JSON for every call."""
        windows = sys.platform == "win32"
        path = f"{self.temp.name}/gh.{'cmd' if windows else 'sh'}".replace("\\", "/")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"@echo {reply}\n" if windows else f"#!/bin/sh\necho '{reply}'\n")
        os.chmod(path, 0o755)
        self.env["ORCHESTRATOR_GH"] = path

    def review_report(self):
        path = f"{self.temp.name}/review.md"
        with open(path, "w", encoding="utf-8") as f:
            f.write("verdict: no blocking finding\n")
        return path

    def test_gh_pr_ready_is_refused_until_a_review_of_the_current_head_is_recorded(self):
        self.turn_on()
        self.fake_gh(self.HEAD)
        refused = self.bash("gh pr ready 7 --repo o/r")
        self.assertIn('"deny"', refused)
        self.assertIn("reviewed <name> o/r 7 " + self.HEAD, refused)
        self.assertIn("no review is recorded for o/r#7", refused)
        self.assertIn('"deny"', self.bash("gh pr view 7 --repo o/r && gh pr ready 7 --repo o/r"))
        self.assertIn("review recorded: o/r#7 head " + "a" * 9, self.orch("reviewed", "e2e", "o/r", "7", self.HEAD, "--report", self.review_report()))
        self.assertEqual("", self.bash("gh pr ready 7 --repo o/r"))
        self.fake_gh("b" * 40)
        moved = self.bash("gh pr ready 7 --repo o/r")
        self.assertIn('"deny"', moved)
        self.assertIn("current head " + "b" * 9, moved)

    def test_a_review_of_another_pr_or_repository_does_not_open_the_gate(self):
        self.turn_on()
        self.fake_gh(self.HEAD)
        report = self.review_report()
        self.orch("reviewed", "e2e", "o/r", "8", self.HEAD, "--report", report)
        self.orch("reviewed", "e2e", "o/other", "7", self.HEAD, "--report", report)
        self.assertIn('"deny"', self.bash("gh pr ready 7"))

    def test_undo_and_other_pr_commands_are_untouched_by_the_ready_gate(self):
        self.turn_on()
        self.env["ORCHESTRATOR_GH"] = f"{self.temp.name}/no-such-gh"
        for command in ("gh pr ready 7 --undo --repo o/r", "gh pr ready --undo 7", "gh pr view 7 --json state", "gh pr merge 7 --squash",
                        'gh pr comment 7 --body "gh pr ready 7"'):
            self.assertEqual("", self.bash(command), command)

    def test_a_ready_call_that_cannot_be_checked_is_refused_and_a_pass_lets_it_through_once(self):
        self.turn_on()
        self.env["ORCHESTRATOR_GH"] = f"{self.temp.name}/no-such-gh"
        self.assertIn("could not be checked", self.bash("gh pr ready 7"))
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "mark that one ready yourself"}}) + "\n")
        self.assertIn("goes through once", self.orch("pass", self.SESSION, "mark that one ready yourself"))
        self.assertEqual("", self.bash("gh pr ready 7"))
        self.assertIn('"deny"', self.bash("gh pr ready 7"))

    def test_reviewed_needs_a_repository_a_sha_and_a_report_file(self):
        self.turn_on()
        report = self.review_report()
        self.assertIn("owner>/<name", self.orch("reviewed", "e2e", "repo", "7", self.HEAD, "--report", report))
        self.assertIn("7 to 40 hex", self.orch("reviewed", "e2e", "o/r", "7", "xyz", "--report", report))
        self.assertIn("not a review report", self.orch("reviewed", "e2e", "o/r", "7", self.HEAD, "--report", f"{self.temp.name}/none.md"))
        self.assertIn("--report", self.orch("reviewed", "e2e", "o/r", "7", self.HEAD))

    def tickets(self, *rows):
        for row in rows:
            ticket_id, status, title = row[:3]
            more = [arg for key, value in zip(("--pr", "--note"), row[3:]) if value for arg in (key, value)]
            self.orch("ticket", "e2e", ticket_id, status, "--title", title, *more)

    def test_report_counts_the_build_steps_and_names_the_wave_by_what_it_does(self):
        self.turn_on()
        self.tickets(("b01-generator", "done", "Build 01-generator (D:/w/01.md)"),
                     ("b02-glossary", "done", "Build 02-glossary (D:/w/02.md)"),
                     ("b03-members-five", "ci", "Build 03-members-five-kinds (D:/w/03.md)"),
                     ("b14-statement-kinds", "review", "Build 14-statement-kind-table (D:/w/14.md); wave1 side, local on #2027"),
                     ("b04-transformer", "dispatched", "Build 04-members-transformer (D:/w/04.md)"),
                     ("b07-left-out", "queued", "Build 07-left-out-rules (D:/w/07.md)"),
                     ("b08-dropped", "dropped", "Build 08-transformers (D:/w/08.md)"),
                     ("fix-2027", "dispatched", "Fix round on the widgets PR"))
        out = self.orch("report", "e2e")
        self.assertIn("Progress: 2 of 6 build steps done; 2 in review or CI, 1 running, 1 queued.", out)
        self.assertIn("Wave: members five kinds (CI), statement kind table (review); running: members transformer.", out)
        self.assertIn("Needs you: nothing.", out)
        self.assertIn("Watching: nothing.", out)
        self.assertNotIn("fix-2027", out)

    def test_report_puts_his_decisions_under_needs_you_and_blockers_and_failed_checks_under_watching_with_no_pr_reference(self):
        self.turn_on()
        self.fake_gh_reply('{"statusCheckRollup":[{"conclusion":"FAILURE","name":"build"},{"conclusion":"SUCCESS","name":"lint"},'
                           '{"state":"ERROR","context":"sonar"}]}')
        self.tickets(("b01-generator", "ci", "Build 01-generator (D:/w/01.md)", "o/r#2052"),
                     ("drop-check", "waiting-eduardo", "Drop the reflection check", None,
                      "drop #2002's check or keep it? https://github.com/o/r/pull/2002 has the rows"),
                     ("pr-2002", "blocked", "Reflection-free check on OutSystems/OutSystems.ModelExtensions#2002", None,
                      "until the Model release that carries o/m#4557"))
        out = self.orch("report", "e2e")
        self.assertIn("Needs you:\n- Drop the reflection check: drop the PR's check or keep it? the PR has the rows", out)
        self.assertIn("- Reflection-free check on the PR: blocked, until the Model release that carries the PR", out)
        self.assertIn("- generator: 2 failed checks", out)
        self.assertNotRegex(out, r"#\d{3}|/pull/")

    def test_report_asks_eduardo_once_for_a_compact_once_the_window_is_over_and_the_wave_has_landed(self):
        self.write_transcript(self.transcript, 100_000, 230_000)
        self.turn_on()
        self.bash("gh pr view 12 --json state")
        self.tickets(("b03-members-five", "ci", "Build 03-members-five-kinds (D:/w/03.md)"))
        in_flight = self.orch("report", "e2e")
        self.assertIn("Watching:\n- Window over budget: state is recorded; a `/compact` is asked once the wave lands.", in_flight)
        self.assertIn("Needs you: nothing.", in_flight)
        self.tickets(("b03-members-five", "done", "Build 03-members-five-kinds (D:/w/03.md)"))
        landed = self.orch("report", "e2e")
        self.assertIn("Needs you:\n- Window over budget: a `/compact` would help; the work continues either way.", landed)

    def test_report_stays_under_150_words_on_a_full_orchestration(self):
        self.turn_on()
        statuses = ["done"] * 4 + ["ci"] * 3 + ["dispatched"] * 4 + ["queued"] * 9
        self.tickets(*[(f"b{n:02d}-step", status, f"Build {n:02d}-a-step-with-a-long-descriptive-name (D:/w/{n}.md)")
                       for n, status in enumerate(statuses, start=1)],
                     *[(f"held-{n}", "blocked", f"Held work number {n}", None, "waiting on a release " * 6) for n in range(8)])
        out = self.orch("report", "e2e")
        self.assertIn("Progress: 4 of 20 build steps done", out)
        self.assertLessEqual(len(out.split()), 150, out)

    def test_the_skills_own_scripts_are_tools_the_orchestrator_may_run_without_registering_them(self):
        self.turn_on()
        for name, args in (("pr_status.py", "OutSystems/OutSystems.Model"), ("jira_seed.py", "e2e --repo o/r RDMST-1")):
            with self.subTest(script=name):
                script = os.path.join(HERE, name).replace("\\", "/")
                self.assertEqual("", self.bash(f"python -I {script} {args}"))
                self.assertIn("unregistered script", self.bash(f"python -I D:/scratch/{name} {args}"))

    def test_status_records_the_time_of_the_tick(self):
        self.turn_on()
        self.orch("status", "e2e")
        with open(os.path.join(self.state, "last-tick.txt"), encoding="utf-8") as f:
            self.assertLess(time.time() - orch.epoch(f.read().strip()), 120)

    def test_a_status_command_naming_pr_status_adds_no_changes_or_lines_command(self):
        self.turn_on()
        orch.write_config(self.state, {**orch.config_of(self.state), "status_cmd": f"python -I {HERE}/pr_status.py o/r"})
        self.assertEqual("", orch.pr_changes_cmd(self.state))
        self.assertEqual("", orch.pr_status_cmd(self.state, ["M#1"]))


class Collisions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = self.temp.name.replace("\\", "/")
        self.git("init", "-q")
        master = self.commit({"hub.txt": "one\ntwo\nthree\nfour\nfive\n"})
        first = self.commit({"hub.txt": "one\nFIRST\nthree\nfour\nfive\n"}, master)
        second = self.commit({"hub.txt": "one\nSECOND\nthree\nfour\nfive\n"}, master)
        apart = self.commit({"hub.txt": "one\ntwo\nthree\nfour\nfive\n", "apart.txt": "x\n"}, master)
        on_first = self.commit({"hub.txt": "one\nFIRST\nthree\nfour\nFIVE\n"}, first)
        self.trunk = master
        self.prs = [{"number": number, "headRefOid": head, "headRefName": f"b{number}", "baseRefName": base, "mergeable": mergeable}
                    for number, head, base, mergeable in ((1, first, "master", "MERGEABLE"), (2, second, "master", "CONFLICTING"),
                                                          (3, apart, "master", "MERGEABLE"), (4, on_first, "b1", "MERGEABLE"))]

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args, text=None):
        identity = {key: "t" for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")} | {key: "t@t" for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL")}
        out = subprocess.run(["git", "-C", self.repo, *args], input=None if text is None else text.encode("utf-8"), capture_output=True,
                             env={**os.environ, **identity})
        self.assertEqual(0, out.returncode, out.stderr)
        return out.stdout.decode("utf-8").strip()

    def commit(self, files, *parents):
        entries = "".join(f"100644 blob {self.git('hash-object', '-w', '--stdin', text=text)}\t{name}\n" for name, text in files.items())
        return self.git("commit-tree", self.git("mktree", text=entries), "-m", "x", *[arg for parent in parents for arg in ("-p", parent)])

    def test_pairs_that_conflict_and_the_files_two_pull_requests_edit(self):
        pairs, shared, merged, _ = orch.collisions_of(self.repo, self.prs, self.trunk)
        self.assertEqual([(1, 2, ["hub.txt"]), (2, 4, ["hub.txt"])], pairs)
        self.assertEqual({"hub.txt": [1, 2]}, shared, "a pull request stacked on another that edits the file is not a second editor")
        self.assertEqual(6, len(merged))

    def test_a_pair_merged_at_an_earlier_status_is_not_merged_again(self):
        key = f"{self.prs[0]['headRefOid']} {self.prs[1]['headRefOid']} {self.trunk}"
        pairs, _, merged, _ = orch.collisions_of(self.repo, self.prs, self.trunk, {key: ["remembered.txt"]})
        self.assertEqual((1, 2, ["remembered.txt"]), pairs[0])
        self.assertEqual(["remembered.txt"], merged[key])

    def test_the_report_names_the_pull_request_to_merge_last(self):
        pairs, shared, _, _ = orch.collisions_of(self.repo, self.prs, self.trunk)
        report = "\n".join(orch.collision_report("Repo", self.prs, pairs, shared))
        self.assertIn("open PRs in Repo: 4; conflict with master: #2", report)
        self.assertIn("2 pair(s); #2 collides with 2: merge it after them, so it resolves once", report)
        self.assertIn("  #1 x #2: hub.txt", report)
        self.assertIn("  hub.txt: #1, #2", report)
        self.assertEqual(["open PRs in Repo: 1", "ready pairs: none conflict"], orch.collision_report("Repo", self.prs[2:3], [], {}))

    def test_every_conflicting_pair_of_ready_pull_requests_is_listed_in_full_and_drafts_are_left_out(self):
        pairs, _, _, _ = orch.collisions_of(self.repo, self.prs, self.trunk)
        ready = [{**pr, "isDraft": pr["number"] == 4} for pr in self.prs]
        self.assertEqual(["ready pairs: #1 x #2: hub.txt"], orch.ready_pair_lines(ready, pairs))
        drafts = [{**pr, "isDraft": pr["number"] != 3} for pr in self.prs]
        self.assertEqual(["ready pairs: none conflict"], orch.ready_pair_lines(drafts, pairs))

    def test_a_pair_is_merged_again_only_when_a_head_or_master_moved(self):
        _, _, merged, files = orch.collisions_of(self.repo, self.prs, self.trunk)
        calls = []
        original = orch.merge_pair
        orch.merge_pair = lambda *args: calls.append(args) or original(*args)
        try:
            pairs, _, again, _ = orch.collisions_of(self.repo, self.prs, self.trunk, merged, files)
            self.assertEqual([], calls)
            self.assertEqual(merged, again)
            self.assertEqual(2, len(pairs))
            moved = self.commit({"hub.txt": "one\ntwo\nthree\nfour\nfive\nsix\n"}, self.trunk)
            orch.collisions_of(self.repo, self.prs, moved, merged, files)
            self.assertEqual(6, len(calls), "master moved: every pair is read again")
        finally:
            orch.merge_pair = original

    def test_pending_learnings_are_counted_for_the_repository(self):
        learnings = self.repo + "/learnings"
        os.makedirs(learnings)
        with open(f"{learnings}/{os.path.basename(self.repo)}.pending.md", "w", encoding="utf-8") as f:
            f.write("- [2026-11-17] CLAUDE.md | add | a line | evidence: 6 calls\n\n- [2026-11-17] CLAUDE.md | remove | a line | evidence: stale\n")
        self.assertEqual(2, orch.pending_learnings(self.repo, learnings)[0])
        self.assertEqual(0, orch.pending_learnings(self.repo, self.repo + "/none")[0])


class IdleCapacity(unittest.TestCase):
    """A free slot and work nobody holds are the alarm: an orchestration that only moves on events sat at one agent of four for hours."""

    def tickets(self, *rows):
        return {row["id"]: row for row in rows}

    def test_free_slots_and_the_pull_requests_no_agent_holds_are_listed(self):
        tickets = self.tickets({"id": "b05", "status": "ci", "pr": "O/R#2078"},
                               {"id": "fix-2071", "status": "dispatched", "pr": "O/R#2071"},
                               {"id": "gone", "status": "done", "pr": "O/R#1"})
        lines = orch.idle_lines(tickets, [{"name": "fix-2071"}], slots=4, states={})
        self.assertEqual("IDLE: 3 free slots", lines[0])
        self.assertIn("  no agent holds: b05 (O/R#2078)", lines)
        self.assertFalse(any("fix-2071 (" in line for line in lines), "an agent named after the ticket holds its PR")
        self.assertFalse(any("gone" in line for line in lines), "a done ticket is not work")

    def test_an_agent_named_after_the_pull_request_holds_it(self):
        tickets = self.tickets({"id": "b16-pr", "status": "ci", "pr": "O/R#2071"})
        self.assertEqual([], [l for l in orch.idle_lines(tickets, [{"name": "ci-2071"}], slots=4, states={}) if "no agent holds" in l])

    def test_full_slots_print_no_alarm(self):
        tickets = self.tickets({"id": "b05", "status": "ci", "pr": "O/R#2078"})
        active = [{"name": f"a{i}"} for i in range(4)]
        self.assertEqual([], [l for l in orch.idle_lines(tickets, active, slots=4, states={}) if l.startswith("IDLE")])

    def test_an_approved_green_clean_pull_request_is_merge_now(self):
        tickets = self.tickets({"id": "sdk", "status": "ci", "pr": "O/R#2084"}, {"id": "b05", "status": "ci", "pr": "O/R#2078"})
        states = {"O/R#2084": {"reviewDecision": "APPROVED", "mergeStateStatus": "CLEAN", "isDraft": False, "state": "OPEN"},
                  "O/R#2078": {"reviewDecision": "REVIEW_REQUIRED", "mergeStateStatus": "BLOCKED", "isDraft": False, "state": "OPEN"}}
        lines = orch.idle_lines(tickets, [{"name": f"a{i}"} for i in range(4)], slots=4, states=states)
        self.assertIn("MERGE NOW: sdk (O/R#2084)", lines)
        self.assertFalse(any("2078" in l and "MERGE" in l for l in lines))

    def test_a_parked_ticket_wakes_on_its_pull_request_state_or_its_file(self):
        states = {"O/R#2071": {"state": "MERGED"}}
        self.assertTrue(orch.parked_ready({"until": "O/R#2071:MERGED"}, states))
        self.assertFalse(orch.parked_ready({"until": "O/R#2071:CLOSED"}, states))
        with tempfile.TemporaryDirectory() as temp:
            marker = os.path.join(temp, "done.txt")
            self.assertFalse(orch.parked_ready({"until": f"file:{marker}"}, states))
            with open(marker, "w", encoding="utf-8") as f:
                f.write("DONE" + chr(10))
            self.assertTrue(orch.parked_ready({"until": f"file:{marker}"}, states))

    def test_a_parked_ticket_is_not_work_until_it_wakes(self):
        tickets = self.tickets({"id": "b21", "status": "parked", "until": "O/R#2071:MERGED"}, {"id": "q", "status": "queued"})
        lines = orch.idle_lines(tickets, [], slots=4, states={})
        self.assertIn("  queued: q", lines)
        self.assertFalse(any("b21" in l for l in lines))

    def test_the_stop_check_refuses_while_slots_are_free_and_work_is_unheld(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(orch.idle_refusal(temp), "no idle record, no refusal")
            orch.write_cache(os.path.join(temp, "idle.json"), {"at": orch.now(), "free": 2, "items": ["b05 (O/R#2078)"]})
            self.assertIn("2 free slots", orch.idle_refusal(temp))
            orch.write_cache(os.path.join(temp, "idle.json"), {"at": orch.now(), "free": 0, "items": ["b05 (O/R#2078)"]})
            self.assertIsNone(orch.idle_refusal(temp))
            orch.write_cache(os.path.join(temp, "idle.json"), {"at": "2020-01-01T00:00:00Z", "free": 2, "items": ["x"]})
            self.assertIsNone(orch.idle_refusal(temp), "a stale idle record proves nothing")


def ago(minutes):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - minutes * 60))


def pull_request(threads=0, state="OPEN", checks="PENDING"):
    """One pull request as the GraphQL query of `orch.pr_states` returns it."""
    return {"state": state, "isDraft": False, "reviewDecision": "REVIEW_REQUIRED", "mergeStateStatus": "BLOCKED",
            "reviewThreads": {"nodes": [{"isResolved": False}] * threads + [{"isResolved": True}]},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": checks}}}]}}


def pr_state(threads=0, checks="PENDING"):
    """One pull request as `orch.pr_states` hands it to `idle_lines`."""
    return {"state": "OPEN", "isDraft": False, "reviewDecision": "REVIEW_REQUIRED", "mergeStateStatus": "BLOCKED",
            "unresolved": threads, "checks": checks}


class StateOnDisk(unittest.TestCase):
    """An orchestration turned on in a temporary home, with an agent log and a `gh` the test writes itself."""
    SESSION = "00000000-0000-4000-8000-0000000057a1"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = self.temp.name.replace("\\", "/")
        self.home, self.state = root + "/home", root + "/state"
        self.env = {**os.environ, "ORCHESTRATOR_HOME": self.home}
        self.gh_reply()
        self.run_orch("on", self.SESSION, "e2e", "--dir", self.state, "--goal", "g")
        self.watcher(os.getpid())

    def tearDown(self):
        self.temp.cleanup()

    def run_orch(self, *args):
        out = subprocess.run([sys.executable, "-I", ORCH, *args], capture_output=True, text=True, encoding="utf-8", env=self.env)
        return out.returncode, (out.stdout + out.stderr).strip()

    def status(self):
        return self.run_orch("status", "e2e")[1]

    def gh_reply(self, **prs):
        """A `gh` that answers every call with these pull requests of one repository, so no call reaches GitHub."""
        reply_path = os.path.join(self.temp.name, "gh-reply.json")
        with open(reply_path, "w", encoding="utf-8") as f:
            json.dump({"data": {"repository": prs}}, f)
        windows = sys.platform == "win32"
        path = os.path.join(self.temp.name, "gh." + ("cmd" if windows else "sh"))
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(f'@type "{reply_path}"\n' if windows else f"#!/bin/sh\ncat '{reply_path}'\n")
        os.chmod(path, 0o755)
        self.env["ORCHESTRATOR_GH"] = path

    def dispatched(self, name, minutes_ago):
        with open(os.path.join(self.state, "agents.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": ago(minutes_ago), "event": "dispatch", "tool_use_id": f"toolu_{name}", "name": name,
                                "type": "implementer", "model": "opus", "effort": "high"}) + "\n")

    def stopped(self, name, minutes_ago=1):
        with open(os.path.join(self.state, "agents.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": ago(minutes_ago), "event": "stop", "agent_id": f"a_{name}", "tool_use_id": f"toolu_{name}",
                                "name": name, "type": "implementer", "result": ""}) + "\n")

    def config(self, **values):
        orch.write_config(self.state, {**orch.config_of(self.state), **values})

    def watcher(self, pid, started=None, until=None):
        record = {"pid": pid, "started": started or orch.now(), "until": until or ago(-60)}
        orch.write_cache(os.path.join(self.state, "watcher.json"), record)

    def stop_hook(self):
        """What idle.json tells a Stop check: `orch.idle_refusal`, as a block decision. No Stop hook is registered in this fork."""
        reason = orch.idle_refusal(self.state)
        return {"decision": "block", "reason": reason} if reason else None


class StaleAgents(StateOnDisk):
    """An agent whose stop was lost stayed "running": on 26 Nov four of seven had ended hours earlier, so no slot looked free
    and neither the IDLE alarm nor the Stop hook fired."""

    def test_an_agent_idle_past_stale_minutes_is_not_counted_and_is_listed_on_its_own_line(self):
        self.dispatched("old-fix", 180)
        self.dispatched("new-fix", 5)
        out = self.status()
        self.assertIn("agents running: 1", out)
        self.assertIn("  new-fix:", out)
        self.assertNotIn("  old-fix:", out)
        self.assertIn("STALE (not counted): old-fix 180", out.splitlines())

    def test_stale_minutes_is_a_config_value(self):
        self.dispatched("old-fix", 180)
        self.config(stale_minutes=240)
        out = self.status()
        self.assertIn("agents running: 1", out)
        self.assertNotIn("STALE", out)

    def test_an_outcome_recorded_for_a_stale_agent_takes_it_off_the_list(self):
        self.dispatched("old-fix", 180)
        self.run_orch("outcome", "e2e", "old-fix", "done")
        out = self.status()
        self.assertIn("agents running: 0", out)
        self.assertNotIn("STALE", out)

    def test_stale_agents_free_their_slots_for_the_idle_alarm(self):
        for i in range(4):
            self.dispatched(f"gone-{i}", 200)
        self.run_orch("ticket", "e2e", "q1", "queued")
        self.assertIn("IDLE: 4 free slots", self.status())
        self.assertEqual("block", self.stop_hook()["decision"])


class ReviewThreads(StateOnDisk):
    """Four ready PRs held 14 unresolved review threads with no agent on them, and nothing raised an alarm."""

    def test_one_graphql_call_per_repository_counts_the_unresolved_threads_of_each_pull_request(self):
        calls = []

        def gh(command):
            calls.append(command)
            if 'owner:"O",name:"R"' in command[-1]:
                return json.dumps({"data": {"repository": {"p7": pull_request(2), "p8": pull_request(0)}}})
            return json.dumps({"data": {"repository": {"p1": pull_request(1, state="MERGED")}}})

        states = orch.pr_states(["O/R#7", "O/R#8", "P/Q#1"], gh=gh)
        self.assertEqual(2, len(calls), "one call per repository")
        self.assertIn("reviewThreads(first:100){nodes{isResolved}}", calls[0][-1])
        self.assertIn("p7: pullRequest(number:7)", calls[0][-1])
        self.assertEqual({"O/R#7": 2, "O/R#8": 0, "P/Q#1": 1}, {pr: s["unresolved"] for pr, s in states.items()})
        self.assertEqual("MERGED", states["P/Q#1"]["state"])
        self.assertEqual("BLOCKED", states["O/R#7"]["mergeStateStatus"])

    def test_status_prints_the_unresolved_threads_of_every_tracked_pull_request(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.run_orch("ticket", "e2e", "t8", "review", "--pr", "O/R#8")
        self.gh_reply(p7=pull_request(2), p8=pull_request(0))
        out = self.status().splitlines()
        self.assertIn("THREADS: t7 (O/R#7) 2 unresolved", out)
        self.assertFalse(any(line.startswith("THREADS: t8") for line in out), "no line for a PR with none")

    def test_changed_reports_a_rise_in_unresolved_threads_until_a_status_sees_it(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(2))
        self.status()
        self.assertEqual((1, ""), self.run_orch("changed", "e2e"))
        self.gh_reply(p7=pull_request(3))
        self.assertEqual((0, "WATCH threads t7 O/R#7 3"), self.run_orch("changed", "e2e"))
        self.assertEqual((0, "WATCH threads t7 O/R#7 3"), self.run_orch("changed", "e2e"), "changed marks nothing seen")
        self.status()
        self.assertEqual((1, ""), self.run_orch("changed", "e2e"))
        self.gh_reply(p7=pull_request(1))
        self.assertEqual((1, ""), self.run_orch("changed", "e2e"), "a resolved thread is no event")

    def test_a_seen_file_written_before_threads_were_counted_still_works(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        orch.write_cache(os.path.join(self.state, "watch-seen.json"), {"claims": [], "merge": [], "at": orch.now()})
        self.gh_reply(p7=pull_request(2))
        self.assertEqual((0, "WATCH threads t7 O/R#7 2"), self.run_orch("changed", "e2e"))


class ThreadsUnanswered(StateOnDisk):
    """A PR with unresolved threads and no agent holding it is work, whatever its ticket's status, unless a ticket naming it waits."""

    def test_unanswered_threads_show_in_the_idle_lines_for_every_open_status_that_names_no_wait(self):
        tickets = {t["id"]: t for t in ({"id": "c", "status": "ci", "pr": "O/R#1"}, {"id": "w", "status": "waiting-eduardo", "pr": "O/R#2"},
                                        {"id": "p", "status": "parked", "pr": "O/R#3"},
                                        {"id": "h", "status": "ci", "pr": "O/R#4"}, {"id": "n", "status": "ci", "pr": "O/R#5"})}
        states = {"O/R#1": pr_state(2), "O/R#2": pr_state(1), "O/R#3": pr_state(4), "O/R#4": pr_state(3), "O/R#5": pr_state(0)}
        lines = orch.idle_lines(tickets, [{"name": "fix-4"}], slots=4, states=states)
        self.assertEqual("IDLE: 3 free slots", lines[0])
        self.assertIn("  threads unanswered: c (O/R#1) 2, w (O/R#2) 1, p (O/R#3) 4", lines)
        self.assertFalse(any("O/R#4" in line for line in lines), "an agent named after the PR holds its threads")

    def test_status_writes_unanswered_threads_to_idle_json_and_the_stop_hook_blocks_on_them(self):
        self.run_orch("ticket", "e2e", "w", "waiting-eduardo", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(3))
        self.assertIn("  threads unanswered: w (O/R#7) 3", self.status().splitlines())
        record = orch.read_cache(os.path.join(self.state, "idle.json"))
        self.assertEqual(4, record["free"])
        self.assertTrue(any("w (O/R#7) 3" in item for item in record["items"]), record["items"])
        held = self.stop_hook()
        self.assertEqual("block", held["decision"])
        self.assertIn("w (O/R#7) 3", held["reason"])

    def test_with_no_free_slot_status_still_prints_the_threads_line(self):
        for i in range(4):
            self.dispatched(f"busy-{i}", 5)
        self.run_orch("ticket", "e2e", "c", "ci", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(2))
        out = self.status().splitlines()
        self.assertFalse(any(line.startswith("IDLE") for line in out))
        self.assertIn("THREADS: c (O/R#7) 2 unresolved", out)
        self.assertIsNone(self.stop_hook())


class WatcherStaysUp(StateOnDisk):
    """The watcher exited after one change and nobody restarted it, so two PRs failed CI for hours and nothing woke the orchestrator."""

    def test_wait_change_records_its_pid_while_it_runs_and_removes_the_record_on_exit(self):
        os.remove(os.path.join(self.state, "watcher.json"))
        process = subprocess.Popen([sys.executable, "-I", ORCH, "wait-change", "e2e", "--every", "1", "--max", "20"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env)
        try:
            record, deadline = {}, time.time() + 15
            while not record and time.time() < deadline:
                time.sleep(0.2)
                record = orch.read_cache(os.path.join(self.state, "watcher.json"))
            self.assertEqual(process.pid, record.get("pid"))
            self.assertIn("started", record)
            path = self.state + "/run.status"
            self.run_orch("watch-file", "e2e", path)
            with open(path, "w", encoding="utf-8") as f:
                f.write("DONE\n")
            process.wait(timeout=30)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()
        self.assertFalse(os.path.exists(os.path.join(self.state, "watcher.json")))


class CiFailures(StateOnDisk):
    """A PR whose checks fail with no agent holding it is work: two PRs sat red for hours as `ci` tickets nobody owned."""

    def test_the_rollup_state_of_the_head_commit_comes_from_the_same_query(self):
        calls = []

        def gh(command):
            calls.append(command)
            return json.dumps({"data": {"repository": {"p7": pull_request(0, checks="FAILURE")}}})

        self.assertEqual("FAILURE", orch.pr_states(["O/R#7"], gh=gh)["O/R#7"]["checks"])
        self.assertIn("statusCheckRollup{state}", calls[0][-1])

    def test_changed_reports_a_pull_request_whose_checks_turn_to_failure(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(0, checks="PENDING"))
        self.status()
        self.assertEqual((1, ""), self.run_orch("changed", "e2e"))
        self.gh_reply(p7=pull_request(0, checks="FAILURE"))
        self.assertEqual((0, "WATCH ci-failed t7 O/R#7"), self.run_orch("changed", "e2e"))
        self.status()
        self.assertEqual((1, ""), self.run_orch("changed", "e2e"), "a failure status has shown is no new event")

    def test_failing_checks_with_no_agent_are_unheld_work_for_every_open_status(self):
        tickets = {t["id"]: t for t in ({"id": "c", "status": "ci", "pr": "O/R#1"}, {"id": "w", "status": "waiting-eduardo", "pr": "O/R#2"},
                                        {"id": "h", "status": "ci", "pr": "O/R#3"}, {"id": "g", "status": "ci", "pr": "O/R#4"})}
        states = {"O/R#1": pr_state(checks="FAILURE"), "O/R#2": pr_state(checks="ERROR"), "O/R#3": pr_state(checks="FAILURE"),
                  "O/R#4": pr_state(checks="SUCCESS")}
        lines = orch.idle_lines(tickets, [{"name": "ci-3"}], slots=4, states=states)
        self.assertIn("  ci failing: c (O/R#1), w (O/R#2)", lines)
        self.assertFalse(any("O/R#3" in line for line in lines), "an agent named after the PR holds it")

    def test_status_writes_failing_checks_to_idle_json_and_the_stop_hook_blocks_on_them(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(0, checks="FAILURE"))
        self.assertIn("  ci failing: t7 (O/R#7)", self.status().splitlines())
        held = self.stop_hook()
        self.assertEqual("block", held["decision"])
        self.assertIn("t7 (O/R#7) ci failing", held["reason"])


class WaitingTicketHoldsItsPullRequest(StateOnDisk):
    """A PR whose open ticket waits on Eduardo, on another PR or on a condition is held: its threads and failing checks are no idle work.

    Model PR 4609 fired the Stop hook about 30 times while its only thread waited on Eduardo and its checks waited on another PR."""

    def idle(self):
        return orch.read_cache(os.path.join(self.state, "idle.json"))

    def test_a_ticket_that_waits_with_a_note_or_a_condition_holds_its_pull_requests_threads_and_checks(self):
        tickets = {t["id"]: t for t in ({"id": "w", "status": "waiting-eduardo", "pr": "O/R#1", "note": "his call"},
                                        {"id": "b", "status": "blocked", "pr": "O/R#2", "note": "waits on O/R#9"},
                                        {"id": "p", "status": "parked", "pr": "O/R#3", "until": "O/R#9:MERGED"},
                                        {"id": "n", "status": "waiting-eduardo", "pr": "O/R#4"},
                                        {"id": "c", "status": "ci", "pr": "O/R#5"})}
        states = {pr: pr_state(2, checks="FAILURE") for pr in ("O/R#1", "O/R#2", "O/R#3", "O/R#4", "O/R#5")}
        lines = orch.idle_lines(tickets, [], slots=4, states=states)
        self.assertIn("  threads unanswered: n (O/R#4) 2, c (O/R#5) 2", lines)
        self.assertIn("  ci failing: n (O/R#4), c (O/R#5)", lines)
        self.assertFalse([line for line in lines if any(pr in line for pr in ("O/R#1", "O/R#2", "O/R#3"))], lines)

    def test_any_open_ticket_naming_the_pull_request_holds_it_for_the_others(self):
        tickets = {t["id"]: t for t in ({"id": "w", "status": "waiting-eduardo", "pr": "O/R#1", "note": "his call"},
                                        {"id": "r", "status": "parked", "pr": "O/R#1"},
                                        {"id": "d", "status": "done", "pr": "O/R#2", "note": "landed"},
                                        {"id": "c", "status": "parked", "pr": "O/R#2"})}
        states = {"O/R#1": pr_state(1, checks="FAILURE"), "O/R#2": pr_state(1, checks="FAILURE")}
        lines = orch.idle_lines(tickets, [], slots=4, states=states)
        self.assertIn("  threads unanswered: c (O/R#2) 1", lines, "a closed ticket holds nothing")
        self.assertIn("  ci failing: c (O/R#2)", lines)
        self.assertFalse(any("O/R#1" in line for line in lines), lines)

    def test_waiting_on_eduardo_clears_idle_json_and_the_stop_hook_lets_the_turn_end(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(1, checks="FAILURE"))
        self.status()
        self.assertEqual(["t7 (O/R#7) 1 unresolved threads", "t7 (O/R#7) ci failing"], self.idle()["items"])
        self.run_orch("ticket", "e2e", "t7", "waiting-eduardo", "--note", "the thread asks him which name to keep")
        self.assertEqual((0, []), (self.idle()["free"], self.idle()["items"]))
        self.assertIsNone(self.stop_hook())
        self.assertFalse([l for l in self.status().splitlines() if l.startswith(("  threads unanswered", "  ci failing"))])
        self.assertIsNone(self.stop_hook())

    def test_parking_on_another_pull_request_clears_the_failing_checks_from_idle_json(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(0, checks="FAILURE"))
        self.status()
        self.assertEqual("block", self.stop_hook()["decision"])
        self.run_orch("ticket", "e2e", "t7", "parked", "--until", "O/R#9:MERGED")
        self.assertEqual([], self.idle()["items"])
        self.assertIsNone(self.stop_hook())

    def test_with_no_cached_states_a_ticket_that_starts_waiting_drops_its_pull_requests_items(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.run_orch("ticket", "e2e", "t8", "ci", "--pr", "O/R#8")
        cached = os.path.join(self.state, "pr-states.json")
        if os.path.exists(cached):
            os.remove(cached)
        orch.write_cache(os.path.join(self.state, "idle.json"), {"at": orch.now(), "free": 4,
                                                                 "items": ["t7 (O/R#7) 2 unresolved threads", "t8 (O/R#8) ci failing"]})
        self.run_orch("ticket", "e2e", "t7", "waiting-eduardo", "--note", "his call")
        self.assertEqual(["t8 (O/R#8) ci failing"], self.idle()["items"])


class IdleRefresh(StateOnDisk):
    """Only `status` wrote idle.json, so after a dispatch or an outcome the Stop hook still blocked on the list written before them."""

    def setUp(self):
        super().setUp()
        self.env["ORCHESTRATOR_AGENTS"] = self.temp.name.replace("\\", "/") + "/agents"

    def idle(self):
        return orch.read_cache(os.path.join(self.state, "idle.json"))

    def dispatch_hook(self, name):
        payload = {"session_id": self.SESSION, "hook_event_name": "PreToolUse", "transcript_path": "", "tool_name": "Agent",
                   "tool_use_id": f"toolu_{name}", "tool_input": {"subagent_type": "Explore", "name": name, "description": name, "prompt": "p"}}
        out = subprocess.run([sys.executable, "-I", os.path.join(HERE, "guard.py")], input=json.dumps(payload), capture_output=True,
                             text=True, encoding="utf-8", env=self.env)
        self.assertEqual(("", ""), (out.stdout.strip(), out.stderr.strip()), "the dispatch goes through")

    def test_a_dispatch_rewrites_idle_json_with_one_slot_fewer(self):
        self.run_orch("ticket", "e2e", "q1", "queued")
        self.status()
        self.assertEqual((4, ["q1"]), (self.idle()["free"], self.idle()["items"]))
        self.dispatch_hook("a0")
        self.assertEqual((3, ["q1"]), (self.idle()["free"], self.idle()["items"]))
        for name in ("a1", "a2", "a3"):
            self.dispatch_hook(name)
        self.assertEqual((0, []), (self.idle()["free"], self.idle()["items"]))
        self.assertIsNone(self.stop_hook(), "every slot is taken")

    def test_a_dispatch_named_after_a_pull_request_takes_its_threads_off_idle_json(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(2))
        self.status()
        self.assertEqual(["t7 (O/R#7) 2 unresolved threads"], self.idle()["items"])
        self.dispatch_hook("respond-7")
        self.assertEqual((0, []), (self.idle()["free"], self.idle()["items"]))

    def test_an_outcome_rewrites_idle_json_so_the_slot_it_frees_reaches_the_stop_hook(self):
        for i in range(4):
            self.dispatched(f"busy-{i}", 5)
        self.run_orch("ticket", "e2e", "q1", "queued")
        self.status()
        self.assertIsNone(self.stop_hook(), "no free slot")
        self.stopped("busy-0")
        self.run_orch("outcome", "e2e", "busy-0", "done")
        self.assertEqual((1, ["q1"]), (self.idle()["free"], self.idle()["items"]))
        self.assertEqual("block", self.stop_hook()["decision"])

    def test_a_ticket_call_rewrites_idle_json(self):
        self.status()
        self.assertEqual([], self.idle()["items"])
        self.run_orch("ticket", "e2e", "q1", "queued")
        self.assertEqual((4, ["q1"]), (self.idle()["free"], self.idle()["items"]))
        self.run_orch("ticket", "e2e", "q1", "parked", "--until", "file:x")
        self.assertEqual((0, []), (self.idle()["free"], self.idle()["items"]))

    def test_the_rewrite_reuses_the_pull_request_states_status_cached_and_makes_no_call(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.gh_reply(p7=pull_request(2))
        self.status()
        self.gh_reply()
        self.run_orch("ticket", "e2e", "q1", "queued")
        self.assertEqual(["t7 (O/R#7) 2 unresolved threads", "q1"], self.idle()["items"])

    def test_with_no_cached_states_the_rewrite_keeps_the_previous_items_still_unheld(self):
        self.run_orch("ticket", "e2e", "t7", "ci", "--pr", "O/R#7")
        self.run_orch("ticket", "e2e", "t8", "ci", "--pr", "O/R#8")
        cached = os.path.join(self.state, "pr-states.json")
        if os.path.exists(cached):
            os.remove(cached)
        orch.write_cache(os.path.join(self.state, "idle.json"), {"at": orch.now(), "free": 4,
                                                                 "items": ["t7 (O/R#7) 2 unresolved threads", "t8 (O/R#8) ci failing"]})
        self.dispatch_hook("fix-8")
        self.assertEqual((3, ["t7 (O/R#7) 2 unresolved threads"]), (self.idle()["free"], self.idle()["items"]))
        self.run_orch("ticket", "e2e", "t7", "done")
        self.assertEqual((0, []), (self.idle()["free"], self.idle()["items"]))


class RunningAfterAnInterimStop(StateOnDisk):
    """An agent that stops to wait on its own background work resumes by itself; its slot is not free until its outcome."""

    def test_running_puts_a_stopped_agent_back_in_its_slot_until_its_outcome(self):
        for i in range(4):
            self.dispatched(f"busy-{i}", 5)
        self.run_orch("ticket", "e2e", "q1", "queued")
        self.stopped("busy-0")
        self.assertIn("agents running: 3", self.status())
        self.assertEqual((0, "busy-0: running"), self.run_orch("running", "e2e", "busy-0"))
        out = self.status()
        self.assertIn("agents running: 4", out)
        self.assertIn("  busy-0:", out)
        self.assertNotIn("to check and record", out)
        self.assertNotIn("IDLE", out)
        self.assertIsNone(self.stop_hook())
        self.run_orch("outcome", "e2e", "busy-0", "done")
        self.assertIn("agents running: 3", self.status())
        self.assertEqual("block", self.stop_hook()["decision"])

    def test_a_later_stop_of_a_running_agent_asks_for_its_outcome_again(self):
        self.dispatched("busy-0", 5)
        self.stopped("busy-0", 3)
        self.run_orch("running", "e2e", "busy-0")
        self.stopped("busy-0", 0)
        out = self.status()
        self.assertIn("agents running: 0", out)
        self.assertIn("busy-0", out.split("to check and record", 1)[-1])

    def test_running_names_an_agent_the_log_knows(self):
        code, out = self.run_orch("running", "e2e", "nobody")
        self.assertNotEqual(0, code)
        self.assertIn("nobody", out)


if __name__ == "__main__":
    unittest.main()


class SeedFromJira(StateOnDisk):
    """`jira_seed.py` queues the sub-tasks the orchestrator's JQL call returned, unless a ticket or a PR already has them."""

    def gh_list(self, prs):
        reply_path = os.path.join(self.temp.name, "gh-list.json")
        with open(reply_path, "w", encoding="utf-8") as f:
            json.dump(prs, f)
        path = os.path.join(self.temp.name, "gh-list." + ("cmd" if sys.platform == "win32" else "sh"))
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(f'@type "{reply_path}"\n' if sys.platform == "win32" else f"#!/bin/sh\ncat '{reply_path}'\n")
        os.chmod(path, 0o755)
        self.env["ORCHESTRATOR_GH"] = path

    def seed(self, *issues):
        out = subprocess.run([sys.executable, "-I", os.path.join(HERE, "jira_seed.py"), "e2e", "--repo", "O/R", *issues],
                             capture_output=True, text=True, encoding="utf-8", env=self.env)
        return out.returncode, out.stdout

    def test_a_sub_task_with_no_ticket_and_no_open_or_merged_pr_is_queued_with_its_summary(self):
        self.gh_list([{"number": 7, "title": "RDMST-1 Fix the thing", "state": "OPEN"},
                      {"number": 8, "title": "RDMST-22 Other", "state": "MERGED"},
                      {"number": 9, "title": "RDMST-4 Abandoned", "state": "CLOSED"}])
        self.run_orch("ticket", "e2e", "RDMST-3", "dispatched")
        code, out = self.seed("RDMST-1=One", "RDMST-2=Two done", "RDMST-3=Three", "rdmst-4=Four")
        self.assertEqual(0, code, out)
        self.assertIn("RDMST-1: skipped, PR O/R#7 names it", out)
        self.assertIn("RDMST-2: queued", out)
        self.assertIn("RDMST-3: skipped, already a dispatched ticket", out)
        self.assertIn("RDMST-4: queued", out)
        tickets = orch.tickets_of(self.state)
        self.assertEqual(("queued", "Two done"), (tickets["RDMST-2"]["status"], tickets["RDMST-2"]["title"]))
        self.assertNotIn("RDMST-1", tickets)

    def test_a_dry_run_queues_nothing(self):
        self.gh_list([])
        code, out = self.seed("--dry-run", "RDMST-5=Five")
        self.assertEqual((0, "RDMST-5: would queue: Five\n"), (code, out))
        self.assertNotIn("RDMST-5", orch.tickets_of(self.state))


def pull(number=1, title="RDMST-1 Fix", draft=False, contexts=(), rollup="SUCCESS", threads=(), auto=False, review="APPROVED"):
    """One pull request as the GraphQL query of `pr_status.py` returns it."""
    return {"number": number, "title": title, "isDraft": draft, "headRefName": "b", "reviewDecision": review,
            "autoMergeRequest": {"enabledAt": "x"} if auto else None, "reviewThreads": {"nodes": [{"isResolved": r} for r in threads]},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": rollup, "contexts": {"nodes": list(contexts)}}}}]}}


class PrStatus(unittest.TestCase):
    AZURE = "https://dev.azure.com/OutSystemsRD/x/_build/results?buildId=1"

    def test_a_line_names_the_key_the_pr_its_state_ci_review_threads_and_auto_merge(self):
        pr = pull(4719, "RDMST-6409 A referrer count", threads=(False, True, False), auto=True)
        self.assertEqual("RDMST-6409 OutSystems/OutSystems.Model#4719 ready ci=SUCCESS review=APPROVED threads=2 automerge=on",
                         pr_status.line_of("OutSystems/OutSystems.Model", pr))

    def test_only_titles_that_start_with_an_rdmst_key_match(self):
        self.assertTrue(pr_status.KEY.match("RDMST-1 Fix"))
        self.assertTrue(pr_status.KEY.match("[RDMST-1] Fix"))
        self.assertIsNone(pr_status.KEY.match("Bump RDMST-1"))

    def test_model_extensions_ci_is_its_azure_checks_whether_status_contexts_or_check_runs(self):
        repo = pr_status.EXTENSIONS
        runs = [{"__typename": "CheckRun", "name": "OutSystems.ModelExtensions", "conclusion": "SUCCESS", "detailsUrl": self.AZURE},
                {"__typename": "CheckRun", "name": "OutSystems.ModelExtensions (Build)", "conclusion": "FAILURE", "detailsUrl": self.AZURE},
                {"__typename": "CheckRun", "name": "check-format", "conclusion": "SUCCESS", "detailsUrl": "https://github.com/x"}]
        self.assertEqual("432:FAILURE", pr_status.ci_of(repo, pull(contexts=runs, rollup="SUCCESS")))
        pending = [{"__typename": "CheckRun", "name": "OutSystems.ModelExtensions", "conclusion": None, "detailsUrl": self.AZURE}]
        self.assertEqual("432:PENDING", pr_status.ci_of(repo, pull(contexts=pending)))
        statuses = [{"__typename": "StatusContext", "context": "OutSystems.ModelExtensions", "state": "SUCCESS", "targetUrl": self.AZURE}]
        self.assertEqual("432:SUCCESS", pr_status.ci_of(repo, pull(contexts=statuses, rollup="FAILURE")))

    def test_model_ci_is_the_github_rollup(self):
        self.assertEqual("FAILURE", pr_status.ci_of("OutSystems/OutSystems.Model", pull(rollup="FAILURE")))
