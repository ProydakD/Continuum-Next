"""Один решатель над журналом и реальным Store на тех же открытых входах."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from . import solver
from .memory import Memory
from .test_solver import serial_example, tariff_example


class SolverJournalTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)

    def test_three_insufficient_sessions_and_restart(self):
        spec, facts = tariff_example()
        key = solver.cache_key_i(spec)
        expected = solver.infer_i(spec, facts)
        for mode in ("GUARD", "INDEX", "RULES", "FULL"):
            path = self.work / mode
            with self.subTest(mode=mode):
                for e in facts:
                    with Memory(path, mode=mode) as memory:
                        memory.put(e["id"], e)
                        if e != facts[-1]:
                            self.assertIsNone(solver.resolve_i(spec, memory)["rule"])
                            self.assertIsNone(memory.get(key))
                with Memory(path, mode=mode) as memory:
                    result = solver.resolve_i(spec, memory)
                    if mode == "GUARD":
                        self.assertEqual(solver.infer_i(spec, []), result)
                    else:
                        self.assertEqual(expected, result)
                    memory.restart()
                    if mode in {"GUARD", "INDEX"}:
                        self.assertIsNone(memory.get(key))
                        self.assertEqual(result, solver.resolve_i(spec, memory))
                    else:
                        self.assertEqual(expected, memory.get(key))
                        self.assertEqual({"A": 1, "B": 2, "C": 3}, memory.record(key)["dependencies"])
                        with patch.object(solver, "infer_i", side_effect=AssertionError("cache miss")):
                            self.assertEqual(result, solver.resolve_i(spec, memory))
                    self.assertEqual(result, solver.resolve_i(spec, memory, cache=False))

    def test_conflicting_addition_then_revoke_and_reissue(self):
        spec, facts = tariff_example()
        key = solver.cache_key_i(spec)
        for mode in ("RULES", "FULL"):
            with self.subTest(mode=mode), Memory(self.work / mode, mode=mode) as memory:
                for e in facts:
                    memory.put(e["id"], e)
                self.assertEqual("110", solver.resolve_i(spec, memory, cache=False)["rule"])
                self.assertIsNone(memory.get(key))
                initial = solver.resolve_i(spec, memory)
                revision = memory.record(key)["revision"]
                memory.put("next", 19, kind="rule", dependencies=[key])
                memory.put("D", dict(facts[0], id="D", session="D", scope="other"))
                self.assertEqual(initial, solver.resolve_i(spec, memory))
                self.assertTrue(memory.valid(key, revision))
                memory.put("E", dict(facts[0], id="E", session="E", y=1))
                memory.restart()
                self.assertEqual("conflict", solver.resolve_i(spec, memory)["reason"])
                self.assertFalse(memory.valid(key, revision))
                self.assertIsNone(memory.get("next"))
                self.assertIsNotNone(memory.get("D"))
                memory.revoke("E")
                self.assertEqual(initial, solver.resolve_i(spec, memory))
                self.assertNotEqual(revision, memory.record(key)["revision"])
                memory.revoke("A")
                self.assertIsNone(memory.get(key))
                self.assertEqual("ambiguous", solver.resolve_i(spec, memory)["reason"])
                fresh = memory.put("A", dict(facts[0], y=1, session="F"))
                self.assertEqual("010", solver.resolve_i(spec, memory)["rule"])
                self.assertEqual(fresh, memory.record(key)["dependencies"]["A"])
                self.assertIsNone(memory.get("next"))

    def test_pilot_replay_and_new_mirror(self):
        task, facts = serial_example()
        key = solver.cache_key_ii(task)
        self.assertEqual(key, solver.cache_key_ii(dict(task, start=1)))
        self.assertNotEqual(key, solver.cache_key_ii(dict(task, domain="returns")))
        direct = dict(task, family="direct", stages=["a"])
        self.assertNotEqual(solver.cache_key_ii(direct), solver.cache_key_ii(dict(direct, start=1)))
        for mode in ("INDEX", "RULES", "FULL"):
            with self.subTest(mode=mode), Memory(self.work / mode, mode=mode) as memory:
                for e in facts:
                    memory.put(e["id"], e)
                expected = solver.derive_ii(task, facts)
                self.assertEqual(expected, solver.resolve_ii(task, memory))
                memory.restart()
                self.assertEqual(expected, solver.resolve_ii(task, memory, cache=False))
                if mode == "INDEX":
                    self.assertIsNone(memory.get(key))
                else:
                    self.assertEqual(expected, memory.get(key))
                    with patch.object(solver, "derive_ii", side_effect=AssertionError("cache miss")):
                        self.assertEqual(expected, solver.resolve_ii(task, memory))
                memory.put(facts[-1]["id"], dict(facts[-1], y=0))
                self.assertIsNone(memory.get(key))
                self.assertEqual("100", solver.resolve_ii(task, memory)["rule"])
