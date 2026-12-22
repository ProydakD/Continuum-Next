import json
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from continuum_next import ConflictError, Store
from continuum_next.compact import compact_context, expand_context
from continuum_next.report import render_report
from continuum_next.watch import Watch


class WatchTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.path = self.root / "watch.json"
        self.db = self.root / "state.db"
        self.contract = self.root / "orders.json"
        self.contract.write_bytes(b'{"quantity":"integer"}')
        self.spec = dict(kind="file", source="api:orders", path="orders.json", conditions="local")

    def configure(self, *sources):
        self.path.write_text(json.dumps({"workspace": "lab", "sources": sources}), encoding="utf-8")
        return Store(self.db, actor="pilot", watch=self.path)

    def publish(self, store, source, **identity):
        key = store.create_task("Контракт", "Проверка", "Сверить")["id"]
        store.claim_task(key, expected_revision=1)
        store.checkpoint_task(key, "Далее", "Готово", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="schema", text="Контракт соответствует ожиданиям"),
            dict(kind="evidence", id="spec", text="Проверено", source=source, conditions="local",
                 stance="supports", claim="schema", **identity)])
        return key

    def test_watch_on_open_does_not_modify_journal_but_protects_finish(self):
        s = self.configure(self.spec)
        old = sha256(self.contract.read_bytes()).hexdigest()
        keys = [self.publish(s, "api:orders", sha256=old) for _ in range(10)]
        control = self.publish(s, "api:users", sha256=old)
        self.assertEqual(s.scan()["affected_tasks"], 0)
        baseline = s.audit()
        self.contract.write_bytes(b'{"quantity":"string"}')
        new_session = Store(self.db, watch=self.path)
        preview = new_session.handoff(keys[0])
        self.assertEqual(preview["watch"]["affected_tasks"], 10)
        self.assertTrue(preview["verifications"][0]["pending"])
        self.assertEqual(preview["claims"][0]["state"], "stale")
        self.assertIn("Предпросмотр", render_report(preview))
        self.assertEqual(s.handoff(keys[0], revision=3)["claims"][0]["state"], "supported")
        self.assertEqual(Store(self.db).handoff(keys[0])["claims"][0]["state"], "supported")
        result = s.context("Контракт", limit=20)
        self.assertEqual(s.context("Контракт", limit=20, full_scan=True), result)
        self.assertEqual(expand_context(compact_context(result)), result)
        self.assertTrue(result["watch"]["pending"])
        self.assertEqual([r["task_id"] for r in result["matches"] if r["claims"][0]["usable"]], [control])
        with self.assertRaises(ConflictError):
            s.finish_task(keys[0], "Готово", expected_revision=3, conclusions=["schema"])
        self.assertEqual(baseline, s.audit())
        digest = s.scan()["digest"]
        self.assertEqual(preview["watch"]["digest"], digest)
        first = s.context("Контракт", limit=1, page="first")
        self.assertTrue(first["next_page"])
        self.contract.write_bytes(b"third")
        with self.assertRaisesRegex(ValueError, "restart"):
            s.context("Контракт", page=first["next_page"])
        with self.assertRaises(ConflictError):
            s.scan(confirm=digest)
        applied = s.scan(confirm=s.scan()["digest"])
        self.assertEqual(applied["affected_tasks"], 10)
        self.assertEqual(s.scan(confirm=applied["digest"])["status"], "repeated")
        self.assertFalse(s.handoff(keys[0])["watch"]["pending"])
        self.assertEqual(Store(self.db).handoff(keys[0])["claims"][0]["state"], "stale")
        s.finish_task(control, "Готово", expected_revision=3, conclusions=["schema"])
        self.assertEqual(s.audit()["events"], baseline["events"] + 11)

    def test_unsafe_or_unavailable_sources_and_non_executable_data(self):
        for bad in (dict(path="../orders.json"), dict(path=str(self.contract)), dict(path=".env"),
                    dict(path="Z:/credentials"), dict(path=".git/config"), dict(path=r"..\file"),
                    dict(command="echo"), dict(kind="shell")):
            with self.assertRaises(ValueError):
                self.configure(self.spec | bad)
        with self.assertRaises(ValueError):
            self.configure(self.spec, self.spec)
        s = self.configure(self.spec | {"path": "missing.txt"})
        key = self.publish(s, "api:orders", sha256="d" * 64)
        self.assertEqual(s.scan()["signals"][0]["state"], "unavailable")
        self.assertFalse(s.handoff(key)["watch"]["pending"])
        with self.assertRaises(PermissionError):
            s.scan("other")
        with self.assertRaises(ValueError):
            Store(self.db).scan()

    def test_equal_or_retired_contract_skips_replay_in_a_shared_project(self):
        store = self.configure(self.spec)
        digest = sha256(self.contract.read_bytes()).hexdigest()
        keys = [self.publish(store, "api:orders", sha256=digest) for _ in range(12)]
        for iteration in (0, 1):
            expected = store.context(task_id=keys[0], full_scan=True)
            with patch.object(store, "_read", side_effect=AssertionError("unexpected full task replay")):
                self.assertEqual(store.scan()["affected_tasks"], 0)
                self.assertEqual(expected, store.context(task_id=keys[0]))
            if not iteration:
                self.contract.write_bytes(b"changed")
                plan = store.scan()
                self.assertEqual(plan["affected_tasks"], len(keys))
                self.assertEqual(store.context(task_id=keys[0]), store.context(task_id=keys[0], full_scan=True))
                store.scan(confirm=plan["digest"])

    def test_two_sources_remain_independently_replayable_after_one_scan(self):
        another = self.spec | dict(source="api:billing")
        store = self.configure(self.spec, another)
        keys = [self.publish(store, row["source"], sha256="d" * 64) for row in (self.spec, another)]
        preview = store.scan()
        self.assertEqual(preview["affected_tasks"], 2)
        store.scan(confirm=preview["digest"])
        for key, source in zip(keys, ("api:orders", "api:billing"), strict=True):
            row, = Store(self.db).handoff(key)["verifications"]
            self.assertEqual(row["source"], source)
        self.assertEqual(store.audit()["events"], 8)

    def test_dependency_changes_only_for_selected_package(self):
        lock = self.root / "package-lock.json"
        packages = {"node_modules/@demo/lib": {"version": "2.0"}, "node_modules/foo": {"version": "3"}}
        lock.write_text(json.dumps({"packages": packages}))
        spec = dict(kind="dependency", source="dep:lib", package="@demo/lib", path=lock.name, conditions="local")
        s = self.configure(spec)
        self.publish(s, "dep:lib", version="2.0")
        packages["node_modules/foo"]["version"] = "4"
        lock.write_text(json.dumps({"packages": packages}))
        self.assertEqual(s.scan()["affected_tasks"], 0)
        packages["node_modules/@demo/lib"]["version"] = "2.1"
        lock.write_text(json.dumps({"packages": packages}))
        self.assertEqual(s.scan()["affected_tasks"], 1)
        for file, text, state in (("requirements.txt", "demo_lib==1.1\n", "measured"),
                                  ("poetry.lock", '[[package]]\nname="demo-lib"\nversion="1.1"\n', "measured"),
                                  ("uv.lock", "invalid toml", "unavailable"),
                                  ("Cargo.lock", '[[package]]\nname="demo-lib"\nversion="1"\n' +
                                   '[[package]]\nname="demo-lib"\nversion="2"', "unavailable")):
            (self.root / file).write_text(text)
            s = self.configure(spec | dict(path=file, package="demo-lib"))
            self.assertEqual(s.scan()["signals"][0]["state"], state)

    def test_job_status_environment_and_revision_are_not_interchangeable(self):
        ref = "1" * 40
        path = self.root / "result.json"
        for kind in ("ci", "test", "build", "deploy"):
            spec = dict(kind=kind, source="job:" + kind, path=path.name, conditions="local",
                        job="contract", commit=ref)
            s = self.configure(spec)
            task = self.publish(s, spec["source"], version=ref)
            record = dict(kind=kind, environment="local", job="contract", status="passed", commit=ref,
                          command="touch DO_NOT_CREATE", unrelated="not exposed")
            for override, state in (({}, "passed"), (dict(commit="2" * 40), "outdated"),
                                    (dict(environment="prod"), "wrong_environment"),
                                    (dict(job="different"), "wrong_job"), (dict(status="failed"), "failed"),
                                    (dict(status="unavailable"), "unavailable"), (dict(status="pending"), "pending")):
                path.write_text(json.dumps(record | override))
                signal = s.scan()["signals"][0]
                self.assertEqual(signal["state"], state)
                self.assertNotIn("not exposed", str(signal))
                self.assertNotIn("command", signal)
                self.assertEqual(s.handoff(task)["verifications"], [])
            self.assertFalse((self.root / "DO_NOT_CREATE").exists())
            previous = self.publish(s, spec["source"], version="2" * 40)
            path.write_text(json.dumps(record | {"commit": "2" * 40}))
            self.assertEqual(s.handoff(previous)["claims"][0]["state"], "stale")
            self.assertEqual(s.handoff(task)["claims"][0]["state"], "supported")
            for status in ("pending", "skipped", "cancelled", "unavailable", None):
                if status:
                    path.write_text(json.dumps(record | {"status": status}))
                else:
                    path.unlink()
                self.assertEqual(s.handoff(previous)["claims"][0]["state"], "stale")
                self.assertEqual(s.scan()["signals"][0]["state"], status or "unavailable")
                with self.assertRaises(ConflictError):
                    s.finish_task(previous, "Старый запуск", expected_revision=3, conclusions=["schema"])

    def test_return_without_an_intermediate_observation(self):
        s = self.configure(self.spec)
        original = self.contract.read_bytes()
        key = self.publish(s, "api:orders", sha256=sha256(original).hexdigest())
        self.contract.write_bytes(b"v2")
        s.scan(confirm=s.scan()["digest"])
        self.contract.write_bytes(original)
        preview = s.scan()
        self.assertEqual(preview["affected_tasks"], 0)
        self.assertEqual(preview["watch"]["restorations"], 1)
        self.assertEqual(preview["receipt_tasks"][0]["task_id"], key)
        prior = s.audit()
        self.assertEqual(s.scan(confirm=preview["digest"])["status"], "applied")
        self.assertEqual(s.audit()["events"], prior["events"] + 1)
        self.assertEqual(s.scan(confirm=preview["digest"])["status"], "repeated")
        self.assertFalse(s.scan()["watch"]["pending"])
        self.assertEqual(s.handoff(key)["claims"][0]["state"], "stale")
        fresh = self.publish(s, "api:orders", sha256=sha256(original).hexdigest())
        self.assertEqual(s.handoff(fresh)["claims"][0]["state"], "supported")

    @unittest.skipUnless(shutil.which("git"), "git is optional")
    def test_git_tracks_the_blob_not_every_head_change(self):
        # Только искусственный репозиторий в одноразовой папке, без внешних операций.
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.email=tests@example.invalid",
                                            "-c", "user.name=Tests", "-c", "commit.gpgsign=false",
                                            "-c", "core.hooksPath=empty-hooks", *args], cwd=self.root,
                                           text=True, stderr=subprocess.PIPE).strip()
        git("init", "--quiet")
        git("add", "orders.json")
        git("commit", "-qm", "fixture")
        blob = git("rev-parse", "HEAD:orders.json")
        s = self.configure(self.spec | dict(kind="git"))
        self.publish(s, "api:orders", version=blob)
        self.assertEqual(Watch(self.path).observe()[0]["observed"]["version"], blob)
        (self.root / "other.json").write_text("1")
        git("add", "other.json")
        git("commit", "-qm", "unrelated")
        self.assertEqual(s.scan()["affected_tasks"], 0)
        self.contract.write_text('{"quantity":"string"}')
        git("add", "orders.json")
        git("commit", "-qm", "changed")
        self.assertEqual(s.scan()["affected_tasks"], 1)
