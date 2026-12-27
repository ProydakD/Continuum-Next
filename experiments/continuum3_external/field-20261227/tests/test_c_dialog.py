"""Проверки C на миниатюре и на неизменяемых записях dev; без API и корпуса heldout."""
from copy import deepcopy
from pathlib import Path
import unittest

from src.arm_c import ACK, exchange, first, score, second
from src.arm_c.checks import check_cost, check_record, recover, restore
from src.arm_c.edges import disruptions, fixtures, fragmented, repeated, revoke
from src.arm_c.graph import closure, complete, validate
from src.arm_c.mini import mini
from src.arm_c.plan import plan, read
from src.arm_c.wire import canonical, digest, fold, roundtrip


def key(rows):
    return [dict(family=r["family"], event=r["event"], target=r["target"], basis=["p", "m"],
                 closure=["p", "m", r["target"]], action="recheck" if i % 2 else "use")
            for i, r in enumerate(rows, 1)]


def answers(rows):
    return {"answers": [dict(task=i, action=ref["action"], basis=ref["basis"]) for i, ref in enumerate(key(rows), 1)]}


class TestTransport(unittest.TestCase):
    def test_lossless(self):
        for name, obj in fixtures():
            for codec in ("native", "161", "170", "170-rows"):
                with self.subTest(case=name, codec=codec):
                    _, restored, exact = roundtrip(obj, codec)
                    self.assertTrue(exact)
                    self.assertEqual(canonical(obj), canonical(restored))
        self.assertEqual(fold([]), ["*", []])
        self.assertNotEqual(canonical(False), canonical(0))
        self.assertNotEqual(canonical({}), canonical({"x": None}))

    def test_null_projection_is_detected(self):
        base = Path(__file__).resolve().parents[1]
        rows = read(base / "counterexamples/dev_c/codec_edges.jsonl")
        bad = [r for r in rows if not r["exact"]]
        self.assertEqual([(r["case"], r["codec"]) for r in bad], [("explicit_null", "compact")])
        case = bad[0]
        self.assertNotEqual(canonical(case["original"]), canonical(restore(case["packet"], "compact")))

    def test_no_target_leak(self):
        rows = mini(1)
        other = deepcopy(rows)
        other[0]["target"] = "r2"
        for arm in ("combined", "dialog", "target", "native", "pages", "codec"):
            self.assertEqual(first(rows, arm), first(other, arm))
            self.assertNotEqual(first(rows, arm, "known"), first(other, arm, "known"))
        self.assertNotEqual(second(rows, "combined", ACK), second(other, "combined", ACK))
        rows[0]["graph"]["nodes"][0]["action"] = "use"
        with self.assertRaises(ValueError):
            first(rows, "combined")

    def test_no_cross_task_fill(self):
        rows = mini(2)
        run = exchange(rows, "combined")
        self.assertEqual(run.complete, [True, True])
        self.assertFalse(complete(run.last_nodes[1], "r2", rows[1]["graph"]["nodes"], ["r2", "m", "p"]))
        self.assertNotEqual(run.last_nodes[1][0]["current"], run.last_nodes[2][0]["current"])

    def test_controls(self):
        rows = mini(2)
        direct = exchange(rows, "dialog")
        encoded = exchange(rows, "combined")
        equal = exchange(rows, "equal")
        self.assertEqual(encoded.trace()["inputs"], direct.trace()["inputs"])
        self.assertEqual(equal.trace()["inputs"], encoded.trace()["inputs"])
        self.assertEqual(exchange(rows, "empty").complete, [False, False])
        self.assertTrue(all(m["metrics"]["critical"] for m in score(rows, key(rows), "wrong", ACK, "")))

    def test_repeated_shared_ancestors(self):
        data = repeated()
        self.assertEqual(data["requests"], 12)
        self.assertEqual(data["total_wire_bytes"], sum(t["wire_bytes"] for t in data["traces"]))

    def test_change_requires_paid_restart(self):
        for t in disruptions():
            self.assertFalse(t["delivered"])
            self.assertEqual(t["cancelled"]["state"], "restart")
            self.assertGreater(t["total_wire_bytes"], t["retry"]["wire_bytes"])
            self.assertGreater(t["estimated_input_new_session"], t["retry"]["estimated_input"])

    def test_corrupted_chains(self):
        for probe in fragmented():
            self.assertEqual(probe["rejected"], probe["case"] != "ordered")
        g = mini(1)[0]["graph"]
        self.assertEqual(len(closure(g["nodes"], ["r1", "r2"])), 4)
        g["nodes"][0]["requires"].append("r1")
        with self.assertRaises(ValueError):
            validate(g)
        g["nodes"][0]["requires"] = ["missing"]
        with self.assertRaises(ValueError):
            validate(g)
        g["nodes"][0]["requires"] = []
        g["nodes"].append(g["nodes"][0])
        with self.assertRaises(ValueError):
            validate(g)

    def test_complete_pricing(self):
        rows = mini(1)
        t = exchange(rows, "combined").trace()
        check_cost(t, "estimate", 5120)
        self.assertEqual(t["estimated_input"], 2*t["inputs"][0]["estimated_text"] + t["ack_estimate"]
                         + t["inputs"][1]["estimated_text"])
        for path in ("wire", "history", "sum"):
            bad = deepcopy(t)
            if path == "history":
                bad["inputs"][1]["estimated_input"] -= t["ack_estimate"]
            elif path == "wire":
                bad["frames"][0]["request_bytes"] = 0
            else:
                bad["estimated_input"] = -1
            with self.assertRaises(ValueError):
                check_cost(bad, "estimate", 5120)

    def test_changed_input_or_projection(self):
        rows = mini(1)
        trace = exchange(rows, "combined").trace()
        assignment = dict(scenario="late", budget=5120, unit="estimate", arm="combined")
        raw = dict(trace=trace, assignment=assignment, digest=digest(trace))
        self.assertEqual(recover(rows, assignment, trace)[0][0]["id"], "p")
        trace["frames"][0]["response"]["tasks"][0]["target"] = "r1"
        with self.assertRaises(ValueError):
            check_record(raw, assignment)
        with self.assertRaises(ValueError):
            recover(rows, assignment, trace)

    def test_reproducible_assignments(self):
        rows = mini(8)
        labels = plan(rows)
        self.assertEqual(len(labels), len({e["session_id"] for e in labels}))
        self.assertEqual(labels, plan(rows))
        with self.assertRaises(ValueError):
            plan(rows[:-1])


class TestReader(unittest.TestCase):
    def setUp(self):
        self.rows = mini(2)

    def grade(self, reply, **options):
        return [r["metrics"] for r in score(self.rows, key(self.rows), "combined", ACK, reply, **options)]

    def test_action_and_all_grounds(self):
        answer = answers(self.rows)
        self.assertEqual([r["success"] for r in self.grade(canonical(answer))], [1, 1])
        answer["answers"][0]["basis"] = ["p"]
        self.assertEqual([r["success"] for r in self.grade(canonical(answer))], [0, 1])
        answer["answers"][0]["action"] = "use"
        self.assertTrue(self.grade(canonical(answer))[0]["critical"])
        self.assertTrue(revoke()["scored"][1]["metrics"]["critical"])

    def test_missing_duplicate_excess(self):
        good = answers(self.rows)
        for body in ("", "{}", "[]", '{"answers":[],"answers":[]}', canonical({"answers": good["answers"][:1]}),
                     canonical({"answers": good["answers"] * 2}), canonical(good) + "\n{}",
                     canonical(dict(good, extra=True))):
            self.assertFalse(any(r["success"] for r in self.grade(body)))
        self.assertFalse(any(r["metrics"]["success"] for r in score(self.rows, key(self.rows), "combined",
                                                                     "{}", canonical(good))))
        with self.assertRaises(ValueError):
            score(self.rows, key(self.rows) * 2, "combined", ACK, canonical(good))
        missing = score(self.rows, key(self.rows), "combined", None, None)
        self.assertTrue(all(row["status"] == "invalid" for row in missing))

    def test_true_input_budget(self):
        reply = canonical(answers(self.rows))
        self.assertTrue(all(r["success"] for r in self.grade(reply, actual_input=5120)))
        self.assertTrue(all(r["overflow"] and not r["success"] for r in self.grade(reply, actual_input=5121)))
        with self.assertRaises(ValueError):
            self.grade(reply, actual_input=False)
        partial = self.grade(reply, budget=896)
        self.assertEqual([item["success"] for item in partial], [1, 0])
        self.assertIn("false_use", partial[1]["incidents"])
