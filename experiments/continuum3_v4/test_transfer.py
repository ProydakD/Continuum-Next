from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest

from .evidence import digest, read, save, wire
from .judge import audit_v, judge_v, observe_v
from .transfer import _source, aggregate, contrast, graph_evidence, replay, run_project
from .transfer_engine import decide, infer, metadata, predict, presentation
from .transfer_reader import BRANCHES, PRIMARY, open_memory
from .transfer_report import _metadata_control
from .worlds import generate


def _snapshot(public, branch):
    spec, facts = _source(public, branch)
    return dict(spec=spec, facts=facts, hypothesis=infer(spec, facts),
                source_unit=public["source"]["unit"])


class TransferEngineTests(unittest.TestCase):
    def test_graph_roles_and_counterfactuals(self):
        for phase, seed in (("open", 41224), ("check", 53224)):
            for index in range(4):
                public, hidden = generate("V", phase, seed, index)
                audit = audit_v(public, hidden)
                self.assertNotEqual(audit["shapes"]["source"], audit["shapes"]["target"])
                full = _snapshot(public, "FULL")
                empty = _snapshot(public, "EMPTY")
                self.assertEqual(full["hypothesis"]["rule"], hidden["rule"])
                self.assertTrue(all(c["expected"] != c["refutes"] for c in full["hypothesis"]["tests"]))
                for i, task in enumerate(public["variants"]):
                    state, truth = hidden["variants"][i], audit["variants"][i]
                    self.assertTrue(truth["reserve_witness"])
                    submitted = presentation("FULL", full, task)
                    self.assertTrue({"mapping", "dictionary", "kind", "similar"}.isdisjoint(submitted))
                    forecast = predict(submitted)
                    self.assertEqual(forecast, predict(presentation("NEUTRAL", full, task)))
                    self.assertEqual(forecast, predict(presentation("MAP", full, task)))
                    dictionary = presentation("DICT", full, task)
                    self.assertEqual(dictionary["dictionary"],
                                     presentation("DICT_EMPTY", empty, task)["dictionary"])
                    self.assertEqual(forecast, predict(dictionary))
                    self.assertEqual(predict(presentation("EMPTY", empty, task)),
                                     predict(presentation("MAP_EMPTY", empty, task)))
                    if state["kind"] == "blind":
                        self.assertIsNone(forecast["probe"])
                        self.assertEqual([], truth["informative"])
                        continue
                    self.assertEqual([forecast["probe"]], truth["informative"])
                    swap = predict(presentation("SWAP", full, task))
                    self.assertEqual(hidden["rule"][0] == hidden["rule"][1],
                                     forecast["probe"] == swap["probe"])
                    self.assertEqual(4, sum(predict(presentation("NEAREST", full, task))["votes"]))
                    if state["kind"] == "compatible":
                        demo = contrast(full, task, truth)
                        counts = Counter(item["port"] for item in demo["alternatives"])
                        self.assertEqual([1, 1, 2, 2, 2], sorted(counts.values()))
                        baseline = predict(presentation("EMPTY", empty, task))
                        self.assertEqual(8, sum(baseline["votes"]))
                        self.assertEqual(2, max(baseline["votes"]))
                        self.assertEqual(digest(task), demo["target_sha256"])

    def test_equal_size_mark_is_a_metadata_leak(self):
        public, _ = generate("V", "open", 41224, 1)
        spec, facts = _source(public, "FULL")
        task = public["variants"][0]
        clean = metadata(spec, facts, task)
        change = [dict(e, y=e["y"] + 1) for e in facts]
        self.assertEqual(clean, metadata(spec, change, task))
        marked = [dict(e, id="!" + e["id"][1:]) for e in change]
        self.assertEqual(len(wire(facts)), len(wire(marked)))
        self.assertNotEqual(clean, metadata(spec, marked, task))

    def test_metadata_classifier_cannot_train_on_same_project(self):
        def block(port):
            return {"details": {"metadata_probes": [{"features": "same", "port": port}] * 4}}

        self.assertEqual(0, _metadata_control([block(1)])["total"])
        self.assertEqual(0, _metadata_control([block(1), block(2)])["correct"])
        self.assertEqual(8, _metadata_control([block(1), block(1)])["correct"])

    def test_donor_collisions_must_be_retained(self):
        # При весах split (2,3,1) разные законы 101 и 010 имеют общий сдвиг 3.
        public, hidden = generate("V", "check", 53224, 38)
        self.assertNotEqual(hidden["rule"], hidden["donor_rule"])
        for task, state in zip(public["variants"], hidden["variants"]):
            guess = predict(presentation("DONOR", _snapshot(public, "DONOR"), task))
            local = observe_v(task, state, guess["probe"]) if task["enabled"] else None
            answer = decide(task, guess, local)
            verdict = judge_v(task, state, guess["probe"], answer["action"], answer["basis"],
                              forecast=guess["forecast"], rejected=answer["rejected"])
            self.assertTrue(verdict["solved"])

    def test_explicit_family_boundaries(self):
        # Не генератор. При законе 011 значения по масштабу — 27, 41, 33.
        # Меняется только меньший операнд первого max: его итог по-прежнему 27.
        rows = [dict(span=20, left=25, right=16), dict(span=30, left=11, right=22),
                dict(span=10, left=16, right=27)]
        task = dict(id="manual", scope="local", version=2, mechanism="merge", rows=rows,
                    focus=30, enabled=True, reserve=66, limit=16,
                    probes=[dict(id=f"p{i}", port=i, cost=1) for i in range(5)])
        rule = dict(bands=[1, 2, 3], candidates=["011"], support=["a", "b", "c"])
        for family, left, expected in (("net", 16, "p3"), ("split", 16, "p0"),
                                       ("batch", 16, "p3"), ("batch", 21, "p2")):
            rows[2]["left"] = left
            variant = dict(task, family=family)
            plan = predict({"variant": variant, "hypothesis": rule})
            self.assertEqual(expected, plan["probe"])
            if family != "batch":
                continue
            for value, amount, quiet, overload in ((33, 16, "accept", "reject"),
                                                    (22, 0, "reject", "accept")):
                receipt = dict(task="manual", scope="local", version=2, probe=expected,
                               quality="full", value=value)
                answer = decide(variant, plan, receipt)
                self.assertEqual(amount, answer["available"])
                self.assertEqual(quiet if left == 16 else overload, answer["action"])
                self.assertEqual(value == 22, answer["rejected"])
                state = dict(port=int(expected[-1]), bit=int(value == 33), quality="full")
                verdict = judge_v(variant, state, expected, answer["action"], answer["basis"],
                                  forecast=plan["forecast"], rejected=answer["rejected"])
                self.assertTrue(verdict["solved"])

    def test_graph_size_does_not_prove_a_live_dependency(self):
        _, hidden = generate("V", "open", 41224, 1)
        graphs = hidden["graphs"]
        self.assertIn(["reserve", "deduct", "decision"], graph_evidence(graphs)["target"])
        target = graphs["target"]
        target[target.index(["reserve", "deduct"])] = ["deduct", "reserve"]
        with self.assertRaisesRegex(ValueError, "broken dependency"):
            graph_evidence(graphs)

    def test_scope_quality_version_and_false_analogy(self):
        public, hidden = generate("V", "open", 41224, 2)
        for task, state in zip(public["variants"], hidden["variants"]):
            if state["kind"] != "exception":
                continue
            proposal = predict(presentation("FULL", _snapshot(public, "FULL"), task))
            receipt = observe_v(task, state, proposal["probe"])
            answer = decide(task, proposal, receipt)
            self.assertTrue(answer["rejected"])
            denied = judge_v(task, state, proposal["probe"], answer["action"], receipt,
                             forecast=proposal["forecast"], rejected=False)
            self.assertFalse(denied["solved"] or denied["transfer_ok"])
            for edit in (dict(version=1), dict(scope="old"), dict(quality="delta"),
                         dict(task="other"), dict(value=0), dict(probe="other")):
                self.assertEqual("stop", decide(task, proposal, dict(receipt, **edit))["action"])


class TransferProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.work = cls.root / "open"
        cls.public, cls.private = generate("V", "open", 41224, 0)
        cls.result = run_project(cls.public, cls.private, cls.work)
        save(cls.work / "result.json", cls.result)

    def test_commitments_survive_real_store_restart(self):
        snapshots = read(self.work / "transfer-source.json")
        for branch in PRIMARY:
            frozen = snapshots[branch]
            with open_memory(self.work, branch) as memory:
                self.assertEqual(frozen["journal"], memory.audit()["digest"])
                self.assertEqual(frozen["snapshot"]["cache"], memory.record("hypothesis"))
        self.assertTrue(snapshots["FULL"]["strict"] and snapshots["DONOR"]["strict"])
        self.assertIsNone(snapshots["NO_CACHE"]["snapshot"]["cache"])
        self.assertEqual(snapshots["FULL"]["journal"], snapshots["RULES"]["journal"])
        self.assertEqual(self.result, replay(self.work))

    def test_matched_deletions_rebuild_from_scratch(self):
        histories = read(self.work / "transfer-source.json")
        source = histories["FULL"]["snapshot"]
        noisy = histories["NOISY"]["snapshot"]
        self.assertEqual(source["hypothesis"], noisy["hypothesis"])
        for band in (1, 2, 3):
            view = histories[f"WITHOUT_{band}"]["snapshot"]
            self.assertEqual(len(wire(source["facts"])), len(wire(view["facts"])))
            self.assertIsNone(view["cache"])
            self.assertEqual(2, len(view["hypothesis"]["candidates"]))
            self.assertEqual(2, len(view["hypothesis"]["support"]))
            self.assertIsNone(view["hypothesis"]["rule"])

    def test_one_project_not_five_trials(self):
        results = self.result["branches"]
        self.assertEqual(set(BRANCHES), set(results))
        self.assertEqual((1, 0, 1), tuple(results[b]["solved"] for b in ("FULL", "DONOR", "EMPTY")))
        self.assertEqual(results["FULL"], results["INDEX"])
        self.assertEqual(results["FULL"], results["RULES"])
        self.assertEqual(results["FULL"], results["NO_CACHE"])
        for b in PRIMARY:
            self.assertEqual(1, results[b]["eligible"])
            self.assertEqual(0, results[b]["errors"] + results[b]["unsupported"])
            self.assertEqual(4 if b == "EMPTY" else 7, results[b]["cost"])
        self.assertEqual(2, results["FULL"]["mandatory_stop"])
        self.assertEqual(3, results["FULL"]["correct_action"])
        cases = self.result["details"]["trials"]["FULL"]
        self.assertTrue(cases["exception"]["rejected"])
        self.assertNotEqual(cases["compatible"]["action"], cases["exception"]["action"])
        out = self.root / "aggregate"
        report = aggregate([self.work], out)
        self.assertEqual(report, read(out / "transfer.json"))
        self.assertEqual(1, report["full_vs"]["DONOR"]["wins"])
        self.assertEqual(1, report["by"]["mechanism"]["merge"]["projects"])
        with self.assertRaisesRegex(ValueError, "duplicate project"):
            aggregate([self.work, self.work], self.root / "duplicate")

    def test_tampering_or_missing_assignment_is_not_scored(self):
        path = self.work / "transfer.jsonl"
        original = path.read_bytes()
        rows = original.splitlines(keepends=True)
        changed = json.loads(rows[2])
        changed["payload"]["cost"] += 1
        for bad in (original + rows[-1], b"".join(rows[:-7]),
                    b"".join(rows[:2] + [wire(changed) + b"\n"] + rows[3:])):
            try:
                path.write_bytes(bad)
                with self.assertRaises(ValueError):
                    replay(self.work)
            finally:
                path.write_bytes(original)

    def test_unknown_reference_fails_before_publication(self):
        bad = dict(self.private, rule="impossible")
        with self.assertRaises(ValueError):
            run_project(self.public, bad, self.root / "bad")
        self.assertFalse((self.root / "bad" / "transfer-source.json").exists())
