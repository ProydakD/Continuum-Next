"""Офлайн-проверки структуры источников: без GitHub, Node и ключа."""
import json
import unittest
from copy import deepcopy

from src.sources.overlap import fingerprints
from src.sources.provider import events
from src.sources.snapshots import LAB, SOURCES, manifests
from src.sources.verify import validate


class SourceTest(unittest.TestCase):
    def test_family_partition_and_manifest(self):
        projects = manifests("dev") + manifests("heldout")
        self.assertEqual(len(projects), len(SOURCES))
        self.assertEqual({m["family"] for m in projects}, set(SOURCES))
        self.assertEqual(5, len({r for m in projects for r in m["roots"]}))
        self.assertEqual({"humanize": "donor", "pluralize": "calibration"},
                         {m["family"]: m["role"] for m in manifests("dev")})
        self.assertEqual({"heldout"}, {m["role"] for m in manifests("heldout")})
        for split, expected in (("dev", 16), ("heldout", 24)):
            for meta in manifests(split):
                self.assertEqual(split, meta["split"])
                validate(meta)
            rows = events(split)
            self.assertEqual(expected, len(rows))
            self.assertEqual(expected, len({r["event"] for r in rows}))
            self.assertEqual(expected, len({(r["old_sha"], r["new_sha"]) for r in rows}))

    def test_reject_duplicate_missing_target_or_answer_field(self):
        meta = manifests("dev")[0]
        for kind in ("missing", "duplicate", "target", "answer", "label"):
            damaged = deepcopy(meta)
            rows = damaged["events"]
            if kind == "missing":
                rows.pop()
            elif kind == "duplicate":
                rows[1] = rows[0]
            elif kind == "target":
                rows[0]["target_index"] ^= 1
            elif kind == "answer":
                rows[0]["inputs"][0]["answer"] = "unexpected"
            else:
                rows[0]["label"] = True
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                validate(damaged)

    def test_reject_unrelated_snapshot(self):
        damaged = manifests("dev")[0]
        record = damaged["events"][0]
        record["new_sha"] = "1" * 40
        with self.assertRaises(ValueError):
            validate(damaged)

    def test_split_and_copy_boundaries(self):
        with self.assertRaises(ValueError):
            events("all")
        rows = events("dev")
        rows[0]["inputs"][0]["args"].clear()
        self.assertTrue(events("dev")[0]["inputs"][0]["args"])

    def test_overlap_evidence(self):
        report = json.loads((LAB / "corpus" / "overlap.json").read_bytes())
        self.assertEqual(10, len(report["pairs"]))
        for row in report["pairs"]:
            for key, n in row["intersections"].items():
                if key != "kinds":
                    self.assertEqual(0, n, (row["pair"], key))
        self.assertEqual(fingerprints("a = 1 \n")[:1], fingerprints("A=1")[:1])
        self.assertTrue(fingerprints("arg=1 " * 15)[1])

    def test_exclusion_ledger(self):
        rows = json.loads((LAB / "corpus" / "selection.json").read_bytes())
        self.assertEqual([1, 2, 3, 4, 5], [r["order"] for r in rows])
        self.assertEqual(set(SOURCES), {r["family"] for r in rows})
        for row in rows:
            meta = json.loads((LAB / row["manifest"]).read_bytes())
            self.assertEqual(meta["family"], row["family"])
            self.assertNotIn(row["excluded_example"]["new_sha"], {r["new_sha"] for r in meta["events"]})
