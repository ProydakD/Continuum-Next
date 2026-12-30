"""Совместное применение выводов по одной паре условий и версии."""
from itertools import combinations, permutations
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical
from continuum_next.selection import select_claims
from continuum_next.watch import Watch


def claim(key, *parents):
    return dict(kind="claim", id=key, text="statement " + key, requires=list(parents), test="repeat " + key)


def proof(key, env, **fields):
    source = key + "." + env
    return dict(kind="evidence", id=source, source=source, claim=key, stance="supports",
                text="sample " + source, version="meter", conditions=env, **fields)


class JointSelection(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Store(Path(scratch.name) / "journal.db", actor="tester")

    def prepare(self, entries, version="v1"):
        task = self.store.create_task("SLA", "limits", "measure", version=version)["id"]
        self.store.claim_task(task, expected_revision=1)
        self.store.checkpoint_task(task, "more", "measured", entries=entries, expected_revision=2, release=False)
        return task

    def assert_empty(self, result):
        self.assertFalse(result["joint"]["usable"])
        self.assertEqual(result["joint"]["target_count"], 0)
        self.assertEqual(result["included"], [])
        self.assertEqual(result["basis"], [])
        for field in ("text", "scope", "test", "evidence", "inapplicable", "suggested_check", "withdrawal"):
            self.assertNotIn('"' + field + '"', canonical(result))

    def test_pairwise_agreement_is_insufficient_for_strict_finish(self):
        task = self.prepare([
            claim("A"), proof("A", "prod"), proof("A", "dev"),
            claim("B"), proof("B", "stage"), proof("B", "dev"),
            claim("C"), proof("C", "prod"), proof("C", "stage"),
            claim("D"), proof("D", "dev"), proof("D", "stage"), proof("D", "prod"),
        ])
        ids = list("ABC")
        before = self.store.audit()
        ordinary = self.store.select(task, ids, strict=True)
        self.assertNotIn("joint", ordinary)
        self.assertEqual([row["id"] for row in ordinary["included"]], ids)
        for pair in combinations(ids, 2):
            self.assertTrue(self.store.select(task, list(pair), joint=True)["joint"]["usable"])
        failed = self.store.select(task, ids, joint=True)
        self.assert_empty(failed)
        self.assertEqual(failed["joint"], dict(usable=False, reason="no_common_target", blocking_ids=ids,
                                              target_count=0))
        for ordering in permutations(ids):
            self.assertEqual(self.store.select(task, list(ordering), joint=True), failed)
        extended = self.store.select(task, list("DCBA"), joint=True)
        self.assertEqual(extended["joint"], failed["joint"])
        self.assertEqual(extended["excluded"][-1], dict(id="D", reason="joint_blocked"))
        with self.assertRaisesRegex(ConflictError, "no common conditions"):
            self.store.finish_task(task, "done", expected_revision=3, conclusions=ids, strict=True)
        self.assertEqual(before, self.store.audit())

        self.store.checkpoint_task(task, "more", "prod", expected_revision=3, release=False,
                                   entries=[proof("B", "prod")])
        selected = self.store.select(task, ids, joint=True)
        self.assertEqual(selected["joint"], dict(usable=True, target_count=1,
                                                target=dict(conditions="prod", version="v1")))
        self.assertEqual([o["id"] for c in selected["included"] for o in c["evidence"]],
                         ["A.prod", "B.prod", "C.prod"])
        self.assertNotIn("inapplicable", canonical(selected))
        self.assertEqual(self.store.finish_task(task, "done", expected_revision=4,
                                                conclusions=ids, strict=True)["status"], "done")

    def test_shared_transitive_basis_follows_the_selected_target(self):
        entries = []
        for row in [claim("A"), claim("B", "A"), claim("C", "B"), claim("D", "A")]:
            entries.extend([row, proof(row["id"], "prod"), proof(row["id"], "dev")])
        task = self.prepare(entries)
        result = self.store.select(task, ["D", "C"], joint=True)
        self.assertEqual(result, self.store.select(task, ["C", "D"], joint=True))
        self.assertEqual(result["joint"]["target_count"], 2)
        self.assertEqual(result["joint"]["target"]["conditions"], "dev")
        self.assertEqual([row["id"] for row in result["basis"]], ["A", "B"])
        self.assertNotIn("prod", canonical(result))
        prod = self.store.select(task, ["C", "B", "D"], conditions="prod", joint=True)
        self.assertEqual([row["id"] for row in prod["basis"]], ["A"])
        self.assertEqual([obs["id"] for row in prod["basis"] + prod["included"] for obs in row["evidence"]],
                         ["A.prod", "B.prod", "C.prod", "D.prod"])
        self.assertNotIn("dev", canonical(prod))

    def test_separate_environment_and_version_matches_do_not_form_a_pair(self):
        task = self.prepare([
            claim("A"), proof("A", "prod", project_version="v1"), proof("A", "dev", project_version="v2"),
            claim("B"), proof("B", "dev", project_version="v1"), proof("B", "prod", project_version="v2"),
        ], version=None)
        result = self.store.select(task, ["A", "B"], joint=True)
        self.assert_empty(result)
        self.assertEqual(result["joint"]["reason"], "no_common_target")
        with self.assertRaisesRegex(ConflictError, "no common conditions"):
            self.store.finish_task(task, "done", expected_revision=3, conclusions=["A", "B"], strict=True)

    def test_watch_change_invalidates_joint_selection(self):
        task = self.prepare([claim("A"), proof("A", "prod"), claim("B"), proof("B", "prod")])
        root = self.store.path.parent
        path = root / "requirements.txt"
        path.write_bytes(b"client==meter\n")
        self.store.watch = Watch.preview(root, dict(workspace="lab", sources=[
            dict(kind="dependency", package="client", path=path.name, source="A.prod", conditions="prod")
        ]))
        page = self.store.select(task, ["A", "B"], joint=True)
        self.assertTrue(page["joint"]["usable"])
        pin = dict(revision=page["revision"], watch_digest=page["watch"]["digest"])
        read = self.store.watch.observe

        def change_after_read():
            signals = read()
            path.write_bytes(b"client==changed\n")
            return signals

        with patch.object(self.store.watch, "observe", side_effect=change_after_read):
            with self.assertRaisesRegex(ConflictError, "watch changed"):
                self.store.select(task, ["A", "B"], joint=True, **pin)
        with self.assertRaisesRegex(ConflictError, "watch preview changed"):
            self.store.select(task, ["A", "B"], joint=True, **pin)
        self.assert_empty(self.store.select(task, ["A", "B"], joint=True))

    def test_strict_failure_hides_the_entire_set_and_names_the_missing_basis(self):
        weak = proof("A", "prod")
        del weak["version"]
        task = self.prepare([claim("A"), weak, claim("B", "A"), proof("B", "prod"),
                             claim("C"), proof("C", "prod")])
        self.assertEqual(len(self.store.select(task, ["B", "C"])["included"]), 2)
        result = self.store.select(task, ["C", "B"], joint=True)
        self.assert_empty(result)
        self.assertEqual(result["joint"]["reason"], "unusable_claims")
        self.assertEqual(result["joint"]["blocking_ids"], ["B"])
        self.assertEqual(result["excluded"][0]["example_path"], ["B", "A"])
        self.assertEqual(result["excluded"][0]["cause"], "source_identity_unknown")
        self.assertEqual(result["excluded"][1], dict(id="C", reason="joint_blocked"))

    def test_historical_packet_cannot_authorize_joint_use_after_withdrawal(self):
        task = self.prepare([claim("A"), proof("A", "prod")])
        self.store.checkpoint_task(task, "more", "withdraw", expected_revision=3, release=False,
                                   entries=[dict(kind="withdraw", target="A.prod", reason="obsolete")])
        self.assert_empty(self.store.select(task, ["A"], joint=True))
        history = self.store.handoff(task, revision=3)
        self.assertEqual(len(select_claims(history, ["A"])["included"]), 1)
        with self.assertRaisesRegex(ValueError, "live origin"):
            select_claims(history, ["A"], joint=True)

    def test_only_support_shared_with_the_live_origin_survives(self):
        alternative = dict(proof("A", "prod"), id="alt", source="second", text="backup")
        task = self.prepare([claim("A"), proof("A", "prod"), alternative, claim("B", "A"), proof("B", "prod")])
        rule = self.store.publish_rule("latency", "limit", kind="business", scope="client", reason="measured",
                                       source="B.prod", version="meter", conditions="prod", expected_revision=0,
                                       origin_task=task, origin_evidence="B.prod")["id"]
        with self.assertRaisesRegex(ValueError, "live origin"):
            select_claims(self.store.handoff(rule), ["rule"], joint=True)
        options = dict(conditions="prod", version="v1", joint=True)
        self.store.checkpoint_task(task, "more", "withdraw", expected_revision=3, release=False,
                                   entries=[dict(kind="withdraw", target="A.prod", reason="obsolete")])
        selected = self.store.select(rule, ["rule"], **options)
        self.assertEqual([e["source"] for e in selected["basis"][0]["evidence"]], ["second"])
        self.assertNotIn("A.prod", canonical(selected))
        self.store.checkpoint_task(task, "more", "withdraw", expected_revision=4,
                                   entries=[dict(kind="withdraw", target="alt", reason="obsolete")])
        failed = self.store.select(rule, ["rule"], **options)
        self.assert_empty(failed)
        self.assertEqual(failed["excluded"][0]["origin_issue"]["task_id"], task)
