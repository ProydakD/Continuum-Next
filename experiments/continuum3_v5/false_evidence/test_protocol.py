"""Квитанции, перестановки, пропуски и запрет повторного учёта проектов."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from .analysis import Totals, score, winner
from .batch import merge, partition
from .controller import assign, assignment, observe, reveal
from .ledger import Index, digest, encode, rows, sibling, store, write
from .policy import BASES
from .runner import answer, answer_one, plan, plan_one
from .test_policy import sample


class TestProtocol(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_freshness_and_independent_storage(self):
        row = dict(project="p", case="c", visible=sample(),
                   private=dict(outcomes=dict(cheap=1, sure=1)))
        job = assignment(row, "dev")
        self.assertNotIn("private", job)
        plans = plan_one(job, self.root)
        self.assertEqual(set(plans["storage"]), {"PROV", "SQL"})
        self.assertEqual(plans["arms"]["PROV"], plans["arms"]["SQL"])
        readings = reveal(job["trial"], row, plans)
        run = answer_one(job, plans, readings)
        self.assertEqual(run["arms"]["PROV"]["accepted"], 0)
        self.assertIsNone(run["arms"]["SPLIT"]["accepted"])
        self.assertEqual(run["arms"]["PROV"], run["arms"]["SQL"])
        for key, value in (("cost", 0), ("origin", "old"), ("id", "m0"), ("value", True)):
            changed = deepcopy(readings)
            changed["arms"]["PROV"][key] = value
            with self.assertRaises(ValueError):
                answer_one(job, plans, changed)
        foreign = deepcopy(readings)
        foreign["arms"]["PROV"] = readings["arms"]["SQL"]
        with self.assertRaises(ValueError):
            answer_one(job, plans, foreign)

    def test_missing_duplicate_reordered_replaced(self):
        path = self.root / "records.jsonl"
        a, b = [dict(trial=k, version=1) for k in ("a", "b")]
        store(path, [a, b])
        for batch, valid in (([b, a], True), ([a], False), ([a, b, b], False),
                             ([a, dict(b, version=2)], False), ([a, dict(b, trial="c")], False)):
            path.write_bytes(b"".join(encode(row) + b"\n" for row in batch))
            if valid:
                with Index(path) as checked:
                    self.assertEqual(checked["a"], a)
            else:
                with self.assertRaises(ValueError):
                    Index(path)

    def test_closed_replay_rejects_resealed_old_receipt(self):
        path, out = self.root / "dev.jsonl", self.root / "dev"
        with path.open("xb") as stream:
            for row in sibling("worlds").generate("II", "dev", 272502, 1):
                stream.write(encode(row) + b"\n")
        assign(path, out, "dev")
        plan(out, self.root, 1)
        observe(path, out)
        answer(out)
        first = score(path, out)
        runs = out / "public/runs.jsonl"
        runs.write_bytes(b"".join(reversed(runs.read_bytes().splitlines(keepends=True))))
        self.assertEqual(score(path, out, self.root / "recount"), first)
        readings = out / "public/readings.jsonl"
        records = list(rows(readings))
        observations = [r["arms"]["PROV"] for r in records if r["arms"]["PROV"]]
        observations[1]["id"] = observations[0]["id"]
        readings.unlink()
        readings.with_suffix(".lock").unlink()
        store(readings, records)
        with self.assertRaisesRegex(ValueError, "receipt"):
            score(path, out, self.root / "stale")

    def test_partition_and_duplicates(self):
        rows = list(sibling("worlds").generate("II", "dev", 272502, 3))
        path = self.root / "input.jsonl"
        for name, records in (("ok", rows[::2] + rows[1::2]), ("duplicate", rows + [rows[-1]]),
                              ("missing", rows[:-1]), ("project", rows[:42] * 3)):
            path.write_bytes(b"".join(encode(row) + b"\n" for row in records))
            if name == "ok":
                manifest = partition(path, self.root / name, 3, 2)
                self.assertEqual(len(manifest["blocks"]), 2)
                self.assertEqual(manifest["cases"], 126)
            else:
                with self.assertRaises(ValueError):
                    partition(path, self.root / name, 3, 2)

    def test_independent_roster_check_on_merge(self):
        part = dict(projects=1, cases=42, roster_sha256=digest(["one"]), parts={}, blocks=[])
        write(self.root / "manifest.json", part)
        write(self.root / "roster.json", ["another"])
        with self.assertRaisesRegex(ValueError, "roster"):
            merge(self.root, self.root, self.root)

    def test_exact_frozen_ties(self):
        ranking = {arm: dict(solved="3/4", cost="2") for arm in BASES}
        self.assertEqual(winner(ranking), min(BASES))
        ranking["SPLIT"]["cost"] = "3/2"
        self.assertEqual(winner(ranking), "SPLIT")
        ranking["INFLUENCE"]["solved"] = "4/5"
        self.assertEqual(winner(ranking), "INFLUENCE")

    def test_missing_counts_even_with_unequal_families(self):
        totals = Totals()
        for metric in ("II", "II_guard"):
            for arm in ("PROV", "SPLIT"):
                c = totals.projects[metric, "p", arm]
                c["mesh"].update(n=2, solved=1, done=2)
                c["ring"].update(n=1, solved=0, done=0)
                c["ring"]["missing/OperationalError"] += 1
        item = next(totals.stats(["p"], "SPLIT"))
        self.assertEqual(item["a"], .25)
        self.assertEqual(item["a_sum"], 1)
        self.assertEqual(item["a_hi"], .75)
        self.assertEqual(item["a_completion"], .5)
        self.assertEqual(item["a_missing"], {"OperationalError": 1})
