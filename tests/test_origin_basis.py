"""Перенос оснований в правило не расширяет применимость его предпосылок."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store, cli, rules, search_index


class OriginBasis(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sources = []
        self.hashes = {}
        for name in ("a", "b", "c", "extra"):
            data = (name + " revision one").encode()
            (self.root / name).write_bytes(data)
            self.hashes[name] = sha256(data).hexdigest()
            sources.append(dict(kind="file", source=name, conditions="prod", path=name))
        self.watch = self.root / "watch.json"
        self.watch.write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
        self.store = self.open()

    def open(self):
        return Store(self.root / "memory.sqlite", actor="review", strict=True, watch=self.watch)

    def proof(self, name, claim, **fields):
        return dict(kind="evidence", id=name, source=name, claim=claim, stance="supports",
                    conditions="prod", text="measured", sha256=self.hashes[name], **fields)

    def origin(self, *, complete=False, parent=None, extra=(), child=True, version="v1"):
        task = self.store.create_task("Latency", "SLA", "test", version=version, complete_basis=complete)["id"]
        self.store.claim_task(task, expected_revision=1)
        entries = [
            dict(kind="claim", id="A", text="meter calibrated", **(parent or {})),
            self.proof("a", "A"),
            dict(kind="claim", id="B", text="latency within SLA", requires=["A"],
                 **({"complete_basis": True} if child else {})),
            self.proof("b", "B"), *extra,
        ]
        self.store.finish_task(task, "done", entries=entries, conclusions=["B"], expected_revision=2, version="v1")
        return task

    def publish(self, task, source="b", **options):
        return self.store.publish_rule(
            source, "latency rule", kind="business", scope="client", reason="measurement", conditions="prod",
            source=source, sha256=self.hashes[source], origin_task=task, origin_evidence=source,
            expected_revision=0, **options)["id"]

    def claims(self, task, version):
        query = dict(task_id=task, for_use=True, conditions="prod", version=version)
        packet = self.store.context(**query)
        self.assertEqual(packet, self.store.context(full_scan=True, **query))
        return {entry["id"]: entry for entry in packet["matches"][0]["claims"]}

    def check_versions(self, task, rule):
        for version in ("v1", "v2", "v3"):
            origin = self.claims(task, version)
            derived = self.claims(rule, version)
            expected = "use" if version == "v1" else "recheck"
            for rows in (origin, derived):
                self.assertEqual([r["action"] for r in rows.values()], [expected, expected])
            record, = self.store.project_rules(version=version, conditions="prod")["rules"]
            self.assertTrue(record["current"])
            self.assertEqual(record["usable"], version == "v1")
            if version != "v1":
                self.assertIn("version_different", derived["dep.1"]["reasons"])
                self.assertEqual(derived["rule"]["example_path"], ["rule", "dep.1"])
                self.assertEqual(derived["rule"]["example_path"], record["example_path"])

    def test_live_trace_distinguishes_metadata_withdrawal_and_republication(self):
        key = self.origin()
        first = self.publish(key)
        republish = dict(kind="constraint", scope="client", source="b", reason="measurement",
                         conditions="prod", sha256=self.hashes["b"])
        self.store.publish_rule("outer", "published", expected_revision=0, origin_task=first,
                                origin_evidence="primary", **republish)
        target = dict(version="v1", conditions="prod")
        before = self.store.audit()
        trace = self.store.rule_trace("outer", **target)
        self.assertEqual(len(trace["steps"]), 3)
        self.assertTrue(trace["usable_with_origin"])
        self.assertEqual(self.store.audit(), before)
        self.store.reopen_task(key, "new note", "read", expected_revision=3)
        self.store.claim_task(key, expected_revision=4)
        after = self.store.rule_trace("outer", **target)
        self.assertTrue(after["steps"][-1]["changed"])
        self.assertTrue(after["usable_with_origin"])
        self.store.checkpoint_task(key, "verify", "lost", expected_revision=5,
                                   entries=[dict(kind="withdraw", target="b", reason="mistake")])
        after = self.store.rule_trace("outer", **target)
        self.assertTrue(after["usable"])
        self.assertFalse(after["usable_with_origin"])
        self.assertEqual(after["steps"][-1]["reasons"], ["observation_withdrawn"])
        self.assertTrue(self.store.project_rules(key="outer", **target)["rules"][0]["usable"])
        self.store.publish_rule("b", "replacement", expected_revision=1, project_version="v1", **republish)
        after = self.store.rule_trace("outer", **target)
        self.assertEqual(after["steps"][1]["reasons"], ["replaced"])
        self.assertEqual(after["steps"][-1]["task_id"], key)
        self.store.retire_rule("b", "drop", expected_revision=2)
        self.assertEqual(self.store.rule_trace("outer", **target)["steps"][1]["reasons"], ["retired"])

    def test_transfer_needs_a_common_observation_per_prerequisite(self):
        key = self.origin()
        first = self.publish(key)
        self.store.publish_rule("outer", "published", expected_revision=0, origin_task=first,
                                origin_evidence="primary", kind="business", scope="client", reason="measurement",
                                source="b", conditions="prod", sha256=self.hashes["b"])
        self.store.reopen_task(key, "new calibration", "record", expected_revision=3)
        self.store.claim_task(key, expected_revision=4)
        self.store.checkpoint_task(key, "verify", "new", expected_revision=5,
                                   entries=[self.proof("c", "A"), dict(kind="withdraw", target="a", reason="old")])
        trace = self.store.rule_trace("outer", version="v1", conditions="prod")
        self.assertTrue(all(step["usable"] for step in trace["steps"]))
        self.assertTrue(trace["usable"])
        self.assertFalse(trace["usable_with_origin"])
        self.assertEqual(trace["steps"][-1]["basis_break"], "A")
        self.assertIn("прервалась цепочка оснований · A", cli.render(trace))

    def test_rule_list_checks_origins_in_one_snapshot_and_pins_mode(self):
        key = self.origin()
        self.publish(key)
        self.store.publish_rule("copy", "second", expected_revision=0, origin_task=key,
                                origin_evidence="b", kind="business", scope="client", reason="measurement",
                                source="b", conditions="prod", sha256=self.hashes["b"])
        opts = dict(conditions="prod", version="v1")
        plain = self.store.project_rules(**opts)
        self.assertNotIn("usable_with_origin", plain["rules"][0])
        with self.assertRaises(ConflictError):
            self.store.project_rules(**opts, with_origin=True, digest=plain["digest"])
        self.store.reopen_task(key, "revise", "record", expected_revision=3)
        self.store.claim_task(key, expected_revision=4)
        self.store.checkpoint_task(key, "verify", "lost", expected_revision=5,
                                   entries=[dict(kind="withdraw", target="b", reason="old")])
        with (patch.object(self.store, "_observe", wraps=self.store._observe) as observe,
              patch.object(self.store, "_connect", wraps=self.store._connect) as connect):
            result = self.store.project_rules(**opts, with_origin=True)
            self.assertEqual((observe.call_count, connect.call_count), (1, 1))
        self.assertEqual(len(result["rules"]), 2)
        for row in result["rules"]:
            self.assertTrue(row["usable"])
            self.assertFalse(row["usable_with_origin"])
            self.assertEqual(row["origin_steps"], 2)
            self.assertEqual(row["origin_issue"]["reason"], "observation_withdrawn")
            self.assertEqual(row["origin_issue"]["task_id"], key)
        for fields in ({"conditions": "dev"}, {"version": "v1"}, dict(opts, history=True, key="b")):
            with self.assertRaises(ValueError):
                self.store.project_rules(**fields, with_origin=True)

    def test_one_shared_alternative_is_enough_for_transfer(self):
        key = self.origin(extra=[self.proof("c", "A")])
        self.publish(key)
        self.store.reopen_task(key, "revise", "record", expected_revision=3)
        self.store.claim_task(key, expected_revision=4)
        self.store.checkpoint_task(key, "verify", "still c", expected_revision=5,
                                   entries=[dict(kind="withdraw", target="a", reason="old")])
        trace = self.store.rule_trace("b", version="v1", conditions="prod")
        self.assertTrue(trace["usable_with_origin"])

    def test_rule_preserves_version_bound_parent(self):
        task = self.origin()
        rule = self.publish(task)
        self.check_versions(task, rule)
        self.assertEqual(self.claims(rule, None)["rule"]["action"], "use")
        self.store = self.open()
        self.store.rebuild_index()
        self.check_versions(task, rule)

    def test_task_default_does_not_override_explicit_false(self):
        task = self.origin(complete=True, parent={"complete_basis": False}, child=False)
        self.check_versions(task, self.publish(task))

    def test_complete_task_survives_readme_not_missing_watch_or_changed_source(self):
        task = self.origin(complete=True, child=False)
        rule = self.publish(task)
        (self.root / "README").write_bytes(b"documentation only")
        self.assertEqual(self.claims(rule, "v2")["rule"]["action"], "use")
        unmonitored = Store(self.store.path, strict=True)
        record, = unmonitored.project_rules(version="v2")["rules"]
        self.assertTrue(record["current"])
        self.assertFalse(record["usable"])
        (self.root / "a").write_bytes(b"changed")
        self.assertEqual(self.claims(rule, "v2")["rule"]["action"], "recheck")
        self.assertFalse(self.store.project_rules(version="v2")["rules"][0]["current"])

    def test_three_levels_and_second_support_on_v2(self):
        task = self.origin(extra=[
            self.proof("extra", "A", project_version="v2"),
            dict(kind="claim", id="C", text="conclusion", requires=["B"], complete_basis=True),
            self.proof("c", "C"),
        ])
        rule = self.publish(task, "c")
        for version, source in (("v1", "a"), ("v2", "extra")):
            claims = self.claims(rule, version)
            self.assertEqual(claims["rule"]["action"], "use")
            active = [e["source"] for e in claims["dep.1"]["evidence"] if e["active"]]
            self.assertEqual(active, [source])
        self.assertEqual(self.claims(rule, "v3")["rule"]["example_path"], ["rule", "dep.2", "dep.1"])
        (self.root / "extra").write_bytes(b"changed")
        self.assertEqual(self.claims(rule, "v2")["rule"]["action"], "recheck")
        self.assertEqual(self.claims(rule, "v1")["rule"]["action"], "use")

    def test_author_can_explicitly_declare_complete_rule(self):
        rule = self.publish(self.origin(), complete_basis=True)
        self.assertEqual(self.claims(rule, "v2")["rule"]["action"], "use")

    def test_primary_version_cannot_date_unknown_parent(self):
        task = self.origin(version=None, extra=[self.proof("extra", "A", project_version="v1")])
        with self.assertRaisesRegex(ConflictError, "rule -> dep.1"):
            self.publish(task, project_version="v2")

    def legacy(self, *, wrong_head=False, republish=False):
        attach = rules.attach_origin

        def attach_230(rule, origin, evidence_id):
            basis = attach(rule, origin, evidence_id)
            rule.pop("project_version", None)
            basis.pop("claim_complete_basis")
            if evidence_id == "primary":
                basis["basis"][0]["complete_basis"] = True
            else:
                basis["basis"][0].pop("complete_basis")
            if wrong_head:
                rule["origin"]["head"] = "0" * 64
            return basis

        # Воспроизводим и старое событие, и исправный, но двусмысленный кэш 2.3.0.
        with patch.object(search_index, "_COMPLETE", ":complete:v2"), patch.object(rules, "attach_origin", attach_230):
            task = self.origin()
            rule = self.publish(task)
            if republish:
                rule = self.store.publish_rule(
                    "copy", "copy rule", kind="business", scope="client", reason="measurement", conditions="prod",
                    source="b", sha256=self.hashes["b"], origin_task=rule, origin_evidence="primary",
                    expected_revision=0)["id"]
            self.store.reopen_task(task, "new review", "test", expected_revision=3)
            self.assertTrue(self.store.audit(diagnostics=True)["index_ready"])
        return task, rule

    def test_replay_uses_pinned_origin_and_does_not_trust_old_snapshot(self):
        task, rule = self.legacy()
        before = self.store.audit()
        events = self.store.changes()
        self.assertFalse(self.store.audit(diagnostics=True)["index_ready"])
        self.check_versions(task, rule)
        self.store = self.open()
        self.store.rebuild_index()
        self.assertTrue(self.store.audit(diagnostics=True)["index_ready"])
        self.check_versions(task, rule)
        self.assertEqual(self.store.audit(anchor=before["anchor"]), before)
        self.assertEqual(self.store.changes(), events)

    def test_legacy_republication_may_have_copied_a_wrong_explicit_true(self):
        _, rule = self.legacy(republish=True)
        history = self.store.project_rules(key="copy", history=True)
        self.assertTrue(history["events"][0]["payload"]["basis"][0]["complete_basis"])
        self.assertEqual(self.claims(rule, "v1")["rule"]["action"], "use")
        self.assertEqual(self.claims(rule, "v2")["rule"]["example_path"], ["rule", "dep.1"])
        self.store.rebuild_index()
        self.assertEqual(self.claims(rule, "v3")["rule"]["action"], "recheck")

    def test_unresolved_legacy_origin_requires_review(self):
        _, rule = self.legacy(wrong_head=True)
        for version in ("v1", "v2"):
            rows = self.claims(rule, version)
            self.assertIn("origin_unresolved", rows["dep.1"]["reasons"])
            self.assertEqual(rows["rule"]["action"], "recheck")
            self.assertEqual(rows["rule"]["example_path"], ["rule", "dep.1"])
