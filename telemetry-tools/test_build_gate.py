import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

import build_gate as gate

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
SCRIPT = Path(gate.__file__)


def sleeper():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    return p, gate.process_start(p.pid)


def dead_process():
    p, start = sleeper()
    p.kill()
    p.wait()
    return p.pid, start


class Gate(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name) / "build-gate"

    def request(self, label, **kw):
        return gate.record(label, session=f"local_{label}", **kw)

    def enter(self, r, at=NOW, tokens=1):
        return gate.enter(self.dir, r, tokens, at)

    def kill_later(self, p):
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)


class Tokens(Gate):
    def test_a_second_build_waits_for_the_only_token_and_takes_it_once_released(self):
        a, b = self.request("a"), self.request("b")
        self.assertTrue(self.enter(a))
        self.assertFalse(self.enter(b))
        gate.leave(self.dir, a["id"], NOW)
        self.assertTrue(self.enter(b))

    def test_waiters_get_free_tokens_in_the_order_they_queued(self):
        h, a, b = self.request("h"), self.request("a"), self.request("b")
        self.enter(h)
        self.assertFalse(self.enter(a, NOW + timedelta(seconds=1)))
        self.assertFalse(self.enter(b, NOW + timedelta(seconds=2)))
        gate.leave(self.dir, h["id"], NOW)
        self.assertFalse(self.enter(b, NOW + timedelta(seconds=3)))
        self.assertTrue(self.enter(a, NOW + timedelta(seconds=4)))

    def test_a_first_waiter_goes_ahead_of_earlier_ones(self):
        h, a, b = self.request("h"), self.request("a"), self.request("b", first=True)
        self.enter(h)
        self.enter(a, NOW + timedelta(seconds=1))
        self.enter(b, NOW + timedelta(seconds=2))
        gate.leave(self.dir, h["id"], NOW)
        self.assertFalse(self.enter(a, NOW + timedelta(seconds=3)))
        self.assertTrue(self.enter(b, NOW + timedelta(seconds=4)))

    def test_a_crashed_holders_token_is_reclaimed(self):
        pid, start = dead_process()
        h = {**self.request("h"), "pid": pid, "pid_start": start}
        self.assertTrue(self.enter(h))
        self.assertTrue(self.enter(self.request("b")))
        reasons = [e.get("reason") for e in gate.events(self.dir) if e["event"] == "reclaimed"]
        self.assertEqual(reasons, ["holder gone"])

    def test_a_holder_whose_wrapper_died_keeps_the_token_while_its_build_runs(self):
        pid, start = dead_process()
        child, child_start = sleeper()
        self.kill_later(child)
        h, b = {**self.request("h"), "pid": pid, "pid_start": start}, self.request("b")
        self.enter(h)
        gate.set_child(self.dir, h["id"], child.pid, child_start)
        self.assertFalse(self.enter(b))
        child.kill()
        child.wait()
        self.assertTrue(self.enter(b))

    def test_a_reused_pid_does_not_keep_a_dead_holders_token(self):
        h = {**self.request("h"), "pid_start": gate.process_start(os.getpid()) - 1}
        self.enter(h)
        self.assertTrue(self.enter(self.request("b")))

    def test_a_token_held_past_its_lease_is_reclaimed(self):
        b = self.request("b")
        self.enter(self.request("h", lease_h=3))
        self.assertFalse(self.enter(b, NOW + timedelta(hours=2)))
        self.assertTrue(self.enter(b, NOW + timedelta(hours=3, minutes=1)))
        self.assertEqual([e.get("reason") for e in gate.events(self.dir) if e["event"] == "reclaimed"], ["lease"])

    def test_a_waiter_that_died_loses_its_place(self):
        pid, start = dead_process()
        h, b = self.request("h"), self.request("b")
        self.enter(h)
        self.enter({**self.request("a"), "pid": pid, "pid_start": start}, NOW + timedelta(seconds=1))
        self.enter(b, NOW + timedelta(seconds=2))
        gate.leave(self.dir, h["id"], NOW)
        self.assertTrue(self.enter(b, NOW + timedelta(seconds=3)))

    def test_status_lists_holders_and_waiters_by_session(self):
        self.enter(self.request("h"))
        self.enter(self.request("a"), NOW + timedelta(seconds=1))
        s = gate.snapshot(self.dir, NOW)
        self.assertEqual([r["session"] for r in s["held"]], ["local_h"])
        self.assertEqual([r["session"] for r in s["waiting"]], ["local_a"])

    def test_a_half_written_event_line_is_skipped(self):
        a = self.request("a")
        self.enter(a)
        with open(self.dir / "events.jsonl", "a", encoding="utf-8") as fh:
            fh.write('{"at": "2026-12-29T12:0')
        self.assertEqual([e["event"] for e in gate.events(self.dir)], ["acquired"])

    def test_a_state_file_locked_for_a_moment_is_read_again_not_taken_as_empty(self):
        self.enter(self.request("h"))
        real = Path.read_text
        locked = [1]

        def read_text(path, *a, **kw):
            if path.name == "state.json" and locked:
                locked.pop()
                raise PermissionError(13, "sharing violation")
            return real(path, *a, **kw)
        with unittest.mock.patch.object(Path, "read_text", read_text):
            self.assertFalse(self.enter(self.request("b")))

    def test_a_gate_never_used_has_no_snapshot(self):
        self.assertIsNone(gate.snapshot(self.dir, NOW))


class Count(Gate):
    def test_the_token_count_is_headrooms_measured_k_and_never_below_one(self):
        self.dir.mkdir(parents=True)
        self.assertEqual(gate.limit(self.dir, NOW, lambda: {"value": 2, "measured": True})["value"], 2)
        self.assertEqual(gate.limit(self.dir, NOW + timedelta(hours=2), lambda: {"value": 0, "measured": True}),
                         {"value": 1, "source": "measured", "k": {"value": 0, "measured": True}})

    def test_unmeasured_k_falls_back_to_the_default(self):
        r = gate.limit(self.dir, NOW, lambda: {"value": 3, "measured": False})
        self.assertEqual((r["value"], r["source"]), (3, "default"))

    def test_a_failed_measurement_falls_back_to_the_default(self):
        def broken():
            raise OSError("no samples")
        r = gate.limit(self.dir, NOW, broken)
        self.assertEqual((r["value"], r["source"]), (gate.DEFAULT_TOKENS, "default"))

    def test_k_is_measured_once_an_hour(self):
        calls = []

        def measure():
            calls.append(1)
            return {"value": 2, "measured": True}
        self.dir.mkdir(parents=True)
        gate.limit(self.dir, NOW, measure)
        gate.limit(self.dir, NOW + timedelta(minutes=30), measure)
        gate.limit(self.dir, NOW + timedelta(minutes=61), measure)
        self.assertEqual(len(calls), 2)

    def test_reading_the_count_of_a_gate_never_used_leaves_it_unused(self):
        gate.limit(self.dir, NOW, lambda: {"value": 2, "measured": True})
        self.assertIsNone(gate.snapshot(self.dir, NOW))

    def test_an_override_wins_until_cleared(self):
        gate.set_override(self.dir, 4)
        self.assertEqual(gate.limit(self.dir, NOW, lambda: {"value": 1, "measured": True})["value"], 4)
        gate.set_override(self.dir, None)
        self.assertEqual(gate.limit(self.dir, NOW, lambda: {"value": 1, "measured": True})["value"], 1)


class Run(Gate):
    def run_gate(self, *argv, env=None):
        cmd = [sys.executable, "-I", str(SCRIPT), "run", "--gate", str(self.dir), "--poll", "0.2", *argv]
        return subprocess.Popen(cmd, env={**os.environ, **(env or {})}, stderr=subprocess.PIPE, text=True)

    def test_run_passes_the_exit_code_through_and_releases_the_token(self):
        gate.set_override(self.dir, 1)
        p = self.run_gate("--label", "exit 3", "--", sys.executable, "-c", "import sys; sys.exit(3)")
        _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 3, err)
        s = gate.snapshot(self.dir, datetime.now(timezone.utc))
        self.assertEqual((s["held"], s["waiting"]), ([], []))
        self.assertEqual([e["event"] for e in gate.events(self.dir)], ["acquired", "released"])

    def test_run_starts_the_command_only_once_a_token_is_free(self):
        gate.set_override(self.dir, 1)
        h = self.request("h")
        self.enter(h, datetime.now(timezone.utc))
        marker = self.dir.parent / "ran"
        p = self.run_gate("--", sys.executable, "-c", f"open({str(marker)!r}, 'w').close()")
        self.addCleanup(lambda: p.poll() is None and p.kill())
        time.sleep(2)
        self.assertFalse(marker.exists())
        self.assertIsNone(p.poll())
        gate.leave(self.dir, h["id"], datetime.now(timezone.utc))
        _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertTrue(marker.exists())
        self.assertIn("waiting", err)

    def test_a_command_run_inside_a_held_token_does_not_wait_for_another(self):
        gate.set_override(self.dir, 1)
        h = self.request("h")
        self.enter(h, datetime.now(timezone.utc))
        p = self.run_gate("--", sys.executable, "-c", "pass", env={gate.TOKEN_ENV: h["id"]})
        _, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 0, err)
        self.assertEqual(len(gate.snapshot(self.dir, datetime.now(timezone.utc))["held"]), 1)

    def test_a_command_that_cannot_start_releases_the_token(self):
        gate.set_override(self.dir, 1)
        p = self.run_gate("--", "no-such-command-on-this-machine")
        _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 127, err)
        self.assertEqual(gate.snapshot(self.dir, datetime.now(timezone.utc))["held"], [])


if __name__ == "__main__":
    unittest.main()
