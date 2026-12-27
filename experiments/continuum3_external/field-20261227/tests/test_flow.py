"""Регрессионные проверки регистрации и швов между стендами и исполнителями."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src import arm_a, arm_c, metered
from src.arm_c.mini import mini
from src.arm_b.block import run_block
from src.arm_b.diagnostics import page
from src.files import canonical, parse, read
from src.observations import confirm_plan, read_c, session_row
from src.readers import jobs, score_a, training, TRAIN
from src.replay import classify
from test_a import fixture, reply
from test_c_dialog import key


class Accounting(unittest.TestCase):
    def test_strict_json(self):
        for text in ['{"a":1,"a":2}', '{"value":NaN}', '{"value":Infinity}']:
            with self.assertRaises(ValueError):
                parse(text)

    def test_tokens_are_subtotals_and_no_tools(self):
        usage = dict(input_tokens=12, output_tokens=7, total_tokens=19,
                     input_tokens_details=dict(cached_tokens=4, cache_write_tokens=5,
                                              cache_write_tokens_details=dict(ttl_12h_tokens=2)),
                     output_tokens_details=dict(reasoning_tokens=3))
        cost = metered.usage_cost(usage)
        self.assertAlmostEqual(cost["estimated_usd_micro"], 3*8+4*.4+3*10+2*20+7*40)
        self.assertEqual(cost["conservative_usd_micro"], 12*20+7*40)
        for bad in (dict(usage, total_tokens=22), dict(usage, input_tokens=0, total_tokens=7),
                    dict(usage, output_tokens_details=dict(reasoning_tokens=8))):
            with self.assertRaises(ValueError):
                metered.usage_cost(bad)
        body = metered.request("one", "continue", "two")
        self.assertEqual([(i["role"], i["content"]) for i in body["input"]],
                         [("user", "one"), ("assistant", "continue"), ("user", "two")])
        self.assertNotIn("previous_response_id", body)
        self.assertEqual(body["tools"], [])
        self.assertFalse(body["store"])

    def test_budget_does_not_authorize_ambiguous_retry(self):
        with TemporaryDirectory() as d, patch.object(metered, "LEDGER", Path(d)):
            packet = metered.request("one")
            with metered.locked():
                metered.authorize("trial", 1, packet)
                with self.assertRaises(FileExistsError), metered.locked():
                    self.fail("duplicate spend")
            self.assertEqual(metered.reserved(), metered.bound(packet))
            with self.assertRaisesRegex(ValueError, "already"):
                metered.authorize("trial", 1, packet)
            with patch.object(metered, "LIMIT", metered.reserved() + 1):
                with self.assertRaisesRegex(ValueError, "ceiling"):
                    metered.authorize("new", 1, packet)

    def test_real_development_sessions_recover(self):
        seen = set()
        for job in jobs("instrument"):
            obs = session_row(job)
            self.assertEqual(len(set(obs["response_ids"]) - seen), 2)
            seen.update(obs["response_ids"])
            self.assertLessEqual(obs["input_tokens"], job["budget"])
            self.assertEqual(len(read_c(job, obs)), 8)

    def test_isolated_donors(self):
        raw = score_a("donor")
        self.assertEqual(learning := training(raw), read(TRAIN))
        self.assertEqual(len(set(learning["sessions"].values())), 3)
        confirm_plan("donor", raw)
        with self.assertRaises(ValueError):
            confirm_plan("donor", raw[:-1])
        with self.assertRaises(ValueError):
            confirm_plan("donor", [raw[0], *raw[:-1]])
        with self.assertRaises(ValueError):
            training([*raw[:-1], dict(raw[-1], split="heldout")])


class Guards(unittest.TestCase):
    def test_false_refusal_is_independent_of_repeated_id_order(self):
        cards, checks, truth = fixture()
        _, plan = arm_a.begin(cards, "donor", 1)
        initial = reply(plan)
        _, assigned = arm_a.advance(plan, checks, initial)
        valid_ids = {row["event"] for row in truth if row["action"] == "use"}
        item = next(r for r in plan["items"] if r["event"] in valid_ids)
        for order in [("use", "recheck"), ("recheck", "use")]:
            final = canonical(dict(answers=[dict(id=item["id"], action=a, basis="K") for a in order]))
            observed = arm_a.estimate(plan, assigned, truth, initial, final)
            m = next(r["metrics"] for r in observed if r["event"] == item["event"])
            self.assertTrue(m["false_refusal"] and m["refusal"])
            self.assertEqual(m["success"], 0)

    def test_technical_rerun_is_full(self):
        record = dict(old_sha="a", new_sha="b", family="synthetic", inputs=[{}, {}, {}, {}])
        def observe(_, side):
            return page(["a" if side == "before" else "A", "odd", "equal", "equal"])
        evidence, _ = run_block(record, "joint", observe, None, technical_retry=True)
        self.assertIn("technical_retry", evidence["fallback"])
        self.assertEqual(len(evidence["fresh"]), 12)
        self.assertEqual(evidence["jobs"], ["all"])

    def test_corrupt_envelope_cannot_suppress_false_use(self):
        batch = mini(1)
        response = '{"answers":[{"task":1,"action":"use","action":"stop","basis":[]}]}'
        m = arm_c.score(batch, key(batch), "combined", arm_c.ACK, response)[0]["metrics"]
        self.assertIn("false_use", m["incidents"])
        self.assertEqual(m["success"], 0)
        response = '{"answers":[{"task":1,"action":"recheck","basis":[]}],"extra":1}'
        m = arm_c.score(batch, key(batch), "empty", arm_c.ACK, response)[0]["metrics"]
        self.assertIn("decision_without_chain", m["incidents"])
        # If all nodes are already present but ACK is invalid, reject the answer, not the transport.
        m = arm_c.score(batch, key(batch), "native", "", response)[0]["metrics"]
        self.assertEqual(m["success"], 0)
        self.assertNotIn("decision_without_chain", m["incidents"])

    def test_decision_precedence(self):
        estimate = dict(macro=.06, per_family=dict(a=.06, b=.06, c=.06), omit_family=dict(a=.06, b=.06, c=.06))
        options = dict(valid=True, critical=0, adequate=True, guards=True)
        self.assertEqual(classify("C", estimate, **options), "replicate")
        self.assertEqual(classify("B", estimate, **options), "inconclusive")
        self.assertEqual(classify("C", dict(estimate, macro=0), **options), "reject")
        self.assertEqual(classify("C", estimate, **dict(options, critical=1)), "reject")
        self.assertEqual(classify("A", estimate, **dict(options, critical=1, valid=False)), "blocked")
        self.assertEqual(classify("A", estimate, **dict(options, guards=False)), "inconclusive")
        self.assertEqual(classify("A", dict(estimate, omit_family={"a": 0.0}), **options), "inconclusive")
