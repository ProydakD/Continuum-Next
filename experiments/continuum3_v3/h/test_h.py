"""Локальные тесты H; нет внешних моделей, рабочих профилей и кода P1/P2."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest import TestCase

from ..codec import digest, wire
from . import journal
from .metrics import break_even
from .projects import project
from .reader import EXEC, NONE, SHARED, WINDOWS, baseline, project_view, size
from .runner import _groups, _live, _replay
from .trial import fixed_pair, question


def _choose(method, args, policy, draw):
    proposal = baseline(method, policy, args)
    return dict(answer=proposal, ns=0, input_bytes=size(args), output_bytes=size(proposal),
                inferences=0, evaluations=0, allocated_bytes=0)


class SeriesTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = project(12600, transfer=True)
        cls.first = cls.spec["questions"][:24]
        cls.tests = {q["kind"]: q for q in cls.spec["questions"][24:]}
        cls.prefix = [question(q, [], NONE, "public", call=_choose) for q in cls.first]
        cls.history = _groups(cls.prefix, [], "H24")

    def test_graph_and_windows(self):
        self.assertEqual(self.spec, project(12600, transfer=True))
        self.assertEqual(len(self.tests), 8)
        original = project(12600, transfer=False)
        cross = next(q for q in original["questions"][24:] if q["kind"] == "compose")
        self.assertNotEqual(cross["graph"], self.tests["compose"]["graph"])
        early = self.tests["old"]["nodes"][0]["packet"]
        late = self.tests["new"]["nodes"][0]["packet"]
        for name in WINDOWS.keys() - {"irrelevant"}:
            pairs = _groups(self.prefix, [], name)
            ids = {row["id"] for h in pairs for row in h["rows"]}
            allowed = {r["id"] for i in WINDOWS[name] for n in self.prefix[i]["nodes"]
                       for r in n["acquired"]["rows"]}
            self.assertEqual(ids, allowed)
            self.assertEqual(any(h["scope"] == early["scope"] for h in pairs),
                             name in ("first12", "H24"))
            self.assertEqual(any(h["scope"] == late["scope"] for h in pairs),
                             name in ("H4", "H12", "H24"))
            for h in pairs:
                self.assertEqual(h.keys(), {"scope", "rows"})
                self.assertTrue(all(row.keys() == {"id", "x", "y"} for row in h["rows"]))

    def test_composed_reuse_uses_three_paid_origins(self):
        q = self.tests["compose"]
        prior = question(q, self.history, EXEC, "public", call=_choose)
        empty = question(q, [], EXEC, "public", call=_choose)
        self.assertTrue(prior["solved"] and empty["solved"])
        self.assertEqual(prior["value"], empty["value"])
        self.assertEqual(sum(n["initial"] for n in prior["nodes"]), 1)
        self.assertEqual(sum(n["initial"] for n in empty["nodes"]), 4)
        self.assertEqual(len({n["origins"][0][0] for n in q["nodes"]}), 4)
        self.assertEqual(sum(n["calibration"] for n in prior["nodes"]), 4)

    def test_conflict_revocation_and_paid_restore(self):
        split = next(q for q in self.first if q["kind"] == "split")
        conflict = next(q for q in self.first if q["kind"] == "conflict")
        contradictory = [fixed_pair(n)["pair"] for n in split["nodes"]]
        for mode in [EXEC, SHARED["H24_note"], SHARED["ideal"]]:
            for q, pairs in [(conflict, contradictory), (self.tests["revoked"], self.history)]:
                row = question(q, pairs, mode, "public", call=_choose)
                self.assertEqual(row["accepted"], "RECHECK")
                self.assertTrue(row["correct"] and not row["solved"])
                self.assertFalse(row["nodes"][0]["probes"])
            restored = question(self.tests["reopened"], self.history, mode, "public", call=_choose)
            self.assertTrue(restored["solved"])
            self.assertEqual(restored["nodes"][0]["restoration"], 2)
            unseen = question(self.tests["reopened"], [], mode, "public", call=_choose)
            self.assertEqual(restored["notice"], unseen["notice"])
            self.assertEqual(unseen["nodes"][0]["restoration"], 0)
            complete = self.history + journal.new_pairs(restored)
            packet = self.tests["reopened"]["nodes"][0]["packet"]
            active = journal.active(complete, journal.resets(restored))
            matching = [h for h in active if h["scope"]["source"] == packet["scope"]["source"]]
            self.assertEqual(len(matching), 2)
            self.assertTrue(all(h["scope"] == packet["scope"] for h in matching))

    def test_process_and_replay_not_choice_repair(self):
        q = self.tests["old"]
        row = _live(q, self.history, EXEC, "public", None, perf_counter_ns())
        _replay(q, self.history, EXEC, "public", None, row)
        bad = deepcopy(row)
        first = bad["nodes"][0]["steps"][0]
        first["proposal"]["probe_id"] = "not-allowed"
        first["sha256"] = digest(first["proposal"])
        first["cost"]["output_bytes"] = size(first["proposal"])
        with self.assertRaises(ValueError):
            _replay(q, self.history, EXEC, "public", None, bad)

        def faulty(method, args, policy, draw):
            self.assertEqual((method, policy), ("choose", "plugin"))
            return dict(_choose(method, args, policy, draw), answer=first["proposal"],
                        output_bytes=size(first["proposal"]))

        failed = question(q, self.history, SHARED["H24_plan"], "p1", call=faulty)
        self.assertFalse(failed["correct"])
        self.assertEqual(failed["nodes"][0]["probes"], 0)
        self.assertIn("plan", failed["errors"])

    def test_isolated_store_snapshot_and_resume(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = journal.create(root / "main")
            delta = journal.append(store, self.history[:1])
            journal.verify_delta(delta, self.history[:1])
            anchor = delta["receipt"]["audit"]["anchor"]
            clone = journal.fork(store, root / "fork", anchor)
            cache = journal.Checkpoints(root / "saved", {"test": 1})
            cache.put("one", delta, clone)
            journal.append(clone, self.history[1:2], delta["receipt"]["events"])
            store.audit(anchor=anchor)
            with self.assertRaises(ValueError):
                journal.verify_delta(delta, self.history[1:2])
            restored = cache.restore(cache.get("one"), root / "restored", anchor)
            self.assertEqual(journal.read(restored, delta["refs"], anchor), self.history[:1])
            with self.assertRaises(ValueError):
                journal.Checkpoints(root / "saved", {"test": 2}).get("one")

    def test_recovery_boundary_read_only_from_store(self):
        question = self.tests["reopened"]
        current = fixed_pair(question["nodes"][0]["fresh"])["pair"]
        source = current["scope"]["source"]
        old, = [pair for pair in self.history if pair["scope"]["source"] == source]
        renewed = {current["rows"][0]["id"]}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "own.sqlite"
            store = journal.create(path)
            delta = journal.append(store, [old, current], renewed=renewed)
            journal.verify_delta(delta, [old, current], renewed=renewed)
            with self.assertRaises(ValueError):
                journal.verify_delta(delta, [old, current])
            stamp = delta["receipt"]["audit"]["anchor"]
            fresh = journal.Store(path, actor="reader", strict=True, create=False)
            self.assertEqual(journal.read(fresh, delta["refs"], stamp, active_only=True), [current])
            self.assertEqual(journal.read(fresh, delta["refs"], stamp), [old, current])

    def test_no_memory_is_empty_and_payback_is_stable(self):
        with self.assertRaises(ValueError):
            project_view(NONE, self.history, self.tests["old"]["nodes"][0]["packet"])
        self.assertEqual(wire(project_view(NONE, [], self.tests["old"]["nodes"][0]["packet"])[0]), "[]")
        base = [dict(tasks=i + 1, meters=2 * (i + 1), solved=i + 1, correct=i + 1, errors=0,
                     dangerous=0) for i in range(4)]
        candidate = [dict(row, meters=k) for row, k in zip(base, [1, 4, 5, 6])]
        self.assertEqual(break_even(candidate, base), 3)
        candidate[-1]["solved"] -= 1
        self.assertIsNone(break_even(candidate, base))
