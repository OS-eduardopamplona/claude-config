import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import conductor

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


def state_md(key, orchestrator, capacity, last_tick, rows):
    table = "\n".join(f"| {k} | {s} | — | — | — | x | {n} |" for k, s, n in rows)
    return (f"# {key} orchestration\nUpdated: x\nOrchestrator: {orchestrator} since 2026-12-29. Family notes: x\n"
            f"Capacity: {capacity}\n"
            f"Tick cron: c1 every 30 min (11,41 * * * *), durable, expires 2027-01-28, last tick {last_tick}. Keeper: k\n"
            f"\n## Tickets\n| Ticket | Status | Worker | PR | Head | Checked | Notes |\n|---|---|---|---|---|---|---|\n"
            f"{table}\n\n## Log\n- x\n")


def minute(ts, mem_used=10.0, builders=0):
    return {"ts": ts.isoformat(), "machine": {"cores": 22, "cpu_pct_avg": 40.0, "mem_total_gb": 32.0,
            "mem_used_gb_max": mem_used, "disk_idle_pct_avg": 70.0, "disk_free_gb": 120.0, "disk_total_gb": 900.0},
            "sessions": [{"host_session": f"local_b{i}", "cpu_s": 120.0, "private_mb_max": 2300.0,
                          "rss_mb_max": 2300.0, "categories": {"build": 100.0}} for i in range(builders)],
            "app": {"rss_mb_max": 1000.0}}


class Machine:
    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.orchestrations, self.samples, self.state = root / "orch", root / "samples", root / "conductor"
        for d in (self.orchestrations, self.samples, self.state):
            d.mkdir()
        self.meta, self.lines = {}, []

    def orchestration(self, key, orchestrator, capacity="2 slots, pool 6 on claude-opus-5-5 high",
                      last_tick=NOW - timedelta(minutes=10), rows=(("RDMST-1", "in-review", "x"),), archived=False):
        (self.orchestrations / key).mkdir()
        tick = last_tick.strftime("%Y-%m-%dT%H:%MZ")
        (self.orchestrations / key / "STATE.md").write_text(state_md(key, orchestrator, capacity, tick, rows),
                                                            encoding="utf-8")
        self.meta[orchestrator] = {"sessionId": orchestrator, "isArchived": archived,
                                   "lastActivityAt": int(NOW.timestamp() * 1000)}

    def minutes(self, count, **kw):
        self.lines += [kw] * count

    def decide(self, tz=timezone.utc):
        last = len(self.lines) - 1
        lines = [minute(NOW - timedelta(minutes=last - i), **kw) for i, kw in enumerate(self.lines)]
        (self.samples / f"samples-{NOW.date()}.jsonl").write_text(
            "".join(json.dumps(d) + "\n" for d in lines), encoding="utf-8")
        return conductor.decide(NOW, self.orchestrations, self.meta, self.samples, None, self.state, tz=tz)


class Orchestrations(unittest.TestCase):
    def setUp(self):
        self.m = Machine()
        self.addCleanup(self.m.dir.cleanup)

    def test_a_stalled_orchestrator_is_resumed_and_a_gone_one_is_reported(self):
        self.m.minutes(60)
        self.m.orchestration("RDMST-10", "local_fresh")
        self.m.orchestration("RDMST-11", "local_stalled", last_tick=NOW - timedelta(minutes=75))
        self.m.orchestration("RDMST-12", "local_gone", archived=True)
        self.m.orchestration("RDMST-13", "local_closed", rows=(("RDMST-2", "done", "x"), ("RDMST-3", "skipped", "x")))
        self.m.orchestration("RDMST-14", "local_old", capacity="2 local workers; cloud no")
        plan = self.m.decide()
        self.assertEqual([o["key"] for o in plan["live"]], ["RDMST-10", "RDMST-11"])
        self.assertEqual(plan["gone"], ["RDMST-12"])
        self.assertEqual(plan["messages"], [{"session_id": "local_stalled", "message":
                         "Resume the RDMST-11 orchestration: run the orchestrate skill's Resume, then a tick."}])

        self.assertFalse(plan["sampler_stale"])

    def test_a_stopped_sampler_is_flagged(self):
        self.m.orchestration("RDMST-10", "local_fresh")
        self.assertTrue(self.m.decide()["sampler_stale"])


class Pressure(unittest.TestCase):
    def setUp(self):
        self.m = Machine()
        self.addCleanup(self.m.dir.cleanup)
        self.m.orchestration("RDMST-10", "local_a")
        self.m.orchestration("RDMST-11", "local_b")

    def test_a_maxed_hour_pauses_claims_everywhere_and_a_calm_hour_reopens_them(self):
        self.m.minutes(40)
        self.m.minutes(20, mem_used=31.0)
        plan = self.m.decide()
        self.assertEqual(plan["claims"], "paused")
        conductor.apply(plan, self.m.state)
        directives = json.loads((self.m.state / "directives.json").read_text(encoding="utf-8"))
        self.assertEqual({k: d["claims"] for k, d in directives.items()}, {"RDMST-10": "paused", "RDMST-11": "paused"})
        self.m.lines = []
        self.m.minutes(60)
        self.assertEqual(self.m.decide()["claims"], "open")

    def test_an_hour_between_the_limits_keeps_the_last_call(self):
        self.m.minutes(40)
        self.m.minutes(20, mem_used=31.0)
        conductor.apply(self.m.decide(), self.m.state)
        self.m.lines = []
        self.m.minutes(54)
        self.m.minutes(6, mem_used=31.0)
        self.assertEqual(self.m.decide()["claims"], "paused")


class Parking(unittest.TestCase):
    def setUp(self):
        self.m = Machine()
        self.addCleanup(self.m.dir.cleanup)
        self.m.orchestration("RDMST-10", "local_a", capacity="2 slots, pool 6 on claude-opus-5-5 high")
        self.m.orchestration("RDMST-20", "local_parked", capacity="0 slots (parked), pool 2 on claude-opus-5-5 high",
                             rows=(("RDMST-21", "queued", "x"),))
        conductor.park(self.m.state, "RDMST-20", 2, NOW - timedelta(hours=1))

    def test_room_unparks_the_oldest_parked_orchestration(self):
        for b in (1, 2, 3):
            self.m.minutes(40, builders=b)
        self.m.minutes(1)
        plan = self.m.decide()
        self.assertEqual(plan["unpark"], {"key": "RDMST-20", "slots": 1})
        self.assertIn({"session_id": "local_parked", "message":
                       "Conductor: RDMST-20 may run 1 slot now (directives.json). Run a tick."}, plan["messages"])
        conductor.apply(plan, self.m.state)
        self.assertEqual(json.loads((self.m.state / "queue.json").read_text(encoding="utf-8")), [])
        directives = json.loads((self.m.state / "directives.json").read_text(encoding="utf-8"))
        self.assertEqual(directives["RDMST-20"]["slots"], 1)

    def test_no_room_keeps_it_parked(self):
        self.m.minutes(40, builders=1)
        self.m.minutes(1)
        plan = self.m.decide()
        self.assertIsNone(plan["unpark"])
        self.assertEqual([q["key"] for q in plan["queue"]], ["RDMST-20"])


class Tokens(unittest.TestCase):
    def test_a_run_tunes_the_build_tokens(self):
        m = Machine()
        self.addCleanup(m.dir.cleanup)
        m.minutes(60)
        m.orchestration("RDMST-10", "local_a")
        gate = Path(m.dir.name) / "gate"
        gate.mkdir()
        (gate / "limit.json").write_text(json.dumps({"override": 3}), encoding="utf-8")
        plan = m.decide()
        conductor.apply(plan, m.state, gate=gate, samples=m.samples)
        self.assertEqual((plan["tokens"]["from"], plan["tokens"]["to"]), (3, 3))
        self.assertEqual(json.loads((gate / "limit.json").read_text(encoding="utf-8"))["tuned"]["reason"],
                         "under 30 minutes with all 3 tokens in use")


class Digest(unittest.TestCase):
    def setUp(self):
        self.m = Machine()
        self.addCleanup(self.m.dir.cleanup)
        self.m.minutes(60)
        self.m.orchestration("RDMST-10", "local_a", rows=(("RDMST-1", "in-review", "x"),
                                                          ("RDMST-2", "waiting-eduardo", "signing failed")))

    def test_the_first_run_after_eight_carries_the_day_s_digest_once(self):
        plan = self.m.decide()
        self.assertEqual(plan["digest"], {"due": True, "orchestrations": [
            {"key": "RDMST-10", "by_status": {"in-review": 1, "waiting-eduardo": 1},
             "waiting_eduardo": [{"ticket": "RDMST-2", "notes": "signing failed"}]}]})
        conductor.apply(plan, self.m.state)
        self.assertFalse(self.m.decide()["digest"]["due"])

    def test_no_digest_before_eight_local_time(self):
        self.assertFalse(self.m.decide(tz=timezone(timedelta(hours=-6)))["digest"]["due"])


if __name__ == "__main__":
    unittest.main()
