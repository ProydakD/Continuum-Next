"""Игрушечный пример с дешёвой ловушкой и дорогой гарантией."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .controls import open_example
from .ledger import sibling
from .policy import ARMS, Model


def sample():
    history = [
        dict(id="a", origin="A", part="x", bit=0, active=True),
        dict(id="b", origin="B", part="y", bit=0, active=True),
        dict(id="c", origin="C", part="z", bit=1, active=True),
        dict(id="d", origin="D", part="z", bit=1, active=True),
        dict(id="stale", origin="E", part="x", bit=1, active=False),
    ]
    instruments = [
        dict(id="cheap", parts=["x", "z"], origin="U", cost=1, kind="trusted"),
        dict(id="sure", parts=["x", "y"], origin="V", cost=3, kind="trusted"),
    ]
    return dict(parts=list("xyz"), goal=dict(order=list("xyz"), initial=0), history=history,
                fault_limit=1, budget=1, probes=instruments)


class TestPolicy(unittest.TestCase):
    def test_expensive_probe_can_be_necessary(self):
        model = Model(sample())
        self.assertEqual(len(model.worlds), 3)
        self.assertEqual(model.plan("PROV")["risks"], ["A", "B"])
        self.assertEqual(model.plan("PROV")["probe"], "sure")
        self.assertEqual(model.plan("SPLIT")["probe"], "cheap")
        self.assertEqual(model.plan("INFLUENCE")["probe"], "cheap")
        self.assertIsNone(model.answer("SPLIT", "cheap", 1)["accepted"])
        first = model.answer("PROV", "sure", 0)
        second = model.answer("PROV", "sure", 1)
        self.assertEqual((first["accepted"], first["faults"]), (1, []))
        self.assertEqual((second["accepted"], second["faults"]), (0, None))
        self.assertTrue(second["needed"])

    def test_proposal_not_proof(self):
        model = Model(sample())
        for arm in ("MAJORITY", "CONSISTENCY"):
            outcome = model.answer(arm, None, None)
            self.assertEqual(outcome["proposal"], 1)
            self.assertIsNone(outcome["accepted"])

    def test_aliases_and_stale(self):
        visible = sample()
        initial = Model(visible)
        visible["history"].extend(dict(visible["history"][0], id=f"new{i}") for i in range(10))
        model = Model(visible)
        for arm in ARMS:
            self.assertEqual(initial.plan(arm), model.plan(arm))
        self.assertEqual(len(model.lineage()["groups"]), 4)
        self.assertEqual(model.lineage()["inactive"], ["stale"])
        visible["history"][0]["bit"] ^= 1
        with self.assertRaisesRegex(ValueError, "copies"):
            Model(visible)

    def test_common_fault_and_copy_blindness(self):
        visible = sample()
        visible["history"][1]["origin"] = "A"
        model = Model(visible)
        self.assertEqual(len(model.worlds), 4)
        self.assertEqual(model.answer("PROV", "sure", 2)["faults"], ["A"])
        for row in visible["history"][:2]:
            visible["history"].append(dict(row, id=row["id"] + "2", origin=row["id"] + "2"))
        self.assertEqual(Model(visible).answers, [1])

    def test_repeat_and_missing(self):
        visible = sample()
        visible["probes"] = [dict(id="r", parts=["x"], origin="A", kind="repeat", cost=1)]
        for inputs in (visible, dict(visible, probes=[])):
            model = Model(inputs)
            self.assertIsNone(model.plan("PROV")["probe"])
            self.assertIsNone(model.answer("PROV", None, None)["accepted"])
        self.assertEqual(Model(visible).answer("PROV", "r", 0)["survivors"], 3)

    def test_empty_model_mandates_stop(self):
        visible = sample()
        for i in range(2):
            visible["history"].append(dict(id=f"conflict{i}", part="z", active=True,
                                          origin=f"sensor{i}", bit=0))
        model = Model(visible)
        self.assertFalse(model.worlds)
        for arm in ARMS:
            self.assertIsNone(model.answer(arm, None, None)["accepted"])

    def test_differential_open_oracle(self):
        rows = list(sibling("worlds").generate("II", "dev", 272502, 1))
        proofs = sibling("oracle").certify_many("II", rows)
        for row, proof in zip(rows, proofs, strict=True):
            model = Model(row["visible"])
            self.assertEqual(model.worlds, Model(row["visible"], exhaustive=True).worlds)
            self.assertEqual(len(model.worlds), len(proof["worlds"]))
            for probe, leaves in proof["after"].items():
                for leaf in leaves:
                    result = model.answer("PROV", probe, leaf["reading"])
                    self.assertEqual(result["accepted"], leaf["answer"])
                    self.assertEqual(result["faults"], leaf["faults"])

    def test_open_example(self):
        with TemporaryDirectory() as work:
            example = open_example(Path(work))
        self.assertIsNone(example["neutral"])
        self.assertEqual(example["outcomes"]["F"]["state"], dict(faults=["C"], target=12))
        self.assertEqual(example["outcomes"]["G"]["state"], dict(faults=[], target=13))
