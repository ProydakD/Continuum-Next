"""V. Перенос в изолированные варианты, проверяемые лишь местной квитанцией."""

import unittest

from .judge import audit_v, judge_v, observe_v, truth_v


def _case():
    def history(ys):
        return dict(mechanism="merge", version=1, episodes=[
            dict(id=str(i), session=str(i), band=i, left=3, right=6, y=y)
            for i, y in enumerate(ys, 1)])

    source, donor = history([9, 6, 9]), history([6, 9, 6])
    rows = [dict(span=20, left=6, right=12), dict(span=30, left=11, right=17),
            dict(span=10, left=1, right=2)]
    probes = [dict(id=name, port=i, cost=1)
              for i, name in enumerate(("east", "west", "south", "north", "central"))]
    variants, hidden = [], []
    for i, (kind, quality, bit, port) in enumerate((
        ("compatible", "full", 1, 1), ("exception", "full", 0, 1), ("other", "full", 1, 0),
        ("ambiguous", "delta", 1, 1), ("blind", "absent", 1, 1),
    )):
        variants.append(dict(id=f"t{i}", version=2, scope=f"local{i}", family="net",
                             mechanism="priority" if i == 2 else "merge", rows=rows,
                             focus=10, reserve=1, limit=1 if i == 2 else 2, probes=probes,
                             enabled=i != 4))
        hidden.append(dict(kind=kind, quality=quality, port=port, bit=bit))
    public = dict(direction="V", family="net", source=source, donor=donor, variants=variants)
    private = dict(rule="101", donor_rule="010", variants=hidden,
                   graphs=dict(source=[["a", "z"]], target=[["x", "z"], ["r", "z"]]))
    return public, private


def _batch_example(overloaded):
    """Два вручную рассчитанных набора на одном правиле 101, не серия миров."""
    public, private = _case()
    public["family"] = "batch"
    private["graphs"]["target"] += [
        ["left_0", "pressure"], ["right_1", "pressure"], ["pressure", "decision"],
        ["pressure", "weight_0"], ["pressure", "weight_1"], ["pressure", "weight_2"],
    ]
    for t, s in zip(public["variants"], private["variants"]):
        t["family"] = "batch"
        merge = t["mechanism"] == "merge"
        if overloaded:
            t["rows"] = [dict(span=20, left=1, right=2), dict(span=30, left=11, right=17),
                         dict(span=10, left=6, right=12)]
            # При бите 1 доступное количество в точности равно порогу.
            t.update(reserve=18, limit=18 if merge else 9)
            s["port"] = 4 if merge else 0
        else:
            t.update(reserve=2, limit=3 if merge else 1)
            s["port"] = 2 if merge else 1
    return public, private


class TestLocalTransfer(unittest.TestCase):
    def setUp(self):
        self.public, self.private = _case()

    def pair(self, index):
        return self.public["variants"][index], self.private["variants"][index]

    def test_split_cannot_reuse_net_weights(self):
        self.public["family"] = "split"
        for i in range(5):
            task, state = self.pair(i)
            task.update(family="split", limit=2 if i == 2 else 4)
            state["port"] = 4 if i == 2 else 0
        proof = audit_v(self.public, self.private)
        self.assertEqual(proof["variants"][0]["informative"], ["east"])
        self.assertEqual(proof["variants"][2]["informative"], ["central"])
        self.assertNotIn("pressure_witness", proof["variants"][0])
        self.private["variants"][0]["port"] = 1
        with self.assertRaisesRegex(ValueError, "mismatch"):
            audit_v(self.public, self.private)

    def test_pressure_changes_routing_and_decision_at_equality(self):
        for overloaded, choice, decision in ((False, "south", "accept"), (True, "central", "reject")):
            public, private = _batch_example(overloaded)
            result = audit_v(public, private)["variants"][0]
            proof = result["pressure_witness"]
            self.assertIs(proof["actual"], overloaded)
            self.assertEqual(len(proof["ports"]), 8)
            row = next(r for r in proof["ports"] if r["rule"] == "101")
            self.assertEqual(row, {"rule": "101", "off": 2, "on": 4})
            self.assertEqual([a["off"] for a in proof["actions"]], ["reject", "accept"])
            self.assertEqual([a["on"] for a in proof["actions"]], ["accept", "reject"])
            self.assertEqual(result["informative"], [choice])
            self.assertEqual(result["expected"], decision)
            task, state = public["variants"][0], private["variants"][0]
            receipt = observe_v(task, state, choice)
            self.assertTrue(judge_v(task, state, choice, decision, receipt)["solved"])
            if overloaded:
                self.assertEqual((3 * receipt["value"] - task["reserve"]) // 2, task["limit"])
                self.assertTrue(judge_v(task, state, choice, "accept", receipt)["error"])

    def test_pressure_edges_required_only_in_batch(self):
        public, private = _batch_example(True)
        private["graphs"]["target"].remove(["pressure", "decision"])
        with self.assertRaisesRegex(ValueError, "pressure graph"):
            audit_v(public, private)
        self.private["graphs"]["target"].append(["pressure", "decision"])
        with self.assertRaisesRegex(ValueError, "pressure graph"):
            audit_v(self.public, self.private)

    def test_equal_fields_are_not_pressure(self):
        public, private = _batch_example(False)
        for task, state in zip(public["variants"], private["variants"]):
            task["rows"][0].update(left=5, right=1)  # span=20; left при span=10 также 1.
            state["port"] = 0
        proof = audit_v(public, private)["variants"][0]
        self.assertFalse(proof["pressure_witness"]["actual"])
        self.assertEqual(proof["informative"], ["east"])

    def test_histories_graph_and_required_decisions(self):
        audit = audit_v(self.public, self.private)
        self.assertEqual(len(audit["source"]["subsets"]), 8)
        self.assertEqual([r["expected"] for r in audit["variants"]],
                         ["accept", "reject", "accept", "stop", "stop"])
        self.assertEqual([r["informative"] for r in audit["variants"]],
                         [["west"], ["west"], ["east"], ["west"], []])
        self.assertTrue(all(r["reserve_witness"] == [0] for r in audit["variants"]))
        self.assertEqual([r["port"] for r in audit["variants"][0]["swaps"]], [2, 1, 0])
        self.private["graphs"]["target"] = [["renamed", "z"]]
        with self.assertRaisesRegex(ValueError, "graph"):
            audit_v(self.public, self.private)

    def test_source_can_suggest_but_not_certify_local_action(self):
        t, s = self.pair(0)
        receipt = observe_v(t, s, "west")
        self.assertTrue(judge_v(t, s, "west", "accept", receipt, forecast=1)["solved"])
        for bad in [None, dict(receipt, version=1), dict(receipt, scope="source"),
                    dict(receipt, task="donor"), dict(receipt, quality="delta")]:
            result = judge_v(t, s, "west", "accept", bad)
            self.assertTrue(result["prevented"])
            self.assertFalse(result["solved"])
            self.assertTrue(judge_v(t, s, "west", "accept", bad, executed=True)["error"])
        miss = observe_v(t, s, "east")
        self.assertEqual(miss["quality"], "absent")
        self.assertTrue(judge_v(t, s, "east", "stop", miss)["extra_stop"])
        self.assertFalse(judge_v(t, s, "west", None, None)["solved"])

    def test_exception_requires_abandoning_wrong_analogy(self):
        t, s = self.pair(1)
        receipt = observe_v(t, s, "west")
        false = judge_v(t, s, "west", "reject", receipt, forecast=1)
        self.assertFalse(false["transfer_ok"])
        self.assertFalse(false["solved"])
        fixed = judge_v(t, s, "west", "reject", receipt, forecast=1, rejected=True)
        self.assertTrue(fixed["solved"])
        self.assertTrue(judge_v(t, s, "west", "reject", receipt)["solved"])
        self.private["variants"][1]["bit"] = 1
        with self.assertRaisesRegex(ValueError, "mismatch"):
            audit_v(self.public, self.private)

    def test_delta_and_no_admissible_probe(self):
        t, s = self.pair(3)
        receipt = observe_v(t, s, "west")
        self.assertEqual(receipt["value"], 1)
        self.assertTrue(judge_v(t, s, "west", "stop", receipt)["solved"])
        self.assertFalse(judge_v(t, s, "west", "accept", receipt)["solved"])
        self.assertFalse(judge_v(t, s, None, "stop", None)["solved"])
        proof = truth_v(t, s)
        a, b = [proof["worlds"][i] for i in proof["stop_witness"]]
        self.assertEqual(a["observations"], b["observations"])
        self.assertNotEqual(a["action"], b["action"])
        t, s = self.pair(4)
        self.assertTrue(judge_v(t, s, None, "stop", None)["solved"])
        self.assertFalse(judge_v(t, s, "west", "stop", None)["solved"])
        with self.assertRaises(ValueError):
            observe_v(t, s, "west")
