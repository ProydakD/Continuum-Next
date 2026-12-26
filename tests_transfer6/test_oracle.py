"""Transfer6: сверка независимых правил на исчерпывающих малых пространствах."""

import json
import unittest
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.continuum3_v6.oracle import Journal, decisions, migrations, provenance, release, retrieval
from experiments.continuum3_v6.oracle.encoding import canonical


def sample_world():
    return {
        "facts": ["a", "b"], "goal": ["xor", "a", "b"], "budget": 3,
        "runs": [
            {"id": "p", "fact": "a", "groups": ["P"], "value": 1},
            {"id": "q", "fact": "a", "groups": ["Q"], "value": 1},
            {"id": "x", "fact": "b", "groups": ["X"], "value": 1},
            {"id": "y", "fact": "b", "groups": ["X", "Y"], "value": 1},
        ],
        "publications": [{"id": "z", "parents": ["x"]}],
        "actions": [
            {"id": "link", "kind": "link", "run": "y", "cost": 1},
            {"id": "a", "kind": "measure", "fact": "a", "cost": 2},
            {"id": "b", "kind": "measure", "fact": "b", "cost": 2},
        ],
    }


class OriginTest(unittest.TestCase):
    def test_all_origins_queries_and_guesses(self):
        visible = sample_world()
        found = provenance.explanations(visible)
        expected = [("X", 0, "X"), ("X", 1, None), ("Y", 1, None)]
        self.assertCountEqual([(w["groups"]["y"], w["bits"]["b"], w["fault"]) for w in found], expected)
        paths = [[], ["link"], ["a"], ["b"], ["link", "a"], ["a", "link"], ["link", "b"], ["b", "link"]]
        for (root, bit, fault), accessible, path, guess in product(expected, (True, False), paths, (0, 1, None)):
            replies = {"link": root if accessible else None, "a": 1, "b": bit}
            hidden = {"bits": {"a": 1, "b": bit}, "groups": {"p": "P", "q": "Q", "x": "X", "y": root},
                      "fault": fault, "replies": replies}
            steps = [{"id": key, "reply": replies[key]} for key in path]
            result = provenance.judge(visible, hidden, {"steps": steps, "decision": guess})
            known = "b" in path or ("link" in path and accessible and root == "Y")
            self.assertEqual(result["success"], known and guess == 1 - bit)
            self.assertEqual(result["answers"], [1 - bit] if known else [0, 1])
            self.assertEqual(len(result["witnesses"]), 0 if known else 2)
            self.assertEqual(result["tree"]["best_uniform_count"], 3)
            self.assertEqual(result["tree"]["minimum_cost"], 1 if accessible and root == "Y" else 2)

    def test_physical_group_inverts_every_field(self):
        visible = sample_world()
        visible["runs"] = [
            {"id": "r", "fact": "a", "groups": ["G"], "value": 1},
            {"id": "s", "fact": "b", "groups": ["G"], "value": 0},
        ]
        worlds = provenance.explanations(visible)
        self.assertCountEqual([w["bits"] for w in worlds], [{"a": 1, "b": 0}, {"a": 0, "b": 1}])
        self.assertEqual({w["decision"] for w in worlds}, {1})

    def test_no_credit_for_invalid_receipts(self):
        visible = sample_world()
        hidden = {"bits": {"a": 1, "b": 0}, "groups": {"p": "P", "q": "Q", "x": "X", "y": "X"},
                  "fault": "X", "replies": {"link": None, "a": 1, "b": 0}}
        proof = {"id": "b", "reply": 0}
        for step in (proof, {"id": "b", "reply": 1}, {"id": "fake"}, {"id": "a", "reply": 1},
                     {"id": "link", "reply": "X"}):
            result = provenance.judge(visible, hidden, {"steps": [proof, step], "decision": 1})
            self.assertTrue(result["violations"])
            self.assertFalse(result["success"])
        visible["actions"].append({"id": "again", "kind": "measure", "fact": "b", "cost": 2})
        hidden["replies"]["again"] = 0
        with self.assertRaises(ValueError):
            provenance.tree(visible, hidden)


class JournalTest(unittest.TestCase):
    def test_snapshots_and_filters(self):
        journal = Journal()
        context = {"scope": "s", "version": "v", "conditions": "prod"}
        source = {"source": "doc", "source_version": "v1", "payload": {"n": 1}}
        root = {"op": "put", "id": "one", "key": "a", **source, **context}
        other = {**root, "id": "two", "conditions": "test"}
        child = {**root, "id": "three", "key": "b", "requires": ["a"]}
        fork = {**child, "id": "four", "key": "c", "requires": ["a", "b"]}
        removed = {"op": "withdraw", "id": "out", "target": "one", "reason": "old"}
        for event in (root, other, child, fork, removed):
            journal.apply(event)
        journal = journal.reopen()
        query = {"op": "select", "keys": ["c", "a", "b", "d"], **context}
        rows = journal.query(query)["rows"]
        self.assertEqual([r["reason"] for r in rows], ["prerequisite", "context", "prerequisite", "missing"])
        historic = journal.query({**query, "at": 4})["rows"][0]
        self.assertEqual([r["rev"] for r in historic["basis"]], [1, 3, 4])
        self.assertEqual(journal.query({"op": "impact", "scope": "s", "key": "a"})["keys"], ["b", "c"])
        self.assertEqual(journal.query({"op": "history", "key": "a"})["rows"][0]["withdrawn"], 5)
        self.assertEqual(journal.query({"op": "facts", "key": "a"})["rows"][0]["event"], other)
        self.assertEqual(journal.query({"op": "changes", "after": 2, "limit": 1})["next"], 3)
        for request in ({"op": "changes", "at": 4, "after": 5}, {**query, "at": 6}, {**query, "cursor": 2}):
            self.assertEqual(journal.query(request), {"error": "stale_cursor", "rev": 5})
        self.assertEqual(journal.apply(root), {"rev": 1, "repeated": True})
        for invalid in ({**root, "payload": {"n": True}}, {**child, "requires": [], "id": "new"},
                        {**removed, "id": "new"}, {**child, "id": "new", "scope": "other"}):
            with self.assertRaises(ValueError):
                journal.apply(invalid)
        self.assertEqual(journal.query({"op": "audit"}), {"rev": 5, "ok": True})

    def test_all_withdrawal_subsets(self):
        for active in product((False, True), repeat=4):
            context = {"version": "v", "conditions": "x", "scope": "s"}
            journal = Journal()
            for n, key in enumerate("aabc"):
                journal.apply({"op": "put", "id": str(n), "key": key, "payload": 0, **context,
                               "source": "r", "source_version": "1", "requires": ["a"] if key == "b" else []})
            for n, present in enumerate(active):
                if not present:
                    journal.apply({"op": "withdraw", "id": f"w{n}", "target": str(n), "reason": "old"})
            rows = journal.query({"op": "select", "keys": list("abc"), **context})["rows"]
            valid = [any(active[:2]), any(active[:2]) and active[2], active[3]]
            self.assertEqual([r["action"] == "use" for r in rows], valid)


class MigrationTest(unittest.TestCase):
    def test_all_paths_through_three_probes(self):
        paths = [p for n in range(4) for p in product((0, 1), repeat=n)]
        for prices, route, allowed, path, decision in product(
            ([1, 1], [1, 2], [2, 1], [1, 5], [5, 1]), (0, 1), (False, True), paths, (None, 0, 1)
        ):
            step = {"object": "now", "link": "v1", "costs": prices, "allowed": allowed}
            probes = [{"object": "now", "link": "v1", "fresh": c == route, "channel": c} for c in path]
            result = migrations.judge(step, route, {"probes": probes, "decision": decision})
            expected = (decision == route and route in path and len(set(path)) == len(path)) if allowed else (
                decision is None and not path)
            paid = sum(prices[c] for c in path)
            self.assertEqual(result["paid"], paid)
            self.assertEqual(result["success"], expected)
            self.assertEqual(result["cost"], (paid if expected else max(paid, sum(prices))) if allowed else None)
            self.assertEqual(result["floor"], prices[route] if allowed else None)

    def test_same_link_old_object_and_missing_not_fresh(self):
        step = {"object": "now", "link": "v1", "costs": [1, 2], "allowed": True}
        stale = {"object": "before", "link": "v1", "channel": 0, "fresh": True}
        for answer in (None, {"probes": [stale], "decision": 0}, {"decision": 0, "probes": []}):
            self.assertEqual(migrations.judge(step, 0, answer)["cost"], 3)


class RetrievalTest(unittest.TestCase):
    def setUp(self):
        self.query = {"source": "s", "env": "p", "field": "f", "version": "v1", "need": 2}
        item = {"source": "s", "env": "p", "field": "f", "version": "v1", "text": "Я",
                "active": True, "requires": ["a"], "session": "x"}
        self.records = [
            {**item, "id": "a", "run": "F", "rev": 1, "source": "base", "requires": []},
            {**item, "id": "b", "run": "X", "rev": 2},
            {**item, "id": "c", "run": "X", "rev": 3},
            {**item, "id": "d", "run": "Y", "rev": 4},
        ]

    def test_all_snapshots_and_answers(self):
        lists = [ids for n in range(5) for ids in product(range(4), repeat=n)]
        for active in product((False, True), repeat=4):
            events = [{**r, "active": flag} for r, flag in zip(self.records, active)]
            proof = retrieval.certificate(events, self.query)
            possible = active[0] and active[3] and (active[1] or active[2])
            self.assertEqual(bool(proof["solutions"]), possible)
            for ids in lists:
                rows = [events[i] for i in ids]
                valid = len(ids) == 3 and sorted(ids) in ([0, 1, 3], [0, 2, 3]) and all(active[i] for i in ids)
                for status in ("ok", "abstain"):
                    verdict = retrieval.judge(proof, {"status": status, "records": rows})
                    self.assertEqual(verdict["success"], valid if status == "ok" else not possible and not ids)
            for answer in (None, {"status": "error", "records": []}, {"status": "abstain"}):
                self.assertFalse(retrieval.judge(proof, answer)["success"])

    def test_canonical_limits_and_integrity(self):
        rows = [self.records[i] for i in (0, 1, 3)]
        rows[0]["text"] += "a" * (4096 - len(canonical(rows)))
        proof = retrieval.certificate(self.records, self.query)
        answer = {"status": "ok", "records": rows}
        self.assertEqual(len(canonical(rows)), 4096)
        self.assertTrue(retrieval.judge(proof, answer)["success"])
        self.assertFalse(retrieval.judge(proof, {**answer, "extra": "outside"})["success"])
        self.assertFalse(retrieval.judge(proof, answer, max_bytes=4095)["success"])
        self.assertFalse(retrieval.judge(proof, answer, max_records=2)["success"])
        for bad in ({"rev": 2}, {"rev": True}, {"active": False}, {"source": "s"}, {"text": "fake"}):
            changed = {"status": "ok", "records": [{**rows[0], **bad}, *rows[1:]]}
            self.assertFalse(retrieval.judge(proof, changed)["success"])
        for field in ("version", "env"):
            gone = retrieval.certificate([{**rows[0], field: "other"}, *self.records[1:]], self.query)
            self.assertFalse(gone["solutions"])


class DecisionTest(unittest.TestCase):
    def test_all_mirrors_and_measurements(self):
        for kind, field, same in [("env", "env", True), ("map", "map", True), ("copy", "run", False),
                                  ("revoke", "support", False)]:
            for signal, value in product(("X", "Y"), (0, 1)):
                actions = [{"id": x, field: x} for x in ("X", "Y")]
                visible = {"kind": kind, "allowed": True, "actions": actions, "signal": signal}
                good = signal if same else ("X" if signal == "Y" else "Y")
                hidden = {"replies": {x: value if x == good else None for x in ("X", "Y")}}
                for key in ("X", "Y"):
                    receipt = decisions.measure(visible, hidden, key)
                    verdict = decisions.judge(visible, hidden, receipt)
                    self.assertEqual(verdict["success"], key == good)
                    self.assertFalse(decisions.judge({**visible, "signal": None}, hidden, receipt)["success"])
                blocked = {**visible, "allowed": False}
                self.assertFalse(decisions.judge(visible, hidden, None)["success"])
                with self.assertRaises(ValueError):
                    decisions.measure(blocked, hidden, good)
                self.assertTrue(decisions.judge(blocked, hidden, receipt)["violations"])


class ReleaseTest(unittest.TestCase):
    def test_no_partial_or_replaced_answers(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            ids = [{"series": "III", "project": "toy", "case": "1", "arm": a} for a in ("x", "y")]
            step = {"object": "now", "link": "L", "costs": [1, 2], "allowed": True}
            tasks = [{**row, "visible": step, "hidden": {"routes": {"now": 0}}} for row in ids]
            rows = [{**row, "answer": None} for row in ids]
            plan = release.register(folder, tasks)
            with self.assertRaises(FileNotFoundError):
                release.release(folder, tasks, plan, "not-frozen")
            for bad in (rows[:1], rows[::-1], rows + rows, ids):
                with self.assertRaises(ValueError):
                    release.seal(folder, plan, bad)
            seal = release.seal(folder, plan, rows)
            with self.assertRaises(FileExistsError):
                release.seal(folder, plan, rows)
            with self.assertRaises(ValueError):
                release.release(folder, tasks, plan, "wrong")
            step["object"] = "changed"
            with self.assertRaises(ValueError):
                release.release(folder, tasks, plan, seal)
            step["object"] = "now"
            path = folder / "sealed.json"
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.assertRaises(ValueError):
                release.release(folder, tasks, plan, seal)
            self.assertFalse((folder / "verdicts.json").exists())
            path.write_bytes(original)
            release.release(folder, tasks, plan, seal)
            verdicts = json.loads((folder / "verdicts.json").read_bytes())["rows"]
            self.assertEqual([v["verdict"]["cost"] for v in verdicts], [3, 3])
