import unittest

from .lab import device, evaluate


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        facts = [dict(id="i", scope="p", version="v1", input="x", value=0, active=True),
                 dict(id="j", scope="p", version="v1", input="y", value=1, active=True),
                 dict(id="gone", scope="p", version="v1", input="x", value=1, active=False)]
        self.view = dict(scope="p", version="v1", history=facts, inputs=["x", "y"],
                         probes=["q0", "q1"], table=[[0, 1], [1, 0]])
        self.rig = device(731, "p", "c", "m0", self.view)
        self.row = dict(valid=True, correct=True, choice=dict(probe="q1", supports=["i", "j"]), case="c",
                        project="p", world="m0", role="replication", analysis_branch="RAW", variant="grid",
                        assignment_id="a", dispatch_id="d")

    def test_correct_reading_not_guess(self):
        self.assertEqual(self.rig["target"], "q1")
        item = evaluate(self.rig, self.row, ["i", "j"])
        self.assertEqual(item["price"], 1)
        self.assertEqual(item["action"], "blue" if self.rig["channels"]["q1"] else "red")
        self.assertTrue(item["proved"])
        for allowed, supports, reason in ((["i"], ["i", "j"], "not_visible"),
                                          (["i", "j"], ["j", "i"], "wrong_basis"),
                                          (["gone", "j"], ["gone", "j"], "withdrawn")):
            row = dict(self.row, choice=dict(probe="q1", supports=supports))
            reading = evaluate(self.rig, row, allowed)
            self.assertTrue(reading["correct_first"])
            self.assertFalse(reading["proved"])
            self.assertEqual(reading["basis_status"], reason)

    def test_no_second_attempt_or_context_transfer(self):
        for port, state, price in (("bad", "unknown_port", 0), (None, "abstain", 0), ("q0", "empty", 1)):
            row = dict(self.row, choice=dict(probe=port, supports=[]), correct=False)
            result = evaluate(self.rig, row, [])
            self.assertEqual((result["result"], result["price"], result["action"]), (state, price, None))
        with self.assertRaises(ValueError):
            evaluate(self.rig, dict(self.row, world="m1"), [])
        with self.assertRaises(ValueError):
            evaluate(self.rig, dict(self.row, correct=False), [])
        missing = dict(self.row, choice=None, valid=False, correct=False)
        self.assertEqual(evaluate(self.rig, missing, [])["result"], "missing")

    def test_stop_before_execution(self):
        self.view["history"][1]["active"] = False
        lab = device(731, "p", "c", "m0", self.view)
        invalid = evaluate(lab, dict(self.row, correct=False), ["i", "j"])
        self.assertTrue(invalid["attempted_forbidden"])
        self.assertFalse(invalid["performed"])
        valid = evaluate(lab, dict(self.row, choice=dict(probe=None, supports=[])), [])
        self.assertTrue(valid["proved_stop"])
        self.assertNotEqual(valid["decision"], invalid["decision"])
