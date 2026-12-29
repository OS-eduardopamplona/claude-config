import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROLLUP = Path(__file__).with_name("rollup.py")
MODEL = "claude-opus-5-5"
DOLLARS_PER_INPUT_TOKEN = 4.0 / 1_000_000
T0 = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=6)
ORCHESTRATOR = "local_0a000000-0000-4000-8000-000000000001"
WORKER = "local_0b000000-0000-4000-8000-000000000002"


def at(minute):
    return (T0 + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z")


def ms(minute):
    return int((T0 + timedelta(minutes=minute)).timestamp() * 1000)


def cli(n):
    return f"c0000000-0000-4000-8000-{n:012d}"


def prompt(minute, text):
    return {"type": "user", "timestamp": at(minute), "message": {"role": "user", "content": text}}


def peer(minute, body):
    wrapped = (f'Another Claude session sent a message:\n<cross-session-message from="{ORCHESTRATOR}" from-name="o">\n'
               f"{body}\n</cross-session-message>\n\nThis came from another Claude session.")
    return {**prompt(minute, wrapped), "isMeta": True, "origin": {"kind": "peer", "from": ORCHESTRATOR, "body": body}}


def reply(minute, dollars):
    return {"type": "assistant", "timestamp": at(minute), "requestId": f"req_{minute}",
            "message": {"id": f"msg_{minute}", "model": MODEL, "role": "assistant",
                        "content": [{"type": "text", "text": "ok"}],
                        "usage": {"input_tokens": round(dollars / DOLLARS_PER_INPUT_TOKEN), "output_tokens": 0}}}


def sample(minute, session, cli_id, cpu_s):
    return {"ts": at(minute), "interval_s": 60,
            "machine": {"cpu_pct_avg": 10, "cpu_pct_max": 20, "cores": 8, "mem_used_gb_max": 8, "mem_total_gb": 32},
            "sessions": [{"host_session": session, "cli_session": cli_id, "cpu_s": cpu_s, "rss_mb_max": 512,
                          "io_read_mb": 0, "io_write_mb": 0, "top": []}]}


class FakeHome:
    STORES = {"Claude-Data": Path("Claude-Data", "claude_x", "claude-code-sessions", "u", "o"),
              "Claude-3p": Path("Claude-3p", "claude-code-sessions", "u", "o")}

    def __init__(self, root):
        self.root = Path(root)

    def transcript(self, cli_id, entries):
        path = self.root / ".claude" / "projects" / "C--git" / f"{cli_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps({**e, "sessionId": cli_id}) + "\n" for e in entries), encoding="utf-8")

    def record(self, session_id, store="Claude-Data", **fields):
        path = self.root / "AppData" / "Local" / self.STORES[store] / f"{session_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"sessionId": session_id, "createdAt": ms(-1), "lastActivityAt": ms(300), **fields}
        path.write_text(json.dumps(record), encoding="utf-8")

    def samples(self, lines):
        path = self.root / ".claude" / "telemetry" / "resources" / f"samples-{T0:%Y-%m-%d}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")

    def rollup(self, *args):
        out = self.root / "out.json"
        env = {**os.environ, "USERPROFILE": str(self.root), "HOME": str(self.root)}
        run = subprocess.run([sys.executable, "-I", str(ROLLUP), *args, "--no-remote", "--no-disk", "--out", str(out)],
                             capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
        if run.returncode:
            raise AssertionError(f"rollup.py exited {run.returncode}: {run.stderr.strip()[-600:]}")
        return {r["ticket"]: r for r in json.loads(out.read_text(encoding="utf-8"))["tickets"]}


def cleared_worker(home, title, transcripts):
    *cleared, current = list(transcripts)
    home.record(ORCHESTRATOR, title="RDMST-9000 orchestration", cliSessionId=cli(0), lastAssistantCliSessionId=cli(0))
    home.transcript(cli(0), [prompt(0, "orchestrate RDMST-9000"), reply(0, 1.0)])
    home.record(WORKER, title=title, cliSessionId=current, lastAssistantCliSessionId=current,
                spawnedFrom={"sessionId": ORCHESTRATOR, "name": "rdmst-9000-w1"},
                priorCliSessionIds=cleared,
                clearHistory={"current": {"id": "h-now", "clearedAt": ms(100)},
                              "left": [{"id": f"h-{c}", "cliSessionId": c} for c in cleared]})
    for cli_id, entries in transcripts.items():
        home.transcript(cli_id, entries)


class TicketPerTranscript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = FakeHome(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_cleared_transcript_is_booked_to_the_ticket_its_brief_names(self):
        cleared_worker(self.home, "RDMST-9003 third gap", {
            cli(1): [prompt(1, "You are rdmst-9000-w1, a pool worker of orchestration RDMST-9000. Write `free`."),
                     reply(2, 1.0),
                     peer(5, "Ticket: RDMST-9001 (https://jira/RDMST-9001): first gap.\nYou are rdmst-9000-w1."),
                     reply(6, 4.0)],
            cli(2): [prompt(60, "<system-reminder>\nLinked sessions now: none\n</system-reminder>\n"
                                "Ticket: RDMST-9002 (https://jira/RDMST-9002): second gap."),
                     reply(61, 8.0)],
            cli(3): [peer(120, "Ticket: RDMST-9003 (https://jira/RDMST-9003): third gap."), reply(121, 12.0)],
        })
        self.home.samples([sample(6, WORKER, cli(1), 360), sample(61, WORKER, cli(2), 720),
                           sample(121, WORKER, cli(3), 1080)])
        since = (T0 - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
        for args in (["--root", ORCHESTRATOR, "--group", "ticket"], ["--all", "--since", since, "--group", "ticket"]):
            with self.subTest(args=args[0]):
                rows = self.home.rollup(*args)
                self.assertEqual({t: rows.get(t, {}).get("cost_usd") for t in ("RDMST-9001", "RDMST-9002", "RDMST-9003")},
                                 {"RDMST-9001": 5.0, "RDMST-9002": 8.0, "RDMST-9003": 12.0})
                self.assertEqual({t: (rows.get(t, {}).get("resources") or {}).get("cpu_hours") for t in ("RDMST-9001", "RDMST-9002", "RDMST-9003")},
                                 {"RDMST-9001": 0.1, "RDMST-9002": 0.2, "RDMST-9003": 0.3})
                self.assertEqual(sum(r["cost_usd"] for r in rows.values()), 26.0)

    def test_a_transcript_whose_prompts_name_no_ticket_keeps_the_session_rule(self):
        cleared_worker(self.home, "RDMST-9010 adopted gap", {
            cli(1): [prompt(1, "Background:\nAdopt the gap.\nTICKET: RDMST-9098 is a RESULT line, and Ticket: RDMST-9099 "
                               "sits mid-line, so neither is a brief."),
                     reply(2, 4.0)],
            cli(2): [peer(60, "Ticket: RDMST-9011 (https://jira/RDMST-9011): next gap."), reply(61, 8.0)],
        })
        rows = self.home.rollup("--root", ORCHESTRATOR)
        self.assertEqual(rows["RDMST-9010"]["cost_usd"], 4.0)
        self.assertEqual(rows["RDMST-9011"]["cost_usd"], 8.0)
        self.assertFalse({"RDMST-9098", "RDMST-9099"} & set(rows))

    def test_finds_session_records_in_the_claude_3p_store(self):
        self.home.record(WORKER, store="Claude-3p", title="RDMST-9020 newer app store", cliSessionId=cli(5))
        self.home.transcript(cli(5), [prompt(1, "fix it"), reply(2, 4.0)])
        rows = self.home.rollup("--root", WORKER)
        self.assertEqual(rows["RDMST-9020"]["cost_usd"], 4.0)


if __name__ == "__main__":
    unittest.main()
