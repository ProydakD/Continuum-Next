"""Применение копии требует живого основания именно в читаемой проекции."""
from hashlib import sha256
import unittest
from unittest.mock import patch

from continuum_next import ConflictError
from continuum_next.compact import expand_context
from continuum_next.ledger import canonical
import test_origin_basis
import test_review_scope


class OriginMode(unittest.TestCase):
    def setUp(self):
        self.lab = test_origin_basis.OriginBasis()
        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()
        self.store = self.lab.store
        self.target = dict(version="v1", conditions="prod", require_origin=True)
        self.rule = dict(kind="constraint", scope="client", reason="Причина копии", conditions="prod",
                         source="b", sha256=self.lab.hashes["b"])

    def publish(self, *, extra=(), depth=1):
        self.source = self.lab.origin(extra=extra)
        self.inner = self.outer = self.lab.publish(self.source)
        for index in range(depth):
            self.outer = self.store.publish_rule(
                f"copy{index}", "Текст копии", expected_revision=0, origin_task=self.outer,
                origin_evidence="primary", **self.rule)["id"]

    def edit(self, *entries):
        self.store.reopen_task(self.source, "new review", "record", expected_revision=3)
        self.store.claim_task(self.source, expected_revision=4)
        self.store.checkpoint_task(self.source, "verify", "note", entries=list(entries), expected_revision=5)

    def context(self, **kwargs):
        opts = dict(self.target, task_id=self.outer, for_use=True, limit=1)
        opts.update(kwargs)
        return expand_context(self.store.context(**opts))

    def assert_blocked(self, task, claim, reason):
        issue = dict(task_id=task, claim=claim, reason=reason)
        plain = self.context(require_origin=False)["matches"][0]
        self.assertEqual(plain["claims"][-1]["action"], "use")
        diagnostic = self.context(for_use=False)["matches"][0]
        self.assertEqual(diagnostic["rule"]["origin_issue"], issue)
        self.assertEqual(diagnostic["rule"]["text"], "Текст копии")
        before = self.store.audit(diagnostics=True)
        with (patch.object(self.store, "_observe", wraps=self.store._observe) as watch,
              patch.object(self.store, "_connect", wraps=self.store._connect) as connect):
            result = self.context()
            self.assertEqual((watch.call_count, connect.call_count), (1, 1))
            brief = self.store.brief(self.outer, max_bytes=1024, **self.target)
            self.assertEqual((watch.call_count, connect.call_count), (2, 2))
        self.assertEqual(self.context(full_scan=True), result)
        self.assertEqual(self.context(fit_compact=True), result)
        self.assertEqual(self.store.audit(diagnostics=True), before)
        card, = result["matches"]
        self.assertFalse(card["rule"]["usable"])
        self.assertEqual(card["rule"]["origin_issue"], issue)
        self.assertEqual([row["id"] for row in card["claims"]], ["dep.1", "rule"])
        for row in card["claims"]:
            self.assertFalse(row["usable"])
            self.assertEqual(row["action"], "recheck")
            self.assertNotIn("text", row)
            for obs in row["evidence"]:
                self.assertNotIn("text", obs)
                self.assertFalse(obs["active"])
        self.assertEqual(brief["decisions"], [])
        self.assertEqual(brief["warnings"][0]["claim"], "rule")
        self.assertEqual(brief["warnings"][0]["origin_issue"], issue)
        self.assertEqual(brief["next_check"], dict(operation="review", task_id=task, claim=claim))
        self.assertLessEqual(len(canonical(brief).encode()), 1024)
        for marker in ("Текст копии", "Причина копии", "meter calibrated"):
            self.assertNotIn(marker, canonical([result, brief]))

    def test_long_chain_loses_prerequisite_even_if_each_publication_still_supported(self):
        self.publish(depth=24)
        self.edit(self.lab.proof("c", "A"), dict(kind="withdraw", target="a", reason="old"))
        self.assert_blocked(self.source, "A", "basis_break")

    def test_withdrawn_primary(self):
        self.publish()
        self.edit(dict(kind="withdraw", target="b", reason="old"))
        self.assert_blocked(self.source, "B", "observation_withdrawn")

    def test_reused_primary_id_does_not_restore_retired_or_replaced_origin(self):
        self.publish()
        self.store.retire_rule("b", "retired", expected_revision=1)
        self.assert_blocked(self.inner, "rule", "retired")
        self.store.publish_rule("b", "replacement", expected_revision=2, project_version="v1", **self.rule)
        self.assert_blocked(self.inner, "rule", "replaced")

    def test_shared_support_survives_without_text_of_the_withdrawn_alternative(self):
        self.publish(extra=[self.lab.proof("c", "A")])
        self.edit(dict(kind="withdraw", target="a", reason="outdated"))
        parent, rule = self.context()["matches"][0]["claims"]
        self.assertEqual(rule["action"], "use")
        old, fresh = parent["evidence"]
        self.assertFalse(old["active"])
        self.assertNotIn("text", old)
        self.assertTrue(fresh["active"])
        self.assertEqual(fresh["source"], "c")
        decision, primary = self.store.brief(self.outer, **self.target)["decisions"]
        self.assertEqual(decision["evidence"], [fresh["id"]])
        self.assertEqual(primary["action"], "use")

    def test_copy_from_dep_requires_that_specific_observation_not_an_alternative(self):
        self.publish(extra=[self.lab.proof("c", "A")], depth=0)

        def copy(source, evidence):
            return self.store.publish_rule(
                f"from.{source}", "Калибровка", origin_task=self.inner, origin_evidence=evidence,
                expected_revision=0, **dict(self.rule, source=source, sha256=self.lab.hashes[source]))["id"]

        first = copy("a", "dep.1.1")
        second = copy("c", "dep.1.2")
        self.assertEqual(self.context(task_id=first)["matches"][0]["claims"][0]["action"], "use")
        self.edit(dict(kind="withdraw", target="a", reason="wrong measurement"))
        issue = dict(task_id=self.source, claim="A", reason="observation_withdrawn")
        row, = self.context(task_id=first)["matches"][0]["claims"]
        self.assertEqual(row["origin_issue"], issue)
        self.assertEqual(row["action"], "recheck")
        self.assertNotIn("text", row)
        self.assertEqual(self.store.brief(first, **self.target)["warnings"][0]["origin_issue"], issue)
        self.assertEqual(self.context(task_id=second)["matches"][0]["claims"][0]["action"], "use")

    def test_note_changes_snapshot_and_page_not_applicability(self):
        self.publish()
        before = self.store.brief(self.outer, **self.target)
        token = self.context(page="first")["next_page"]
        self.assertIsNotNone(token)
        self.edit()
        with self.assertRaises((ConflictError, ValueError)):
            self.context(page=token)
        after = self.store.brief(self.outer, **self.target)
        self.assertNotEqual(before["snapshot"], after["snapshot"])
        self.assertEqual(before["decisions"], after["decisions"])
        self.assertEqual(self.context()["matches"][0]["claims"][-1]["action"], "use")

    def test_no_inference_from_the_publication_or_focus_version(self):
        self.publish()
        for missing in ("version", "conditions"):
            opts = dict(self.target, task_id=self.outer)
            del opts[missing]
            with self.assertRaisesRegex(ValueError, missing):
                self.store.context(for_use=True, **opts)
            with self.assertRaisesRegex(ValueError, missing):
                self.store.brief(**opts)
        self.assertTrue(self.store.brief(self.source, require_origin=True)["decisions"])
        for method in (self.store.context, self.store.brief):
            with self.assertRaisesRegex(ValueError, "require_origin"):
                method(task_id=self.outer, require_origin="false")

    def test_target_and_pending_watch_preserve_local_reasons(self):
        self.publish()
        parent, rule = self.context(version="v2")["matches"][0]["claims"]
        self.assertIn("version_different", parent["reasons"])
        self.assertNotIn("prerequisite", parent["reasons"])
        self.assertIn("prerequisite", rule["reasons"])
        self.assertEqual(self.context(conditions="stage")["matches"][0]["rule"]["origin_issue"]["reason"],
                         "conditions_different")
        before = self.store.audit()
        (self.lab.root / "a").write_bytes(b"changed")
        pending = self.context()
        self.assertTrue(pending["watch"]["pending"])
        self.assertEqual(pending["matches"][0]["claims"][-1]["action"], "recheck")
        self.assertFalse(self.store.brief(self.outer, **self.target)["decisions"])
        self.assertEqual(self.store.audit(), before)

    def test_worktree_review_of_source_only_and_implicit_git_version(self):
        lab = test_review_scope.WorktreeReview()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        main, other = (lab.open(root, actor="tester") for root in (lab.main, lab.exp))
        key, ws = lab.control, lab.ws
        rule = main.publish_rule("VioletRelay", "Published", ws, kind="business", scope="client",
                                 reason="reviewed", conditions="local", source="other", expected_revision=0,
                                 sha256=sha256(lab.original).hexdigest(), origin_task=key, origin_evidence="basis")
        other.reopen_task(key, "new review", "check", ws, expected_revision=3)
        other.claim_task(key, ws, expected_revision=4)
        other.verify_source(key, "basis", ws, expected_revision=5, conditions="local",
                            reason="local change", sha256=sha256(lab.changed).hexdigest())
        other.rebuild_index(ws)
        for reader, expected in ((main, "use"), (other, "recheck")):
            target = dict(conditions="local", require_origin=True)
            brief = reader.brief(rule["id"], ws, **target)
            self.assertEqual(brief["version"], reader.project.revision)
            self.assertEqual((brief["warnings"] or brief["decisions"])[0]["action"], expected)
            current = reader.recall("VioletRelay", include_archive=False, **target)["current"]
            claim, = current["matches"][0]["claims"]
            self.assertEqual(claim["action"], expected)
            if expected == "recheck":
                self.assertEqual(claim["origin_issue"], dict(task_id=key, claim="note", reason="stale"))
                self.assertNotIn("Published", canonical(current))
