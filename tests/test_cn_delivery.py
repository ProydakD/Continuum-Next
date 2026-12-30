"""Доставка — проверенная операция, а не синоним status=done."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project

TARGET = dict(version="v1", conditions="local")


def proof(key, *, source="api", suffix="", version="v1", env="local", value=b"A"):
    return dict(kind="evidence", id="proof." + key + suffix, claim=key, text="old answer 2381",
                stance="supports", conditions=env, source=source, project_version=version,
                sha256=sha256(value).hexdigest())


def claim(key, *parents):
    return dict(kind="claim", id=key, text="old answer 2381", requires=list(parents))


def snapshot(db):
    with closing(sqlite3.connect(db)) as conn:
        return sha256("\n".join(conn.iterdump()).encode()).hexdigest()


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "test.db"
        self.api = self.root / "api.txt"
        self.api.write_bytes(b"A")
        self.profile = self.root / "profile.json"
        self.profile.write_text(canonical(dict(workspace="lab", sources=[
            dict(kind="file", source="api", conditions="local", path="api.txt")
        ])), encoding="utf-8")
        self.store = Store(self.db, actor="author", watch=self.profile)

    def start(self, required=None, *, store=None, **options):
        s = store or self.store
        task = s.create_task("old answer 2381", "inspect", "old answer 2381", version="v1",
                             required_conclusions=required, **options)
        key = task["id"]
        s.claim_task(key, expected_revision=1)
        return key

    def close(self, key, conclusions, entries=None, revision=2, *, store=None, **options):
        return (store or self.store).finish_task(key, "old answer 2381", expected_revision=revision,
                                                 conclusions=conclusions, entries=entries, **(TARGET | options))

    def test_journal_strict_still_empty_and_explicit_unverified(self):
        key = self.start()
        self.assertNotIn("completion", self.close(key, [], strict=True))
        key = self.start(["result"], allow_unverified=True)
        for kwargs in ({"conclusions": []}, {"conclusions": ["result"], "unverified": True}):
            with self.assertRaises(ConflictError):
                self.close(key, **kwargs)
        task = self.close(key, [], unverified=True)
        self.assertEqual(task["completion"], "unverified")
        self.assertEqual(self.store.brief(key, **TARGET)["completion"], "unverified")
        reopened = self.store.reopen_task(key, "new review", "go", expected_revision=3)
        self.assertNotIn("completion", reopened)
        self.assertEqual(reopened["delivery"]["required"], ["result"])

    def test_invalid_policy_cannot_be_registered(self):
        for required in ([], ["a", "a"], ["bad id"], ["a"] * 17, "bad"):
            with self.subTest(required=required), self.assertRaises(ValueError):
                self.start(required)
        with self.assertRaises(ValueError):
            self.start(allow_unverified=True)

    def test_omission_substitution_and_missing_observation_are_atomic(self):
        key = self.start(["a", "b"])
        before = snapshot(self.db)
        data = [claim("a"), proof("a"), claim("b"), claim("other"), proof("other")]
        for conclusions in ([], ["other"], ["a"], ["a", "other"], ["a", "b"]):
            with self.subTest(conclusions=conclusions), self.assertRaises(ConflictError):
                self.close(key, conclusions, data)
            self.assertEqual(snapshot(self.db), before)
        with self.assertRaises(ConflictError):
            self.close(key, [], unverified=True)
        for bad in (proof("b", env="stage"), proof("b", version="v2"), proof("b", source="unseen")):
            with self.assertRaises(ConflictError):
                self.close(key, ["a", "b"], data + [bad])
            self.assertEqual(snapshot(self.db), before)
        done = self.close(key, ["a", "b"], data + [proof("b")])
        self.assertEqual(done["completion"], "verified")
        self.assertEqual(self.store.get_task(key), done)
        self.assertEqual(self.store.audit()["events"], 3)

    def test_missing_identity_and_mismatched_target_pairs(self):
        s = Store(self.db, actor="author")
        key = self.start(["result"], store=s)
        data = [claim("root"), proof("root", env="dev"), proof("root", suffix=".prod", version="v2"),
                claim("result", "root"), proof("result"), proof("result", suffix=".dev", version="v2", env="dev")]
        with self.assertRaises(ConflictError):
            self.close(key, ["result"], data, store=s)
        plain = proof("result")
        del plain["sha256"]
        with self.assertRaisesRegex(ConflictError, "source_identity_unknown"):
            self.close(key, ["result"], [claim("result"), plain], store=s)
        done = self.close(key, ["result"], data + [proof("root", suffix=".independent")], store=s)
        self.assertEqual(done["completion"], "verified")

    def test_removing_watch_or_changing_profile_cannot_authorize(self):
        key = self.start(["result"])
        self.store.checkpoint_task(key, "old answer 2381", "old answer 2381", expected_revision=2,
                                   entries=[claim("result"), proof("result")], release=False)
        first = self.store.next_step(query="api", **TARGET)
        self.assertEqual(first["decisions"][0]["claim"], "result")
        old = self.profile.read_bytes()
        self.profile.write_bytes(old.replace(b"api.txt", b"alternate.txt"))
        (self.root / "alternate.txt").write_bytes(b"A")
        before = snapshot(self.db)
        for s in (self.store, Store(self.db, actor="author"),
                  Store(self.db, watch=self.profile, actor="author")):
            with self.assertRaises((ConflictError, ValueError)):
                self.close(key, ["result"], revision=3, store=s)
            views = [s.context(task_id=key, for_use=True, **TARGET), s.select(key, ["result"], **TARGET),
                     s.brief(key, **TARGET), s.next_step(query="api", **TARGET)]
            self.assertNotIn("old answer 2381", canonical(views))
            self.assertFalse(views[1]["included"])
            self.assertEqual(views[3]["decisions"], [])
            self.assertIn("delivery_profile_changed", views[3]["warnings"][0]["reasons"])
            with self.assertRaisesRegex(ValueError, "restart|reopen"):
                s.next_step(query="api", cursor=first["cursor"], **TARGET)
        self.assertEqual(snapshot(self.db), before)
        self.profile.write_bytes(old)
        self.assertEqual(self.close(key, ["result"], revision=3)["completion"], "verified")

    def test_atomic_finish_and_confirmation_during_change(self):
        key = self.start(["result"])
        data = [claim("result"), proof("result")]
        before = snapshot(self.db)
        append = self.store._append

        def race(*args, **kwargs):
            result = append(*args, **kwargs)
            self.api.write_bytes(b"C")
            return result

        with patch.object(self.store, "_append", side_effect=race), self.assertRaisesRegex(ConflictError, "during"):
            self.close(key, ["result"], data)
        self.assertEqual(before, snapshot(self.db))
        self.api.write_bytes(b"A")
        self.store.checkpoint_task(key, "next", "ok", entries=data, expected_revision=2, release=False)
        self.api.write_bytes(b"B")
        plan = self.store.scan()
        before = snapshot(self.db)
        with patch.object(self.store, "_append", side_effect=race), self.assertRaisesRegex(ConflictError, "during"):
            self.store.scan(confirm=plan["digest"])
        self.assertEqual(snapshot(self.db), before)
        with self.assertRaisesRegex(ConflictError, "live watch"):
            self.store.verify_source(key, "proof.result", expected_revision=3, conditions="local",
                                     reason="old", sha256=sha256(b"A").hexdigest())
        self.assertEqual(snapshot(self.db), before)

    def test_manual_impact_cannot_bypass_registered_scan(self):
        key = self.start(["result"])
        self.store.checkpoint_task(key, "inspect", "value", expected_revision=2,
                                   entries=[claim("result"), proof("result")])
        self.api.write_bytes(b"B")
        change = dict(source="api", conditions="local", reason="file", sha256=sha256(b"B").hexdigest())
        manual = self.store.impact(**change)
        self.assertEqual(manual["affected_tasks"], 1)
        self.api.write_bytes(b"C")
        before = snapshot(self.db)
        for writer in (self.store, Store(self.db, actor="another")):
            with self.assertRaisesRegex(ConflictError, "scan"):
                writer.impact(**change, confirm=manual["digest"])
            self.assertEqual(snapshot(self.db), before)
        result = self.store.scan(confirm=self.store.scan()["digest"])
        self.assertEqual(result["status"], "applied")

    def test_return_cannot_revalidate_old_observation_by_repeating_its_hash(self):
        key = self.start(["result"])
        self.store.checkpoint_task(key, "inspect", "value", expected_revision=2, release=False,
                                   entries=[claim("result"), proof("result")])
        for value in (b"B", b"A"):
            self.api.write_bytes(value)
            self.store.scan(confirm=self.store.scan()["digest"])
        before = snapshot(self.db)
        params = dict(target="proof.result", conditions="local", reason="same", sha256=sha256(b"A").hexdigest())
        with self.assertRaisesRegex(ConflictError, "new observation"):
            self.store.verify_source(key, expected_revision=5, **params)
        check = dict(kind="verification", verdict="checked", **params)
        with self.assertRaisesRegex(ConflictError, "new observation"):
            self.close(key, ["result"], [check], revision=5)
        self.assertEqual(snapshot(self.db), before)
        task = self.close(key, ["result"], [proof("result", suffix=".again")], revision=5)
        self.assertEqual(task["completion"], "verified")

    def test_project_recall_does_not_disclose_a_result_outside_its_conditions(self):
        project_dir = self.root / "sandbox"
        project_dir.mkdir()
        (project_dir / "package.json").write_bytes(b"{}")
        project = resolve_project(project_dir, self.root / "profile")
        db = ProjectStore(project, actor="tester")
        key = db.create_task("Invoices", "check", "inspect", version="v1", required_conclusions=["value"],
                             workspace=project.workspace)["id"]
        db.claim_task(key, project.workspace, expected_revision=1)
        db.finish_task(key, "old answer 2381", project.workspace, expected_revision=2, **TARGET,
                       entries=[claim("value"), proof("value")], conclusions=["value"])
        reader = ProjectStore(project)
        packet = reader.recall("Invoices", **TARGET)["current"]["matches"][0]
        self.assertEqual(packet["claims"][0]["action"], "use")
        self.assertEqual(packet["completion"], "verified")
        for target in ({}, dict(conditions="ci", version="v1"), dict(conditions="local", version="v2")):
            row = reader.recall("Invoices", **target)["current"]["matches"][0]
            self.assertEqual(row["claims"][0]["action"], "recheck")
            self.assertNotIn("old answer 2381", canonical(row))
        self.assertIn("old answer 2381", canonical(reader.handoff(key, project.workspace, revision=3)))

    def test_origin_withdrawal_prevents_republishing_or_using_copy(self):
        key = self.start(["a"])
        self.close(key, ["a"], [claim("root"), proof("root"), claim("a", "root"), proof("a")])
        opts = dict(conditions="local", kind="business", scope="client", source="api",
                    sha256=sha256(b"A").hexdigest(), expected_revision=0, reason="old answer 2381")
        rule = self.store.publish_rule("orders", "old answer 2381", origin_task=key,
                                       origin_evidence="proof.a", **opts)
        self.assertTrue(rule["require_origin"])
        rid = rule["id"]
        self.assertTrue(self.store.select(rid, ["rule"], **TARGET)["included"])
        self.store.reopen_task(key, "review", "check", expected_revision=3)
        self.store.claim_task(key, expected_revision=4)
        self.store.checkpoint_task(key, "inspect", "update", expected_revision=5,
                                   entries=[dict(kind="withdraw", target="proof.root", reason="retired")])
        before = snapshot(self.db)
        views = [self.store.context(task_id=rid, for_use=True, **TARGET), self.store.brief(rid, **TARGET),
                 self.store.select(rid, ["rule"], **TARGET), self.store.next_step(query="orders", **TARGET)]
        self.assertNotIn("old answer 2381", canonical(views))
        self.assertFalse(views[2]["included"])
        self.assertEqual(views[0]["matches"][0]["claims"][-1]["action"], "recheck")
        current = self.store.project_rules(key="orders", **TARGET)["rules"][0]
        self.assertFalse(current["usable"])
        self.assertFalse(current["current"])
        self.assertNotIn("old answer 2381", canonical(current))
        self.assertIn("old answer 2381", canonical(self.store.project_rules(key="orders", history=True)))
        self.assertIn("old answer 2381", canonical(self.store.handoff(rid, revision=1)))
        with self.assertRaisesRegex(ConflictError, "origin"):
            self.store.publish_rule("copy", "old answer 2381", origin_task=rid, origin_evidence="primary", **opts)
        self.assertEqual(snapshot(self.db), before)

    def test_lease_and_revision_are_separate_from_evidence(self):
        key = self.start(["a"])
        other = Store(self.db, actor="other", watch=self.profile)
        with self.assertRaisesRegex(ConflictError, "lease"):
            self.close(key, ["a"], [claim("a"), proof("a")], store=other)

        def finish(_):
            try:
                return self.close(key, ["a"], [claim("a"), proof("a")])["completion"]
            except ConflictError as exc:
                return str(exc)

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(finish, range(2)))
        self.assertCountEqual(outcomes, ["verified", "expected_revision required; current revision is 3"])
        self.assertEqual(self.store.audit()["events"], 3)
