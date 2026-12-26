"""Серия II: цена записи, история, ветвления эксперимента."""

from collections import Counter
from itertools import permutations
from pathlib import Path
import tempfile
import unittest

from experiments.continuum3_v6.performance.controls import replay_clients
from experiments.continuum3_v6.performance.profile import Probe
from experiments.continuum3_v6.performance.report import normalize, p95
from experiments.continuum3_v6.performance.streams import digest, plans, TRIO
from experiments.continuum3_v6.oracle import replay


class PerformanceTests(unittest.TestCase):
    def test_profile_save_before_close(self):
        probe = Probe.__new__(Probe)
        probe.reset()
        probe.policies = Counter()
        timed = probe.wrap(lambda: None, "open")
        timed()
        snapshot = probe.snapshot()
        timed()
        self.assertEqual(snapshot["calls"], {"open": 1})
        self.assertEqual(probe.calls, {"open": 2})

    def test_strict_changes_clients_and_rollback(self):
        with tempfile.TemporaryDirectory() as work:
            logs = replay_clients(Path(work) / "db", None)
        calls = logs["metrics"]["prototype_calls"]
        self.assertGreater(calls["packet_hit"], 0)
        self.assertGreater(calls["reuse"], 0)
        self.assertGreater(calls["rebuild"], 0)

    def test_check_is_balanced_and_disjoint(self):
        check = list(plans("check"))
        streams = list(plans("dev")) + list(plans("scale")) + check
        self.assertEqual(len(streams), len({s["visible_sha256"] for s in streams}))
        self.assertEqual(len(streams), len({s["seed"] for s in streams}))
        for project in check:
            self.assertCountEqual(project["blocks"], permutations(TRIO))
            commands = project["commands"]
            self.assertEqual(len(replay(commands)), len(commands) - 1)
            writes = [c["id"] for c in commands if c["op"] in ("put", "withdraw")]
            self.assertEqual((len(writes), len(set(writes))), (130, 128))
            self.assertEqual(commands[-1]["op"], "audit")

    def test_p95_including_repeated_ids(self):
        self.assertEqual(p95(list(range(101, 0, -1))), 96)
        self.assertEqual(p95(list(range(1, 131))), 124)
        with self.assertRaises(ValueError):
            p95([1] * 99)
        with self.assertRaises(ValueError):
            p95([1] * 99 + [0])

    def test_incomplete_stream_is_not_a_zero_cost(self):
        op = dict(op="audit")
        with self.assertRaises(ValueError):
            normalize({}, [], [op], [digest(None)])
