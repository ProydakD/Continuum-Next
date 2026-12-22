from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import blocks, public, readers, stats
from .codec import load, save, wire
from .e import execute
from .h import projects
from .h.reader import Mode, project_view
from .l.cases import slots_for
from .l.plan import preflight
from .l.reading import assess, simulate


class Stand(unittest.TestCase):
    def test_numeric(self):
        self.assertEqual(blocks.exhaustive(), 6400)
        self.assertEqual(stats.future()["n_zero_for_one_percent"], 299)
        self.assertAlmostEqual(stats.future()["power_against_zero"], .8736, places=4)

    def test_committed(self):
        for family in blocks.FAMILIES:
            spec = dict(family=family, seed=13, canonical=family == "shipping", same_number=False, draw=33)
            blocks.verify_block(blocks.make_block(spec, 1))
            rows = blocks.run_block(spec, [])
            blocks.audit_block(spec, [], rows)
            summary = stats.block_summary(rows)
            self.assertEqual(summary["old"]["1"]["delivered"], 0)
            for name in ("project", "environment", "conflict", "reissue", "axis_change"):
                self.assertEqual(summary["relevant"][name]["justified"], 4)
            self.assertEqual(summary["relevant"]["restore_reissue"]["solved"], 4)
            self.assertEqual(summary["relevant"]["irrelevant"]["solved"], 2)
            self.assertEqual(summary["relevant"]["empty"]["solved"], 2)
            rows[0]["steps"][-1]["proposal"]["value"] = -22
            with self.assertRaises(ValueError):
                blocks.audit_block(spec, [], rows)

    def test_plan_and_anchors(self):
        config = readers.example(31)
        record = readers.run(config)
        self.assertEqual(set(readers.audit(config, record).values()), {"correct"})
        row = record["arms"]["R2"]
        bad = deepcopy(row["plan"])
        bad["basis"][0]["ref"]["rule_revision"] += 1
        self.assertEqual(execute(bad, lambda: record["snapshot"])["action"], "RECHECK")
        record["receipt"]["events"].pop()
        with self.assertRaises(ValueError):
            readers.audit(config, record)

    def test_h_graph(self):
        for transfer in (True, False):
            world = projects.project(117, transfer=transfer)
            self.assertEqual(len(world["questions"]), 32)
            target, = [q for q in world["questions"] if q["kind"] == "compose"]
            self.assertGreaterEqual(len(target["nodes"]), 3)
            for node in target["nodes"]:
                shown, _ = project_view(Mode("rules", "relevant"), [], node["packet"])
                self.assertEqual(shown, [])
                self.assertEqual(len(public.hypotheses(node["packet"], shown, [])), 4)

    def test_fake_reader(self):
        slots = slots_for("unit-test")
        self.assertEqual(preflight(slots)["checked"], 48)
        slot = next(s for s in slots if s["state"] == "valid" and s["arm"] == "R1")
        proposal = simulate(slot["request"])
        self.assertTrue(assess(slot, proposal)["solved"])
        proposal["values"][-1] += 1
        self.assertTrue(assess(slot, proposal)["accepted_wrong"])
        proposal["args"]["quantity"] = True
        self.assertFalse(assess(slot, proposal)["accepted"])
        other = next(s for s in slots if s["state"] == "valid" and s["arm"] == "R2")
        wrong = simulate(other["request"])
        wrong["ids"].reverse()
        self.assertIsNone(assess(other, wrong)["execution"])

    def test_canonical(self):
        with TemporaryDirectory() as d:
            target = Path(d) / "trace.json.gz"
            save(target, [False])
            with self.assertRaises(FileExistsError):
                save(target, [0])
            self.assertEqual(wire(load(target)), "[false]")
            self.assertNotEqual(wire(load(target)), "[0]")
            with self.assertRaises(ValueError):
                wire(float("nan"))
