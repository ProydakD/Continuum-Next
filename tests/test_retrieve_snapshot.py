"""Ссылки из retrieve дочитываются только на снимке принятого решения."""
import unittest
from unittest.mock import patch

from continuum_next import ConflictError
from continuum_next.ledger import canonical
import test_origin_basis
import test_select_refs
import test_selection_pages
from test_select_refs import measured
from test_selection_pages import size


LIVE = dict(strict=True, require_origin=True, joint=True)


class RetrieveOriginSnapshot(unittest.TestCase):
    def test_origin_reopen_watch_and_withdrawal(self):
        lab = test_origin_basis.OriginBasis()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        store = lab.store
        source = lab.origin()
        quote = "Измерение ⏱." * 120
        rule = store.publish_rule("latency", "Use benchmark", kind="business", scope="client", reason=quote,
                                  conditions="prod", source="b", sha256=lab.hashes["b"], origin_task=source,
                                  origin_evidence="b", expected_revision=0)["id"]
        request = dict(task_id=rule, claim_ids=["rule"], version="v1", conditions="prod")

        def select():
            reply = store.retrieve(**request, max_bytes=2048)
            self.assertLessEqual(size(reply), 2048)
            self.assertEqual((reply["status"], reply["fallback"], reply["next_page"]),
                             ("partial", "evidence_refs", None))
            self.assertNotIn("Измерение", canonical(reply))
            pin = reply["result"]
            self.assertTrue(pin["joint"]["usable"])
            self.assertTrue(pin["included"][0]["evidence"][0]["text_omitted"])
            return pin

        def read(pin):
            result = store.handoff(**request, **LIVE, live=True, revision=pin["revision"], head=pin["head"],
                                   watch_digest=pin["watch"]["digest"], snapshot=pin.get("snapshot"),
                                   evidence_ids=["primary"])
            return result["evidence"][0]["text"]

        old = select()
        explicit = store.select(rule, ["rule"], version="v1", conditions="prod", **LIVE,
                                page="first", evidence_mode="refs", max_bytes=2048)
        self.assertEqual(read(old), quote)
        with self.subTest(stage="first"):
            self.assertEqual(old.get("snapshot"), explicit["snapshot"])
        store.reopen_task(source, "review", "read", expected_revision=3)
        fresh = select()
        self.assertEqual((fresh["revision"], fresh["head"], fresh["watch"]), (1, old["head"], old["watch"]))
        with self.subTest(stage="stale"), self.assertRaisesRegex(ConflictError, "snapshot.*restart"):
            read(old)
        with self.subTest(stage="fresh"):
            self.assertTrue(fresh.get("snapshot"))
            self.assertNotEqual(fresh["snapshot"], old.get("snapshot"))
        self.assertEqual(read(fresh), quote)

        (lab.root / "extra").write_bytes(b"v2")
        with self.assertRaises(ConflictError):
            read(fresh)
        current = select()
        self.assertEqual(read(current), quote)
        store.claim_task(source, expected_revision=4)
        store.checkpoint_task(source, "Review", "Withdrawn", expected_revision=5,
                              entries=[dict(kind="withdraw", target="b", reason="wrong measurement")])
        with self.assertRaises((ConflictError, ValueError)):
            read(current)
        blocked = store.retrieve(**request, max_bytes=2048)
        self.assertEqual(blocked["status"], "blocked")
        self.assertFalse(blocked["result"]["joint"]["usable"])
        self.assertNotIn("Измерение", canonical(blocked))


class RetrieveSnapshotBudget(unittest.TestCase):
    setUp = test_select_refs.SelectRefs.setUp
    record = test_select_refs.SelectRefs.record
    read = test_selection_pages.SelectionPages.read
    restore = test_selection_pages.SelectionPages.restore

    def test_exact_full_and_refs_boundaries_share_one_graph(self):
        task = self.record(measured("clock", quote="Ключ 🔑" * 170) +
                           measured("left", "clock", statement="✓" * 330) +
                           measured("right", "clock", statement="✓" * 330))
        request = dict(task_id=task, claim_ids=["right", "left"], version="v2", conditions="prod")

        def fetch(max_bytes, page="first"):
            with patch.object(self.store, "_selection", wraps=self.store._selection) as select:
                reply = self.store.retrieve(**request, page=page, max_bytes=max_bytes)
            self.assertEqual(select.call_count, 1)
            self.assertLessEqual(size(reply), max_bytes)
            target = reply["target"].copy()
            target["ids"] = target.pop("claim_ids")
            self.assertEqual(reply["result"], self.store.select(**target))
            return reply

        full = fetch(24576)
        self.assertEqual(full["status"], "ok")
        self.assertIn("Ключ", canonical(full))
        self.assertEqual(fetch(size(full)), full)
        refs = fetch(size(full) - 1)
        self.assertEqual((refs["status"], refs["fallback"]), ("partial", "evidence_refs"))
        self.assertNotIn("Ключ", canonical(refs))
        self.assertIsNone(refs["next_page"])
        self.assertEqual(fetch(size(refs))["result"], refs["result"])
        pages = self.read(fetch, size(refs) - 1)
        self.assertGreater(len(pages), 1)
        rows = self.restore([page["result"] for page in pages], "included", "basis", "excluded")
        self.assertEqual(rows, {group: refs["result"][group] for group in rows})
        self.assertEqual([row["id"] for row in rows["basis"]], ["clock"])
        pin = pages[0]["result"]
        follow = dict(live=True, revision=pin["revision"], head=pin["head"], snapshot=pin["snapshot"],
                      evidence_ids=["obs.clock"], **LIVE)
        self.assertEqual(self.store.handoff(**request, **follow)["evidence"][0]["text"], "Ключ 🔑" * 170 + " clock")
        with self.assertRaises(ConflictError):
            self.store.handoff(**dict(request, claim_ids=["left", "right"]), **follow)
        with self.assertRaises(ConflictError):
            self.store.with_review_scope("project").handoff(**request, **follow)
        self.assertEqual(refs["result"].get("snapshot"), pin["snapshot"])

    def test_indivisible_joint_header_requires_more_budget(self):
        env = "🌏" * 300
        task = self.record(measured("a", env=env))
        request = dict(task_id=task, claim_ids=["a"], version="v2", conditions=env)
        with self.assertRaisesRegex(ValueError, "max_bytes"):
            self.store.retrieve(**request, max_bytes=2048)
        self.assertEqual(self.store.retrieve(**request)["result"]["joint"]["target"]["conditions"], env)
