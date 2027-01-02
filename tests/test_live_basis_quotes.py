"""Живые цитаты предка доступны только для пар, нужных выбранным выводам."""
from itertools import product
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store


def observation(claim, env):
    key = f"{env}.{claim}"
    return dict(kind="evidence", id=key, claim=claim, source=f"meter.{claim}", version="r1",
                conditions=env, stance="supports", text=f"reading {key}")


class LiveBasisQuotes(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Store(Path(scratch.name) / "journal.db", actor="tester")
        self.task = self.store.create_task("Exports", "Check", "Prepare", version="v1")["id"]
        self.store.claim_task(self.task, expected_revision=1)
        self.store.checkpoint_task(self.task, "Check", "Measured", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="a", text="Export available"), observation("a", "prod"), observation("a", "qa"),
            dict(kind="claim", id="b", text="File valid", requires=["a"]), observation("b", "prod"),
            dict(kind="claim", id="c", text="Preview valid", requires=["a"]), observation("c", "qa"),
        ])
        self.store.verify_source(self.task, "qa.a", expected_revision=3, conditions="qa",
                                 version="r1", reason="QA calibration")
        self.before = self.store.audit()

    def tearDown(self):
        self.assertEqual(self.store.audit(), self.before)

    def select_live(self, claims, **options):
        target = dict(version="v1", strict=True, require_origin=True, **options)
        refs = self.store.select(self.task, claims, page="first", evidence_mode="refs", **target)
        pin = dict(live=True, claim_ids=claims, revision=refs["revision"], head=refs["head"],
                   snapshot=refs["snapshot"], **target)
        return refs, pin

    def assert_readable(self, refs, pin, expected):
        active = [(row["id"], obs) for row in refs["basis"] + refs["included"] for obs in row["evidence"]]
        self.assertCountEqual([obs["id"] for _, obs in active], expected)
        for claim, obs in active:
            self.assertTrue(obs["text_omitted"])
            self.assertNotIn("text", obs)
            key = obs["id"]
            quote = self.store.handoff(self.task, evidence_ids=[key], **pin)
            self.assertEqual(quote["evidence"], [dict(id=key, claim=claim, text=f"reading {key}")])

    def test_dependent_quotes_follow_only_the_selected_pair(self):
        for conditions, joint in product((None, "prod"), (False, True)):
            with self.subTest(conditions=conditions, joint=joint):
                target = dict(conditions=conditions, joint=joint)
                refs, pin = self.select_live(["b"], **target)
                full = self.store.select(self.task, ["b"], page="first", version="v1", strict=True,
                                         require_origin=True, **target)
                self.assertEqual(full["snapshot"], refs["snapshot"])
                self.assertEqual(full["basis"][0]["evidence"][0]["text"], "reading prod.a")
                self.assert_readable(refs, pin, ["prod.a", "prod.b"])
                for keys in (["qa.a"], ["prod.a", "qa.a"]):
                    with self.assertRaisesRegex(ValueError, "evidence is unavailable"):
                        self.store.handoff(self.task, evidence_ids=keys, **pin)
                for page in (full, refs):
                    with self.subTest(mode=page["evidence_mode"]):
                        ancestor, = page["basis"]
                        self.assertEqual(ancestor["id"], "a")
                        if joint:
                            self.assertNotIn("inapplicable", ancestor)
                        else:
                            inactive, = ancestor["inapplicable"]
                            self.assertEqual((inactive["id"], inactive["conditions"]), ("qa.a", "qa"))
                            self.assertFalse({"text", "verification", "text_omitted"} & inactive.keys())

    def test_independent_and_shared_ancestors_keep_each_needed_pair(self):
        cases = [
            (["a"], dict(conditions="qa"), ["qa.a"]),
            (["b", "c"], {}, ["prod.a", "qa.a", "prod.b", "qa.c"]),
            (["a", "b"], {}, ["prod.a", "qa.a", "prod.b"]),
            (["a", "b"], dict(joint=True), ["prod.a", "prod.b"]),
        ]
        for claims, options, expected in cases:
            with self.subTest(claims=claims, options=options):
                refs, pin = self.select_live(claims, **options)
                self.assertEqual([row["id"] for row in refs["basis"]], [] if "a" in claims else ["a"])
                self.assert_readable(refs, pin, expected)

    def test_incompatible_children_do_not_authorize_joint_quotes(self):
        refs, pin = self.select_live(["b", "c"], joint=True)
        self.assertFalse(refs["joint"]["usable"])
        self.assertEqual(refs["joint"]["reason"], "no_common_target")
        self.assertEqual(refs["basis"] + refs["included"], [])
        with self.assertRaisesRegex(ValueError, "evidence is unavailable"):
            self.store.handoff(self.task, evidence_ids=["qa.a"], **pin)

    def test_historical_selection_keeps_the_qa_measurement(self):
        history = self.store.select(self.task, ["b"], revision=4, page="first")
        self.assertFalse(history["live"])
        inactive, = history["basis"][0]["inapplicable"]
        self.assertEqual(inactive["verification"]["reason"], "QA calibration")
        self.assertEqual(inactive["text"], "reading qa.a")
        refs = self.store.select(self.task, ["b"], revision=4, page="first", evidence_mode="refs")
        ref, = refs["basis"][0]["inapplicable"]
        self.assertTrue(ref["text_omitted"])
        self.assertNotIn("text", ref)
        quote = self.store.handoff(self.task, evidence_ids=[ref["id"]], revision=4, head=refs["head"], live=False)
        self.assertEqual(quote["evidence"], [dict(id="qa.a", claim="a", text="reading qa.a")])
