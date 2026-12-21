"""Что агент действительно получает перед повторным использованием результата."""
import json
import tempfile
import unittest
from pathlib import Path

from continuum_next import ConflictError, Store
from continuum_next.compact import compact_context, expand_context
from continuum_next.ledger import canonical
from continuum_next.report import render_report
from continuum_next.selection import select_claims


class ReuseTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.db = self.root / "study.db"
        self.store = Store(self.db, actor="pilot")

    def change(self, source, version):
        item = dict(source=source, version=version, conditions="ci", reason="Старый ответ PREVIOUS_CODE")
        digest = self.store.impact(**item)["digest"]
        self.store.impact(**item, confirm=digest)

    def test_suppress_answer_and_excerpts_not_source_or_history(self):
        key = self.store.create_task("PREVIOUS_CODE", "Проверка", "PREVIOUS_CODE")["id"]
        self.store.claim_task(key, expected_revision=1)
        entries = [
            dict(kind="claim", id="schema", text="PREVIOUS_CODE", test="PREVIOUS_CODE"),
            dict(kind="evidence", id="base", claim="schema", text="PREVIOUS_CODE",
                 source="api:orders", version="a", conditions="ci", stance="supports"),
            dict(kind="claim", id="client", text="PREVIOUS_CODE", requires=["schema"]),
            dict(kind="evidence", id="client_test", claim="client", text="PREVIOUS_CODE",
                 source="test:orders", version="1", conditions="ci", stance="supports"),
            dict(kind="attempt", id="att", status="failed", result="PREVIOUS_CODE", text="PREVIOUS_CODE",
                 version="1", source="api:orders", conditions="ci", retry_when="PREVIOUS_CODE",
                 hypotheses=["schema"], seconds=1, cost=0),
        ]
        self.store.finish_task(key, "PREVIOUS_CODE", expected_revision=2, entries=entries, conclusions=["client"])
        self.change("api:orders", "b")
        audit = self.store.audit()
        for budget in (2048, 24576):
            result = self.store.context(task_id=key, for_use=True, max_bytes=budget)
            self.assertEqual(self.store.context(task_id=key, for_use=True, max_bytes=budget, full_scan=True), result)
            self.assertLessEqual(len(canonical(result).encode()), budget)
            self.assertEqual(expand_context(compact_context(result)), result)
            self.assertNotIn("PREVIOUS_CODE", canonical(result))
            card, = result["matches"]
            self.assertEqual(card["hidden_attempts"], 1)
            self.assertIn("api:orders", canonical(card))
            self.assertTrue(all(c["action"] == "recheck" for c in card["claims"]))
        self.assertEqual([c["accepted_at_close"] for c in card["claims"]], [False, True])
        self.assertEqual([c["state"] for c in card["claims"]], ["stale", "needs_revalidation"])
        self.assertIn("PREVIOUS_CODE", canonical(self.store.context(task_id=key)))
        self.assertEqual(self.store.handoff(key, revision=3)["claims"][1]["state"], "supported")
        self.assertEqual(self.store.audit(), audit)
        with self.assertRaises(ValueError):
            self.store.context(task_id=key, for_use="1")

    def test_independent_support_scope_and_rule_metadata(self):
        key = self.store.create_task("Проверка", "Проверка", "Далее", version="v1")["id"]
        self.store.claim_task(key, expected_revision=1)
        entries = [dict(kind="claim", id="fact", text="RETAINED"),
                   dict(kind="evidence", id="old", claim="fact", text="PREVIOUS_CODE",
                        source="api:old", version="a", conditions="ci", stance="supports"),
                   dict(kind="evidence", id="live", claim="fact", text="DIRECT_EVIDENCE",
                        source="api:other", version="a", conditions="ci", stance="supports")]
        self.store.finish_task(key, "PREVIOUS_CODE", expected_revision=2, entries=entries, conclusions=["fact"])
        rule = self.store.publish_rule("orders", "PREVIOUS_CODE", scope="API", reason="PREVIOUS_CODE",
                                       kind="constraint", source="api:old", conditions="ci", version="a",
                                       expected_revision=0)
        self.change("api:old", "b")
        result = self.store.context(task_id=key, for_use=True, limit=1)
        claim = result["matches"][0]["claims"][0]
        self.assertEqual((claim["action"], claim["text"]), ("use", "RETAINED"))
        self.assertIn("DIRECT_EVIDENCE", str(result))
        self.assertNotIn("PREVIOUS_CODE", str(result))
        self.assertNotIn("PREVIOUS_CODE", str(self.store.context(task_id=rule["id"], for_use=True)))
        for criteria in ({"version": "v2"}, {"conditions": "dev"}):
            result = self.store.context(task_id=key, for_use=True, **criteria)
            self.assertEqual(result["matches"][0]["claims"][0]["action"], "recheck")
            self.assertNotIn("RETAINED", str(result))
            self.assertNotIn("DIRECT_EVIDENCE", str(result))

    def test_same_commit_and_artifact_but_job_failed_or_not_ready(self):
        commit = "1" * 40
        job = self.root / "job.json"
        config = self.root / "watch.json"
        spec = dict(kind="test", source="test:orders", conditions="ci", job="client", commit=commit, path=job.name)
        config.write_text(json.dumps({"workspace": "lab", "sources": [spec]}))
        identity = dict(source=spec["source"], version=commit, conditions="ci", sha256="d" * 64)
        receipt = dict(kind="test", job="client", environment="ci", commit=commit, artifact_sha256=identity["sha256"])
        job.write_text(json.dumps(dict(receipt, status="passed")))
        live = Store(self.db, actor="pilot", watch=config)
        key = live.create_task("API", "Проверка", "Проверить")["id"]
        live.claim_task(key, expected_revision=1)
        entries = [
            dict(kind="claim", id="schema", text="integer"),
            dict(kind="evidence", id="basis", claim="schema", text="integer", stance="supports", **identity),
            dict(kind="claim", id="client", text="OLD_RESULT", requires=["schema"]),
            dict(kind="evidence", id="sample", claim="client", text="OLD_RESULT", source="api:client",
                 version="a", conditions="ci", stance="supports"),
        ]
        live.checkpoint_task(key, "Продолжить", "Готово", expected_revision=2, release=False, entries=entries)
        rule = dict(kind="constraint", scope="Клиент", reason="Проверено", expected_revision=0, **identity)
        live.publish_rule("orders", "OLD_RESULT", **rule)
        audit = live.audit()
        for status in ("failed", "pending", "skipped", "cancelled", "unavailable"):
            job.write_text(json.dumps(dict(receipt, status=status)))
            packet = live.handoff(key)
            self.assertEqual(packet["evidence"][0]["watch_issue"], status)
            self.assertTrue(all(c["state"] == "supported" and c["watch_blocked"] for c in packet["claims"]))
            self.assertIn("Не применять", render_report(packet))
            selection = select_claims(packet, ["client"])
            self.assertEqual(selection["excluded"][0]["reason"], "watch_unconfirmed")
            self.assertNotIn("watch_blocked", live.handoff(key, revision=3)["claims"][0])
            self.assertFalse(live.project_rules()["rules"][0]["current"])
            preview = live.context(task_id=key, for_use=True)
            self.assertNotIn("OLD_RESULT", str(preview))
            self.assertEqual(preview, live.context(task_id=key, for_use=True, full_scan=True))
            self.assertFalse(live.scan()["affected_tasks"])
            with self.assertRaisesRegex(ConflictError, "watch source not confirmed"):
                live.finish_task(key, "Проверено", expected_revision=3, conclusions=["client"])
            with self.assertRaises(ConflictError):
                live.publish_rule("other", "OLD_RESULT", **rule)
            self.assertEqual(live.audit(), audit)
        incomplete = dict(receipt, status="passed")
        incomplete.pop("artifact_sha256")
        job.write_text(json.dumps(incomplete))
        self.assertEqual(live.handoff(key)["evidence"][0]["watch_issue"], "missing_artifact")
        with self.assertRaises(ConflictError):
            live.finish_task(key, "Без артефакта", expected_revision=3, conclusions=["client"])
        job.write_text(json.dumps(dict(receipt, status="passed")))
        self.assertTrue(live.project_rules()["rules"][0]["current"])
        self.assertIn("OLD_RESULT", str(live.context(task_id=key, for_use=True)))
        self.assertEqual(live.finish_task(key, "OK", expected_revision=3, conclusions=["client"])["status"], "done")
