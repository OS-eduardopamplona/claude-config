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


class FairShare(Gate):
    def at(self, seconds):
        return NOW + timedelta(seconds=seconds)

    def test_a_free_token_goes_round_robin_across_owners_not_first_come(self):
        h = self.request("h")
        a1, a2 = self.request("a1", owner="RDMST-1"), self.request("a2", owner="RDMST-1")
        b1 = self.request("b1", owner="RDMST-2")
        self.enter(h)
        for i, r in enumerate((a1, a2, b1), 1):
            self.enter(r, self.at(i))
        gate.leave(self.dir, h["id"], self.at(4))
        self.assertTrue(self.enter(a1, self.at(5)))
        gate.leave(self.dir, a1["id"], self.at(6))
        self.assertFalse(self.enter(a2, self.at(7)))
        self.assertTrue(self.enter(b1, self.at(8)))

    def test_waiters_with_no_owner_take_one_turn_between_them(self):
        h = self.request("h", owner="RDMST-1")
        x1, x2, b1 = self.request("x1"), self.request("x2"), self.request("b1", owner="RDMST-2")
        self.enter(h)
        for i, r in enumerate((x1, x2, b1), 1):
            self.enter(r, self.at(i))
        gate.leave(self.dir, h["id"], self.at(4))
        self.assertTrue(self.enter(x1, self.at(5)))
        gate.leave(self.dir, x1["id"], self.at(6))
        self.assertFalse(self.enter(x2, self.at(7)))
        self.assertTrue(self.enter(b1, self.at(8)))

    def test_a_first_waiter_goes_ahead_even_of_an_owner_whose_turn_it_is(self):
        b0 = self.request("b0", owner="RDMST-2")
        a1, b1 = self.request("a1", owner="RDMST-1"), self.request("b1", owner="RDMST-2", first=True)
        self.enter(b0)
        self.enter(a1, self.at(1))
        self.enter(b1, self.at(2))
        gate.leave(self.dir, b0["id"], self.at(3))
        self.assertFalse(self.enter(a1, self.at(4)))
        self.assertTrue(self.enter(b1, self.at(5)))

    def test_status_lists_waiters_in_the_order_they_will_be_served(self):
        self.enter(self.request("h", owner="RDMST-1"))
        for i, (label, owner) in enumerate((("a1", "RDMST-1"), ("a2", "RDMST-1"), ("b1", "RDMST-2")), 1):
            self.enter(self.request(label, owner=owner), self.at(i))
        s = gate.snapshot(self.dir, self.at(4))
        self.assertEqual([r["label"] for r in s["waiting"]], ["b1", "a1", "a2"])


class Owner(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        self.records = root / "records" / "profile" / "account"
        self.records.mkdir(parents=True)
        self.patterns = [str(root / "records" / "*" / "*" / "local_*.json")]
        self.orchestrations = root / "orchestrations"
        (self.orchestrations / "RDMST-9").mkdir(parents=True)
        (self.orchestrations / "RDMST-9" / "STATE.md").write_text(
            "# RDMST-9 orchestration\nOrchestrator: local_orch since 2026-12-29. Family notes: x\n", encoding="utf-8")
        self.session("local_w1", spawnedFrom={"sessionId": "local_orch", "name": "rdmst-9-w1"})
        self.session("local_sub", parentSessionId="local_w1")
        self.session("local_side", spawnedFrom={"sessionId": "local_top"})

    def session(self, sid, **fields):
        (self.records / f"{sid}.json").write_text(json.dumps({"sessionId": sid, **fields}), encoding="utf-8")

    def owner(self, sid):
        return gate.owner_of(sid, self.orchestrations, self.patterns)

    def test_a_workers_builds_belong_to_its_orchestration(self):
        self.assertEqual(self.owner("local_w1"), "RDMST-9")
        self.assertEqual(self.owner("local_sub"), "RDMST-9")
        self.assertEqual(self.owner("local_orch"), "RDMST-9")

    def test_a_session_outside_every_orchestration_is_owned_by_its_root(self):
        self.assertEqual(self.owner("local_side"), "local_top")
        self.assertEqual(self.owner("local_alone"), "local_alone")

    def test_a_build_with_no_session_has_no_owner(self):
        self.assertIsNone(self.owner(None))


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


class Tune(Gate):
    def setUp(self):
        super().setUp()
        self.samples = self.dir.parent / "resources"
        self.samples.mkdir()
        self.clock = NOW - timedelta(hours=20)

    def busy(self, tokens, minutes, maxed=0):
        start = self.clock
        held = [self.request(f"h{i}") for i in range(tokens)]
        for r in held:
            gate.enter(self.dir, r, tokens, start)
        for i in range(1, minutes + 1):
            ts = start + timedelta(minutes=i)
            line = {"ts": ts.isoformat(), "interval_s": 60,
                    "machine": {"cpu_pct_avg": 90.0 if i <= maxed else 40.0, "mem_total_gb": 32.0,
                                "mem_used_gb_max": 10.0, "disk_idle_pct_avg": 70.0}}
            with open(self.samples / f"samples-{ts.date()}.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(line) + "\n")
        self.clock = start + timedelta(minutes=minutes, seconds=30)
        for r in held:
            gate.leave(self.dir, r["id"], self.clock)
        self.clock += timedelta(minutes=5)

    def tune(self, **kw):
        return gate.tune(self.dir, NOW, self.samples, **kw)

    def test_a_quiet_machine_at_the_full_count_gets_one_more_token(self):
        gate.set_override(self.dir, 3)
        self.busy(3, 40)
        d = self.tune()
        self.assertEqual((d["from"], d["to"], d["minutes"], d["share"]), (3, 4, 40, 0.0))
        self.assertEqual(gate.limit(self.dir, NOW)["value"], 4)

    def test_a_machine_maxed_in_over_a_tenth_of_the_full_count_minutes_loses_a_token(self):
        gate.set_override(self.dir, 3)
        self.busy(3, 40, maxed=6)
        d = self.tune()
        self.assertEqual((d["from"], d["to"], d["share"]), (3, 2, 0.15))

    def test_between_five_and_ten_percent_maxed_the_count_stays(self):
        gate.set_override(self.dir, 3)
        self.busy(3, 40, maxed=3)
        self.assertEqual((self.tune()["to"]), 3)

    def test_under_thirty_minutes_at_the_full_count_changes_nothing(self):
        gate.set_override(self.dir, 3)
        self.busy(3, 29)
        d = self.tune()
        self.assertEqual((d["to"], d["minutes"], d["share"]), (3, 29, None))

    def test_only_minutes_with_every_token_in_use_count(self):
        gate.set_override(self.dir, 3)
        self.busy(2, 60, maxed=60)
        self.busy(3, 40)
        d = self.tune()
        self.assertEqual((d["to"], d["minutes"]), (4, 40))

    def test_minutes_older_than_a_day_do_not_count(self):
        gate.set_override(self.dir, 3)
        self.clock = NOW - timedelta(hours=30)
        self.busy(3, 40)
        self.assertEqual(self.tune()["minutes"], 0)

    def test_an_acquire_whose_holder_vanished_without_a_release_does_not_count_as_in_use(self):
        gate.set_override(self.dir, 3)
        ghost = self.request("ghost")
        gate.enter(self.dir, ghost, 3, self.clock - timedelta(minutes=1))
        state = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
        state["held"] = []
        (self.dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
        self.busy(2, 40)
        self.assertEqual(self.tune()["minutes"], 0)

    def test_the_count_stays_between_one_and_eight(self):
        gate.set_override(self.dir, 8)
        self.busy(8, 40)
        self.assertEqual(self.tune()["to"], 8)
        gate.set_override(self.dir, 1)
        self.busy(1, 40, maxed=40)
        self.assertEqual(self.tune()["to"], 1)

    def test_a_pinned_count_is_left_alone(self):
        gate.set_override(self.dir, 3, pinned=True)
        self.busy(3, 40)
        d = self.tune()
        self.assertEqual((d["from"], d["to"], d["reason"]), (3, 3, "pinned"))
        self.assertEqual(gate.limit(self.dir, NOW)["value"], 3)

    def test_tune_starts_from_the_measured_count_when_nothing_overrides_it(self):
        self.dir.mkdir(parents=True)
        self.busy(2, 40)
        d = self.tune(measure=lambda: {"value": 2, "measured": True})
        self.assertEqual((d["from"], d["to"]), (2, 3))
        self.assertEqual(gate.limit(self.dir, NOW)["value"], 3)

    def test_each_decision_is_kept_in_the_gate(self):
        gate.set_override(self.dir, 3)
        self.busy(3, 40)
        d = self.tune()
        self.assertEqual(json.loads((self.dir / "limit.json").read_text(encoding="utf-8"))["tuned"], d)
        self.assertEqual([e for e in gate.events(self.dir) if e["event"] == "tuned"], [{"event": "tuned", **d}])
        self.assertEqual(d["at"], NOW.isoformat())


class Cli(Gate):
    def cli(self, *argv):
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--gate", str(self.dir), *argv],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_tokens_tune_prints_its_decision(self):
        samples = self.dir.parent / "resources"
        samples.mkdir()
        gate.set_override(self.dir, 3)
        d = self.cli("--samples", str(samples), "tokens", "tune")
        self.assertEqual(set(d), {"from", "to", "minutes", "share", "at", "reason"})
        self.assertEqual((d["from"], d["to"]), (3, 3))

    def test_tokens_pin_holds_the_count_and_auto_clears_it(self):
        self.assertEqual(self.cli("tokens", "2", "--pin")["value"], 2)
        self.assertTrue(json.loads((self.dir / "limit.json").read_text(encoding="utf-8"))["pinned"])
        self.cli("tokens", "auto")
        cfg = json.loads((self.dir / "limit.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["override"], cfg["pinned"]), (None, False))

    def test_a_count_set_without_pin_stays_tunable(self):
        self.cli("tokens", "2", "--pin")
        self.cli("tokens", "4")
        self.assertFalse(json.loads((self.dir / "limit.json").read_text(encoding="utf-8"))["pinned"])

    def test_status_json_has_the_tokens_holders_waiters_pin_and_last_tune(self):
        gate.set_override(self.dir, 1)
        self.enter(self.request("h", owner="RDMST-1"), datetime.now(timezone.utc))
        s = self.cli("status", "--json")
        self.assertEqual(s["tokens"]["value"], 1)
        self.assertEqual([r["owner"] for r in s["held"]], ["RDMST-1"])
        self.assertEqual((s["waiting"], s["pinned"], s["tuned"]), ([], False, None))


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

    def test_run_takes_its_owner_from_the_flag(self):
        gate.set_override(self.dir, 1)
        p = self.run_gate("--owner", "RDMST-7", "--", sys.executable, "-c", "pass")
        _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertEqual([e.get("owner") for e in gate.events(self.dir)], ["RDMST-7", "RDMST-7"])

    def test_a_command_that_cannot_start_releases_the_token(self):
        gate.set_override(self.dir, 1)
        p = self.run_gate("--", "no-such-command-on-this-machine")
        _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 127, err)
        self.assertEqual(gate.snapshot(self.dir, datetime.now(timezone.utc))["held"], [])


if __name__ == "__main__":
    unittest.main()
