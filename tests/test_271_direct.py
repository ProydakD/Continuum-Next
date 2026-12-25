"""В прямом ответе должен быть исходный план для записи, а не только остаток."""
import asyncio
import importlib.util
import json
import sys
import unittest
from unittest.mock import patch

from continuum_next import ConflictError
from continuum_next.ledger import canonical
from examples import planning_session as ex
from test_270_interfaces import InterfaceFixture
from test_cn_delivery import snapshot


OBJECTIVES = ("score", "one_probe", "note_rank")


class DirectRows(InterfaceFixture, unittest.TestCase):
    def setUp(self):
        plans = list(ex.experiments())
        west = next(p for p in plans if p["id"] == "test.west")
        # Два разных набора и порядка: ни список датчиков, ни объединение не подходят.
        plans.append(dict(west, id="other.west", cost=4, hypotheses=["south", "west", "north"]))
        west["hypotheses"] = ["west", "north"]
        west["outcomes"] = [dict(id="on", excludes=["north"]), dict(id="off", excludes=["west"])]
        with patch.object(ex, "experiments", return_value=plans):
            super().setUp()
        policy = self.options["policy"]
        policy["confirmations"].insert(0, dict(experiment="other.west", hypothesis="west", outcome="on"))
        self.policy_file.write_text(json.dumps(policy), encoding="utf-8")
        self.options.update(direct_confirmation=True)
        self.rev = ex.record(self.db, self.key, 3, ex.measure(self.root, "north") + ex.measure(self.root, "south"))

    def test_each_plan_keeps_its_own_list_and_order(self):
        before = snapshot(self.db.path)
        for objective in OBJECTIVES:
            with self.subTest(objective=objective):
                answer = self.db.recommend(self.key, **dict(self.options, objective=objective))
                self.assertEqual(answer["reason"], "direct_observation_required")
                self.assertEqual((answer["target"], answer["recommended"], answer["required_outcome"]),
                                 ("west", "test.west", "on"))
                self.assertFalse(answer["verified"])
                self.assertEqual([(r["id"], r.get("hypotheses"), r["remaining_hypotheses"])
                                  for r in answer["ranked"]],
                                 [("test.west", ["west", "north"], ["west"]),
                                  ("other.west", ["south", "west", "north"], ["west"])])
        self.assertEqual(snapshot(self.db.path), before)

    def test_direct_rows_across_pages_and_changed_parameters(self):
        template = next(p for p in ex.experiments() if p["id"] == "test.west")
        policy = self.options["policy"]
        keys = [f"extra.west.{i:03d}" for i in range(120)]
        rev = self.rev
        for start in range(0, len(keys), 16):
            batch = [dict(template, id=key, cost=5) for key in keys[start:start + 16]]
            rev = ex.record(self.db, self.key, rev, batch)
        policy["confirmations"].extend(dict(experiment=k, outcome="on", hypothesis="west") for k in keys)
        first = self.db.recommend(self.key, **self.options)
        self.assertLess(len(first["ranked"]), first["totals"]["ranked"])
        rows = []
        page = first
        while True:
            self.assertLessEqual(len(canonical(page).encode()), 24576)
            rows.extend(page["ranked"])
            if page["next_offset"] is None:
                break
            self.assertGreater(page["next_offset"], page["offset"])
            page = self.db.recommend(self.key, **self.options, snapshot=first["snapshot"], offset=page["next_offset"])
        self.assertEqual([r["id"] for r in rows], ["test.west", "other.west", *keys])
        for row in rows[2:]:
            self.assertEqual(row["hypotheses"], template["hypotheses"])
            self.assertEqual(row["remaining_hypotheses"], ["west"])
        resume = dict(self.options, snapshot=first["snapshot"], offset=first["next_offset"])
        changed = dict(policy, confirmations=policy["confirmations"][:-1])
        for options in (dict(resume, max_cost=5), dict(resume, policy=changed)):
            with self.assertRaisesRegex(ValueError, "snapshot"):
                self.db.recommend(self.key, **options)

    def test_truncated_attempt_is_atomic_and_full_plan_records_actual_measurement(self):
        answer = self.db.recommend(self.key, **self.options)
        row = answer["ranked"][0]
        self.assertIn("hypotheses", row)
        proof, trial = ex.measure(self.root, answer["target"], plan=row)
        self.assertEqual((trial["experiment"], trial["hypotheses"]), (row["id"], row["hypotheses"]))
        before = snapshot(self.db.path)
        audit = self.db.audit(diagnostics=True)
        with self.assertRaisesRegex(ValueError, "hypotheses must match"):
            ex.record(self.db, self.key, self.rev, [proof, dict(trial, hypotheses=row["remaining_hypotheses"])])
        self.assertEqual(self.db.get_task(self.key)["revision"], self.rev)
        self.assertEqual(self.db.audit(diagnostics=True), audit)
        self.assertEqual(snapshot(self.db.path), before)
        with self.assertRaises(ConflictError):
            self.db.finish_task(self.key, "Готово", conclusions=["west"], expected_revision=self.rev, **ex.TARGET)
        self.assertEqual(snapshot(self.db.path), before)
        rev = ex.record(self.db, self.key, self.rev, [proof, trial])
        confirmed = self.db.recommend(self.key, **self.options)
        self.assertEqual(confirmed["reason"], "already_confirmed")
        self.assertEqual(confirmed["confirmed_by"],
                         dict(attempt=trial["id"], evidence_id=proof["id"], experiment=row["id"]))
        self.assertFalse(confirmed["verified"])
        self.assertEqual(self.db.finish_task(self.key, "Готово", conclusions=["west"],
                                             expected_revision=rev, **ex.TARGET)["completion"], "verified")

    def test_reader_uses_the_selected_plan_but_not_its_expected_outcome(self):
        (self.root / "west").write_bytes(b"0")
        released = self.db.checkpoint_task(self.key, "Измерить", "Передача", expected_revision=self.rev)
        measured = ex.independent_reader(self.root, self.key, released["revision"])
        self.assertEqual(measured["outcome"], "off")
        trial = self.db.handoff(self.key)["attempts"][-1]
        self.assertEqual((trial["experiment"], trial["hypotheses"]), ("test.west", ["west", "north"]))
        self.assertNotEqual(self.db.recommend(self.key, **self.options)["reason"], "already_confirmed")

    def test_fact_without_attempt_can_support_delivery_but_does_not_confirm_a_probe(self):
        proof, _ = ex.measure(self.root, "west")
        rev = ex.record(self.db, self.key, self.rev, [proof])
        answer = self.db.recommend(self.key, **self.options)
        self.assertEqual(answer["reason"], "hypothesis_not_open")
        self.assertNotIn("confirmed_by", answer)
        done = self.db.finish_task(self.key, "Готово", conclusions=["west"], expected_revision=rev, **ex.TARGET)
        self.assertEqual(done["completion"], "verified")


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class DirectInterfaces(InterfaceFixture, unittest.IsolatedAsyncioTestCase):
    async def test_same_direct_rows_and_confirmation_on_three_interfaces(self):
        from mcp import Client, StdioServerParameters

        rev = ex.record(self.db, self.key, 3, ex.measure(self.root, "north") + ex.measure(self.root, "south"))
        params = StdioServerParameters(command=sys.executable, args=[*self.argv, "serve"])
        async with Client(params, mode="legacy", read_timeout_seconds=45) as client:
            for reason in ("direct_observation_required", "already_confirmed"):
                before = snapshot(self.db.path)
                for objective in OBJECTIVES:
                    options = dict(self.options, objective=objective, direct_confirmation=True)
                    expected = self.db.recommend(self.key, **options)
                    cli = await asyncio.to_thread(self.cli, options)
                    self.assertEqual(cli.returncode, 0, cli.stderr)
                    self.assertEqual(json.loads(cli.stdout), expected)
                    reply = await client.call_tool("continuum_recommend", dict(task_id=self.key, **options))
                    self.assertFalse(reply.is_error, str(reply.content)[:500])
                    answer = reply.structured_content
                    self.assertEqual(answer, expected)
                    self.assertLessEqual(len(canonical(answer).encode()), 24576)
                    self.assertEqual(answer["reason"], reason)
                    self.assertFalse(answer["verified"])
                    if reason == "direct_observation_required":
                        self.assertEqual(answer["recommended"], "test.west")
                        self.assertEqual(answer["ranked"][0].get("hypotheses"), ["north", "south", "west"])
                    else:
                        self.assertEqual(answer["confirmed_by"],
                                         dict(attempt="trial.west", evidence_id="sample.west", experiment="test.west"))
                self.assertEqual(snapshot(self.db.path), before)
                if reason == "direct_observation_required":
                    entries = ex.measure(self.root, answer["target"], plan=answer["ranked"][0])
                    ex.record(self.db, self.key, rev, entries)
