import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import build_gate
import headroom

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


def minute(ts, builders=0, idle=0, mem_used=10.0, cpu=40.0, prefix="s"):
    sessions = [{"host_session": f"local_{prefix}b{i}", "cpu_s": 120.0, "private_mb_max": 2300.0,
                 "rss_mb_max": 2300.0, "categories": {"build": 90.0, "test": 10.0}} for i in range(builders)]
    sessions += [{"host_session": f"local_{prefix}i{i}", "cpu_s": 1.0, "private_mb_max": 200.0,
                  "rss_mb_max": 200.0, "categories": {"claude": 1.0}} for i in range(idle)]
    return {"ts": ts.isoformat(), "machine": {"cores": 22, "cpu_pct_avg": cpu, "mem_total_gb": 32.0,
            "mem_used_gb_max": mem_used, "disk_idle_pct_avg": 70.0, "disk_free_gb": 120.0, "disk_total_gb": 900.0},
            "sessions": sessions, "app": {"rss_mb_max": 1400.0}}


class Machine:
    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.samples = self.root / "resources"
        self.orchestrations = self.root / "orchestrations"
        self.gate = self.root / "build-gate"
        self.samples.mkdir()
        self.orchestrations.mkdir()
        self.lines = []
        self.meta = {}

    def minutes(self, count, **kw):
        self.lines += [kw] * count

    def orchestration(self, key, orchestrator, capacity, archived=False, active=NOW):
        d = self.orchestrations / key
        d.mkdir()
        (d / "STATE.md").write_text(
            f"# {key} orchestration\nOrchestrator: {orchestrator} since 2026-12-29. Family notes: x\n"
            f"Capacity: {capacity}\n", encoding="utf-8")
        self.meta[orchestrator] = {"sessionId": orchestrator, "title": f"{key} orchestration", "isArchived": archived,
                                   "lastActivityAt": int(active.timestamp() * 1000)}

    def hold(self, *sessions):
        for s in sessions:
            build_gate.enter(self.gate, build_gate.record("build", session=s), len(sessions), NOW)

    def queue(self, session):
        build_gate.enter(self.gate, build_gate.record("build", session=session), 0, NOW)

    def assess(self, key="RDMST-1", pickable=20):
        last = len(self.lines) - 1
        lines = [minute(NOW - timedelta(minutes=last - i), **kw) for i, kw in enumerate(self.lines)]
        (self.samples / f"samples-{NOW.date()}.jsonl").write_text(
            "\n".join(json.dumps(d) for d in lines) + "\n", encoding="utf-8")
        return headroom.assess(NOW, self.samples, self.orchestrations, self.meta, key, pickable, self.gate)


class Verdict(unittest.TestCase):
    def setUp(self):
        self.m = Machine()
        self.addCleanup(self.m.dir.cleanup)

    def test_room_is_the_builds_the_machine_held_minus_the_running_slots(self):
        self.m.minutes(60, builders=1)
        self.m.minutes(60, builders=2)
        self.m.minutes(60, builders=3, mem_used=31.5)
        self.m.minutes(1)
        self.m.orchestration("RDMST-2", "local_o2", "1 slot, pool 4 on claude-opus-5-5 high")
        r = self.m.assess()
        self.assertEqual(r["builds_at_once"], {"value": 2, "measured": True})
        self.assertEqual(r["demand"]["slots"], 1)
        self.assertEqual(r["verdict"], "go smaller")
        self.assertEqual(r["slots"], 1)
        self.assertTrue(r["line"].startswith("orchestrate RDMST-1 slots 1 pool "))

    def test_a_build_outside_the_orchestrations_takes_a_slot_of_room(self):
        self.m.minutes(60, builders=1)
        self.m.minutes(60, builders=2)
        self.m.minutes(60, builders=3)
        self.m.orchestration("RDMST-2", "local_o2", "1 slot, pool 4 on claude-opus-5-5 high")
        self.m.meta["local_sb0"] = {"sessionId": "local_sb0", "title": "worker", "spawnedFrom": {"sessionId": "local_o2", "name": "rdmst-2-w1"}}
        self.m.minutes(1, builders=2)
        r = self.m.assess()
        self.assertEqual(r["demand"]["outside_builds"], 1)
        self.assertEqual(r["slots"], 1)

    def test_the_pool_fits_idle_workers_at_their_measured_size_in_free_ram(self):
        self.m.minutes(60, builders=1, idle=3)
        self.m.minutes(60, builders=2, idle=3, mem_used=26.0)
        r = self.m.assess()
        self.assertAlmostEqual(r["idle_gb"]["value"], 200 / 1024, places=3)
        self.assertEqual(r["pool"], 10)

    def test_the_load_is_split_by_owner_and_names_what_would_free_room(self):
        self.m.minutes(60, builders=1)
        self.m.orchestration("RDMST-2", "local_o2", "1 slot, pool 4 on claude-opus-5-5 high")
        self.m.meta["local_sb0"] = {"sessionId": "local_sb0", "title": "worker", "spawnedFrom": {"sessionId": "local_o2", "name": "rdmst-2-w1"}}
        self.m.meta["local_si0"] = {"sessionId": "local_si0", "title": "Auto-review", "scheduledTaskId": "auto-review-2"}
        self.m.minutes(1, builders=1, idle=1)
        r = self.m.assess()
        owners = {o["owner"]: o["ram_gb"] for o in r["owners"]}
        self.assertAlmostEqual(owners["RDMST-2"], 2300 / 1024, places=2)
        self.assertAlmostEqual(owners["Auto-review"], 200 / 1024, places=2)
        self.assertAlmostEqual(owners["Claude app"], 1400 / 1024, places=2)
        self.assertAlmostEqual(owners["everything else"], 10 - 3900 / 1024, places=2)
        self.assertIn({"what": "RDMST-2 slots", "builds": 1}, r["frees"])
        self.assertEqual(r["verdict"], "wait")

    def test_an_archived_orchestrator_holds_no_slots_and_thin_history_falls_back_to_the_default(self):
        self.m.minutes(10, builders=1)
        self.m.minutes(1)
        self.m.orchestration("RDMST-2", "local_o2", "4 slots, pool 6 on claude-opus-5-5 high", archived=True)
        r = self.m.assess(pickable=2)
        self.assertEqual(r["builds_at_once"], {"value": 3, "measured": False})
        self.assertEqual(r["demand"]["slots"], 0)
        self.assertEqual(r["slots"], 2)
        self.assertEqual(r["verdict"], "go")

    def test_an_orchestrator_silent_for_hours_holds_no_slots(self):
        self.m.minutes(10, builders=1)
        self.m.minutes(1)
        self.m.orchestration("RDMST-2", "local_o2", "4 slots, pool 6 on claude-opus-5-5 high",
                             active=NOW - timedelta(days=14))
        self.m.orchestration("RDMST-3", "local_o3", "1 slot, pool 4 on claude-opus-5-5 high",
                             active=NOW - timedelta(minutes=40))
        r = self.m.assess()
        self.assertEqual([o["key"] for o in r["demand"]["orchestrations"]], ["RDMST-3"])

    def test_gauges_show_now_and_the_day_and_the_projection_adds_the_new_job(self):
        self.m.minutes(100, builders=1, idle=3)
        self.m.minutes(1, mem_used=16.0, cpu=70.0)
        r = self.m.assess()
        self.assertEqual(r["latest_minute"], NOW.isoformat())
        self.assertEqual(r["gauges"]["ram_pct"], {"now": 50.0, "p95_24h": 31.2})
        self.assertEqual(r["gauges"]["cpu_pct"], {"now": 70.0, "p95_24h": 40.0})
        self.assertEqual((r["slots"], r["pool"]), (1, 12))
        self.assertAlmostEqual(r["projected"]["ram_gb"], 16 + (2300 + 11 * 200) / 1024, places=1)


class TokensInUse(unittest.TestCase):
    def setUp(self):
        self.m = Machine()
        self.addCleanup(self.m.dir.cleanup)
        self.m.minutes(60, builders=1)
        self.m.minutes(60, builders=2)
        self.m.minutes(60, builders=3)

    def test_once_the_gate_is_in_use_room_counts_tokens_held_not_the_running_slots(self):
        self.m.minutes(1)
        self.m.orchestration("RDMST-2", "local_o2", "4 slots, pool 6 on claude-opus-5-5 high")
        self.m.hold("local_w1")
        r = self.m.assess()
        self.assertEqual(r["tokens"], {"value": 3, "source": "measured", "k": {"value": 3, "measured": True}})
        self.assertEqual((r["demand"]["counted"], r["demand"]["tokens_held"], r["demand"]["builds"]), ("tokens", 1, 1))
        self.assertEqual((r["slots"], r["verdict"]), (2, "go"))

    def test_builds_waiting_for_a_token_and_builds_outside_the_gate_take_room_and_a_holder_counts_once(self):
        build_gate.set_override(self.m.gate, 2)
        self.m.hold("local_sb0", "local_w1")
        self.m.queue("local_w2")
        self.m.minutes(1, builders=2)
        r = self.m.assess()
        d = r["demand"]
        self.assertEqual((d["tokens_held"], d["tokens_waiting"], d["outside_builds"], d["builds"]), (2, 1, 1, 4))
        self.assertEqual((r["slots"], r["verdict"]), (0, "wait"))

    def test_a_token_override_sets_the_room(self):
        self.m.minutes(1)
        build_gate.set_override(self.m.gate, 5)
        r = self.m.assess()
        self.assertEqual((r["tokens"]["value"], r["tokens"]["source"]), (5, "override"))
        self.assertEqual(r["slots"], 5)

    def test_what_would_free_room_names_whose_builds_hold_and_wait_for_tokens(self):
        self.m.minutes(1)
        self.m.orchestration("RDMST-2", "local_o2", "4 slots, pool 6 on claude-opus-5-5 high")
        for w in ("local_w1", "local_w2"):
            self.m.meta[w] = {"sessionId": w, "title": "worker", "spawnedFrom": {"sessionId": "local_o2"}}
        build_gate.set_override(self.m.gate, 1)
        self.m.hold("local_w1")
        self.m.queue("local_w2")
        r = self.m.assess()
        self.assertIn({"what": "RDMST-2 builds", "builds": 2}, r["frees"])
        self.assertNotIn("RDMST-2 slots", [f["what"] for f in r["frees"]])


if __name__ == "__main__":
    unittest.main()
