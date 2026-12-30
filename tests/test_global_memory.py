"""Проекты, копии, доверенные архивы и границы первого сохранения."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from continuum_next.archive import Archive
from continuum_next.embeddings import EncoderError, _floor
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.mempalace_import import import_drawers
from continuum_next.projects import bind_archive, isolated, locate, resolve_project
from continuum_next.store import ConflictError, IntegrityError, Store


FACT = {"title": "Экспорт quantity", "text": "Поле стало числом", "observation": "Получено 12 без кавычек",
        "source": "schema", "conditions": "local", "version": "api-v1"}


def git(cwd, *params):
    result = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + str(cwd / ".no-hooks"),
                             *params], cwd=cwd, timeout=15, check=True, encoding="utf-8", capture_output=True,
                            env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
    return result.stdout.strip()


def bind(home, identity, **values):
    path = home / "bindings" / (identity + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": 1, **values}), encoding="utf-8")
    return path


class GlobalMemory(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.home = self.root / "private"
        self.path = self.root / "рабочий проект #1"
        self.path.mkdir()
        (self.path / "package.json").write_text("{}", encoding="utf-8")
        self.sub = self.path / "src"
        self.sub.mkdir()
        self.project = resolve_project(self.sub, self.home)

    def test_reads_do_not_create_empty_db_and_sessions_observe_first_write(self):
        self.assertEqual(self.project.location.root, self.path)
        self.assertEqual(resolve_project(self.path, self.home), self.project)
        reader = ProjectStore(self.project)
        writer = ProjectStore(self.project)
        self.assertEqual(reader.recall("quantity")["current"]["matches"], [])
        self.assertEqual(reader.audit(self.project.workspace)["events"], 0)
        self.assertFalse(self.home.exists())
        saved = writer.remember(**FACT)
        self.assertTrue(saved["created"])
        self.assertFalse(reader.remember(**FACT)["created"])
        self.assertEqual(reader.audit(self.project.workspace)["events"], 3)
        card = reader.recall("quantity")["current"]["matches"][0]
        self.assertEqual(card["task_id"], saved["task_id"])
        self.assertEqual(card["claims"][0]["action"], "use")
        self.assertEqual(reader.recall("quantity", conditions="other")["current"]["matches"][0]["claims"][0]["action"],
                         "recheck")
        self.assertFalse((self.path / ".continuum-next").exists())

    def test_commit_versions_are_normalized_before_binding_and_deduplication(self):
        git_dir = self.path / ".git"
        git_dir.mkdir()
        (git_dir / "HEAD").write_text("b" * 40, encoding="ascii")
        store = ProjectStore(resolve_project(self.path, self.home))
        for size in (40, 64):
            with self.subTest(size=size):
                saved = store.remember(**(FACT | {"version": " " + "A" * size + " "}))
                retry = store.remember(**(FACT | {"version": "a" * size}))
                self.assertFalse(retry["created"])
                self.assertEqual(saved["task_id"], retry["task_id"])
                result = store.context(task_id=saved["task_id"], workspace=store.scope, for_use=True)
                self.assertEqual(result["matches"][0]["version"], "a" * size)
                self.assertEqual(result["matches"][0]["claims"][0]["action"], "recheck")
        api = store.remember(**(FACT | {"version": "API-V1"}))
        packet = store.handoff(api["task_id"], store.scope)
        self.assertEqual(packet["task"]["version"], "b" * 40)
        self.assertEqual(packet["evidence"][0]["version"], "API-V1")

    def legacy_note(self, project, version):
        ws = project.workspace
        # Формат событий remember 2.1.1: ключ зависит от старого HEAD и исходного регистра замера.
        original = {"title": FACT["title"], "objective": "Заметка проекта", "next_step": "Сверить основание",
                    "version": project.revision}
        entries = [{"kind": "claim", "id": "note", "text": FACT["text"]},
                   {"kind": "evidence", "id": "basis", "claim": "note", "stance": "supports",
                    "text": FACT["observation"], "source": FACT["source"], "conditions": FACT["conditions"],
                    "version": version}]
        key = "memory:" + sha256(canonical([original, entries]).encode()).hexdigest()
        old = Store(project.db)
        task = old.create_task(**original, request_key=key, workspace=ws)["id"]
        old.claim_task(task, ws, expected_revision=1)
        old.finish_task(task, "Записано наблюдение", ws, expected_revision=2, entries=entries, conclusions=["note"])
        return task

    def test_retries_respect_original_spelling_when_legacy_notes_disagree(self):
        private = self.path / ".git"
        private.mkdir()
        (private / "HEAD").write_text("a" * 40, encoding="ascii")
        project = resolve_project(self.path, self.home)
        store = ProjectStore(project)
        ws = project.workspace
        lower = self.legacy_note(project, "a" * 40)
        upper = self.legacy_note(project, "A" * 40)
        store.reopen_task(upper, "Ошибка", "Отозвать", ws, expected_revision=3)
        store.claim_task(upper, ws, expected_revision=4)
        store.finish_task(upper, "Отозвано", ws, expected_revision=5,
                          entries=[{"kind": "withdraw", "target": "note", "reason": "Ошибка"}])
        before = store.audit(ws)
        for version, key, state in [("A" * 40, upper, "withdrawn"), ("a" * 40, lower, "supported")]:
            retry = store.remember(**(FACT | {"version": version}))
            self.assertEqual((retry["created"], retry["task_id"], retry["recorded_state"]), (False, key, state))
        with self.assertRaisesRegex(ConflictError, "ambiguous"):
            store.remember(**(FACT | {"version": "aA" * 20}))
        self.assertEqual(store.audit(ws), before)

    def test_legacy_git_note_retry_preserves_withdrawal_and_blocks_wrong_binding(self):
        private = self.path / ".git"
        private.mkdir()
        head = private / "HEAD"
        head.write_text("b" * 40, encoding="ascii")
        project = resolve_project(self.path, self.home)
        store = ProjectStore(project)
        ws = project.workspace
        task = self.legacy_note(project, "aA" * 20)
        store.rebuild_index(ws)
        for full_scan in (True, False):
            card = store.context(task_id=task, workspace=ws, for_use=True, full_scan=full_scan)["matches"][0]
            claim, = card["claims"]
            self.assertEqual(claim["action"], "recheck")
            self.assertTrue(claim["evidence"][0]["binding_conflict"])
            self.assertFalse(claim["evidence"][0]["active"])
            self.assertNotIn("text", claim)
        self.assertNotIn("binding_conflict", store.handoff(task, ws, revision=3)["evidence"][0])
        store.reopen_task(task, "Ошибка", "Отозвать", ws, expected_revision=3)
        store.claim_task(task, ws, expected_revision=4)
        store.finish_task(task, "Отозвано", ws, expected_revision=5,
                          entries=[{"kind": "withdraw", "target": "note", "reason": "Ошибка"}])
        head.write_text("a" * 40, encoding="ascii")
        before = store.audit(ws)
        for version in ("aA" * 20, "a" * 40, " " + "A" * 40 + " "):
            retry = store.remember(**(FACT | {"version": version}))
            self.assertEqual((retry["created"], retry["task_id"], retry["recorded_state"]),
                             (False, task, "withdrawn"))
        self.assertEqual(store.audit(ws), before)
        self.assertEqual(store.recall("quantity")["current"]["matches"][0]["claims"][0]["action"], "exclude")
        for change in ({"observation": "Новый замер"}, {"version": "c" * 40}, {"conditions": "CI"}):
            self.assertTrue(store.remember(**(FACT | {"version": "a" * 40} | change))["created"])

    def test_correction_replay_survives_head_change_and_rejects_legacy_binding_conflict(self):
        private = self.path / ".git"
        private.mkdir()
        head = private / "HEAD"
        head.write_text("b" * 40, encoding="ascii")
        project = resolve_project(self.path, self.home)
        store = ProjectStore(project)
        self.legacy_note(project, "A" * 40)
        original = store.remember("Quantity", "Исходная трактовка")
        request = dict(task_id=original["task_id"], expected_revision=3, reason="Уточнение")
        head.write_text("a" * 40, encoding="ascii")
        before = store.audit(project.workspace)
        with self.assertRaises(ConflictError):
            store.correct_note(**request, **{**FACT, "version": "a" * 40})
        self.assertEqual(store.audit(project.workspace), before)
        saved = store.correct_note(**request, **FACT)
        head.write_text("c" * 40, encoding="ascii")
        again = ProjectStore(resolve_project(self.path, self.home))
        repeat = again.correct_note(**request, **FACT)
        self.assertEqual(repeat, {**saved, "created": False, "repeated": True})
        card = again.context(task_id=repeat["task_id"], workspace=project.workspace, for_use=True)["matches"][0]
        self.assertEqual(card["claims"][0]["action"], "recheck")
        self.assertEqual(again.audit(project.workspace)["tasks"], 3)

    def test_implicit_version_rejects_checkout_change_during_read(self):
        git_dir = self.path / ".git"
        git_dir.mkdir()
        head = git_dir / "HEAD"
        head.write_text("a" * 40, encoding="ascii")
        store = ProjectStore(resolve_project(self.path, self.home))
        store.remember(**FACT)

        def switch_branch():
            head.write_text("b" * 40, encoding="ascii")
            return []

        with patch.object(store, "_observe", side_effect=switch_branch):
            with self.assertRaisesRegex(ConflictError, "HEAD"):
                store.context("quantity", store.scope, for_use=True)
            head.write_text("a" * 40, encoding="ascii")
            with self.assertRaisesRegex(ConflictError, "HEAD"):
                store.recall("quantity")
        head.write_text("a" * 40, encoding="ascii")
        previous = store.context("quantity", store.scope, for_use=True)
        switch_branch()
        with patch.object(store, "context", return_value=previous), self.assertRaisesRegex(ConflictError, "HEAD"):
            store.recall("quantity")
        historical = store.recall("quantity", version="a" * 40)
        self.assertEqual(historical["project"]["git_head"], "b" * 40)
        self.assertEqual(historical["current"]["matches"][0]["claims"][0]["action"], "use")
        self.assertEqual(store.recall("quantity")["current"]["matches"][0]["claims"][0]["action"], "recheck")

    def test_folder_without_marker_is_its_own_workspace(self):
        left = self.root / "plain"
        left.mkdir()
        right = self.root / "another" / "plain"
        right.mkdir(parents=True)
        a, b = [resolve_project(p, self.home) for p in (left, right)]
        self.assertNotEqual(a.identity, b.identity)
        self.assertNotEqual(a.db, b.db)
        saved = ProjectStore(a).remember(**FACT)
        with self.assertRaises(KeyError):
            ProjectStore(b).handoff(saved["task_id"], b.workspace)
        self.assertFalse(b.db.exists())

    def test_proposal_is_discoverable_but_not_usable(self):
        store = ProjectStore(self.project)
        saved = store.remember("unverified", "HiddenCandidate")
        self.assertEqual(saved["recorded_state"], "proposed")
        result = store.recall("HiddenCandidate")
        self.assertEqual(result["current"]["matches"][0]["claims"][0]["action"], "recheck")
        self.assertNotIn("HiddenCandidate", str(result))
        self.assertIn("HiddenCandidate", str(store.handoff(saved["task_id"], self.project.workspace)))

    def test_bad_encoder_does_not_disable_reading_or_saving(self):
        model = self.root / "model"
        model.mkdir()
        self.assertEqual(_floor(model, "a", "Заказ"), 0.67)
        policy = {"fingerprint": "a", "min_cosine": 0.44}
        (model / "retrieval.json").write_text(json.dumps(policy), encoding="utf-8")
        self.assertEqual(_floor(model, "a", "Заказ"), 0.44)
        with self.assertRaises(EncoderError):
            _floor(model, "b", "Заказ")
        store = ProjectStore(self.project, encoder_dir=model)
        saved = store.remember(**FACT)
        recall = store.recall("quantity")
        self.assertIn("encoder_warning", recall)
        self.assertEqual(recall["current"]["matches"][0]["task_id"], saved["task_id"])

    def test_malformed_and_sensitive_data_do_not_leave_partial_events(self):
        store = ProjectStore(self.project)
        for kw in [{"version": None}, {"observation": None}, {"source": ""}, {"sha256_hex": "bad"},
                   {"text": "password=" + "synthetic"}, {"conditions": ".env"}]:
            with self.subTest(field=next(iter(kw))), self.assertRaises(ValueError):
                store.remember(**(FACT | kw))
        with self.assertRaises(ValueError):
            store.create_task("task", "API_KEY=" + "synthetic", "step", self.project.workspace)
        with self.assertRaises(ValueError):
            store.create_task("task", "goal", "step", self.project.workspace, "memory:reserved")
        self.assertEqual(store.audit(self.project.workspace)["events"], 0)

    def test_concurrent_first_writers_and_retry_after_withdrawal(self):
        def write(_):
            return ProjectStore(self.project).remember(**FACT)

        with ThreadPoolExecutor(max_workers=4) as threads:
            results = list(threads.map(write, range(8)))
        self.assertEqual(sum(r["created"] for r in results), 1)
        self.assertEqual(len({r["task_id"] for r in results}), 1)
        task = results[0]["task_id"]
        ws = self.project.workspace
        store = ProjectStore(self.project)
        store.reopen_task(task, "Ошибочная запись", "Отозвать", ws, expected_revision=3)
        store.claim_task(task, ws, expected_revision=4)
        store.finish_task(task, "Отозвано", ws, expected_revision=5,
                          entries=[{"kind": "withdraw", "target": "note", "reason": "Ошибка"}])
        retry = store.remember(**FACT)
        self.assertFalse(retry["created"])
        self.assertEqual(retry["recorded_state"], "withdrawn")
        self.assertEqual(store.audit(ws)["events"], 6)

    def test_pinned_watch_blocks_stale_claim_and_untrusted_file_is_ignored(self):
        path = self.path / "continuum.watch.json"
        path.write_text("invalid", encoding="utf-8")
        self.assertIsNone(resolve_project(self.path, self.home).watch)
        spec = {"workspace": "test", "sources": [{"kind": "file", "conditions": "local",
                                                "source": "schema", "path": "contract.txt"}]}
        path.write_text(json.dumps(spec), encoding="utf-8")
        tracked = self.path / "contract.txt"
        tracked.write_bytes(b"old")
        bind(self.home, self.project.identity, workspace="test", watch_sha256=sha256(path.read_bytes()).hexdigest())
        approved = self.home / "bindings" / (self.project.identity + ".watch.json")
        shutil.copyfile(path, approved)
        path.unlink()
        store = ProjectStore(resolve_project(self.path, self.home))
        obs = FACT | {"version": None, "sha256_hex": sha256(b"old").hexdigest()}
        store.remember(**obs)
        tracked.write_bytes(b"new")
        card = store.recall("quantity")["current"]["matches"][0]
        self.assertEqual(card["claims"][0]["action"], "recheck")
        self.assertNotIn(FACT["text"], str(card))
        with self.assertRaises(ConflictError):
            store.remember(**(obs | {"title": "Wrong"}))
        self.assertEqual(store.audit("test")["events"], 3)
        approved.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            resolve_project(self.path, self.home)

    def watched_quantities(self, **profile):
        tracked = self.path / "contract.txt"
        tracked.write_bytes(b"old")
        spec = dict(kind="file", conditions="local", source="schema", path=tracked.name)
        watch = canonical(dict(workspace="test", sources=[spec])).encode()
        binding = bind(self.home, self.project.identity, workspace="test",
                       watch_sha256=sha256(watch).hexdigest(), **profile)
        binding.with_suffix(".watch.json").write_bytes(watch)
        store = ProjectStore(resolve_project(self.path, self.home))
        for i in range(2):
            store.remember(**(FACT | dict(title=f"quantity {i}", version=None, sha256_hex=sha256(b"old").hexdigest())))
        return store, tracked

    def test_recall_page_rejects_watch_changed_during_read_and_between_pages(self):
        store, tracked = self.watched_quantities()
        first = store.recall("quantity", page="first", limit=1)["current"]
        self.assertEqual(first["matches"][0]["claims"][0]["action"], "use")
        observe = store._observe

        def change_after_observation():
            signals = observe()
            tracked.write_bytes(b"changed")
            return signals

        with patch.object(store, "_observe", side_effect=change_after_observation):
            with self.assertRaisesRegex(ConflictError, "watch changed"):
                store.recall("quantity", page=first["next_page"])
        with self.assertRaisesRegex(ValueError, "restart"):
            store.recall("quantity", page=first["next_page"])
        fresh = store.recall("quantity", page="first")["current"]
        self.assertEqual([c["claims"][0]["action"] for c in fresh["matches"]], ["recheck", "recheck"])

    def test_recall_checks_current_sources_after_reading_archive_previews(self):
        self.sample_archive()
        store, tracked = self.watched_quantities(wings=["orders"])
        search = Archive.search

        def change_during_search(archive, *args, **kwargs):
            preview = search(archive, *args, **kwargs)
            tracked.write_bytes(b"changed")
            return preview

        with patch.object(Archive, "search", change_during_search):
            first = store.recall("quantity", page="first", limit=1)
        self.assertEqual(first["history"][0]["wing"], "orders")
        tail = store.recall("quantity", page=first["current"]["next_page"])
        for reply in (first, tail):
            card, = reply["current"]["matches"]
            self.assertEqual(card["claims"][0]["action"], "recheck")
            self.assertNotIn(FACT["text"], canonical(card))

    def test_explicit_alias_and_rejection_of_cycles_and_own_data(self):
        other = self.root / "copy"
        other.mkdir()
        identity = locate(other).identity
        bind(self.home, identity, share=self.project.identity)
        linked = resolve_project(other, self.home)
        self.assertEqual(linked.db, self.project.db)
        self.assertNotEqual(linked.location.checkout, self.project.location.checkout)
        bind(self.home, self.project.identity, share=identity)
        with self.assertRaises(ValueError):
            resolve_project(other, self.home)
        bind(self.home, identity)
        ProjectStore(resolve_project(other, self.home)).remember(**FACT)
        bind(self.home, identity, share=self.project.identity)
        with self.assertRaises(ValueError):
            resolve_project(other, self.home)

    def test_rejects_replaced_root_and_unsafe_binding(self):
        store = ProjectStore(self.project)
        (self.path / ".git").mkdir()
        with self.assertRaises(ValueError):
            store.remember(**FACT)
        path = bind(self.home, locate(self.path).identity, share="../invalid")
        with self.assertRaises(ValueError):
            resolve_project(self.path, self.home)
        path.write_text('{"schema":1,"schema":1}', encoding="utf-8")
        with self.assertRaises(ValueError):
            resolve_project(self.path, self.home)

    @unittest.skipUnless(os.name == "nt", "Windows extended paths")
    def test_transient_extended_path_during_first_directory_creation(self):
        db = self.project.db
        extended = Path("\\\\?\\" + str(db.parent))
        with patch.object(Path, "resolve", side_effect=[extended, db.parent]):
            isolated(db)
        with patch.object(Path, "resolve", return_value=extended), self.assertRaises(ValueError):
            isolated(db)
        with patch.object(Path, "resolve", return_value=self.root / "other"), self.assertRaises(ValueError):
            isolated(db)
        self.assertFalse(self.home.exists())

    def test_hardlinked_database_rejected(self):
        store = ProjectStore(self.project)
        store.remember(**FACT)
        os.link(self.project.db, self.root / "link")
        with self.assertRaises(ValueError):
            store.remember("should not write", "test")

    def test_workspace_change_cannot_hide_or_append_to_a_different_journal(self):
        ProjectStore(self.project).remember(**FACT)
        bind(self.home, self.project.identity, workspace="other")
        other = ProjectStore(resolve_project(self.path, self.home))
        with self.assertRaises(IntegrityError):
            other.remember(**FACT)
        with self.assertRaises(PermissionError):
            other.backup(self.root / "bad.sqlite3")

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_checkpoint_compares_the_writers_checkout_and_head_only_on_live_reads(self):
        from continuum_next.cli import render

        git(self.path, "init", "-q")
        git(self.path, "commit", "-qm", "Initial", "--allow-empty")
        linked = self.root / "linked"
        git(self.path, "worktree", "add", "-q", "--detach", str(linked))
        writer = ProjectStore(resolve_project(self.path, self.home))
        reader = ProjectStore(resolve_project(linked, self.home), review_scope="project")
        ws = writer.scope
        key = writer.create_task("Export", "schema", "edit", ws, version="api-v2")["id"]
        writer.claim_task(key, ws, expected_revision=1)
        saved = writer.checkpoint_task(key, "test", "edited", ws, expected_revision=2)
        origin = dict(checkout_id=writer.project.location.checkout, git_head=writer.project.revision, revision=3)
        self.assertEqual(saved["checkpoint_origin"], origin)
        before = writer.audit(ws)
        for view, moved in [(writer, False), (reader, True)]:
            packet = view.pinned_handoff(key, ws)
            expected = dict(origin, checkout_changed=moved, head_changed=False)
            self.assertEqual(packet["task"]["checkpoint_origin"], expected)
            self.assertEqual(view.bootstrap(ws)["tasks"][0]["checkpoint_origin"], expected)
            self.assertEqual("другой рабочей копии" in render(packet), moved)
            self.assertEqual(view.handoff(key, ws, revision=3)["task"]["checkpoint_origin"], origin)
        git(linked, "commit", "-qm", "Next", "--allow-empty")
        changed = reader.handoff(key, ws)
        self.assertIn("HEAD отличается", render(changed))
        self.assertEqual(changed["task"]["checkpoint_origin"], dict(origin, checkout_changed=True, head_changed=True))
        self.assertEqual(reader.audit(ws), before)

        reader.claim_task(key, ws, expected_revision=3)
        self.assertEqual(reader.get_task(key, ws)["checkpoint_origin"], origin)
        updated = reader.checkpoint_task(key, "repeat", "tested", ws, expected_revision=4, release=False)
        self.assertEqual(updated["version"], "api-v2")
        self.assertEqual(updated["checkpoint_origin"], dict(checkout_id=reader.project.location.checkout,
                                                            git_head=reader.project.revision, revision=5))
        historical = writer.bootstrap(ws, at_seq=saved["updated_seq"])
        self.assertEqual(historical["tasks"][0]["checkpoint_origin"], origin)
        reader.finish_task(key, "done", ws, expected_revision=5)
        writer.reopen_task(key, "again", "review", ws, expected_revision=6)
        self.assertNotIn("checkpoint_origin", writer.handoff(key, ws)["task"])

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_checkpoint_handles_unborn_head_and_a_later_save_without_git_metadata(self):
        git(self.path, "init", "-q")
        store = ProjectStore(resolve_project(self.path, self.home))
        ws = store.scope
        key = store.create_task("Export", "schema", "edit", ws)["id"]
        store.claim_task(key, ws, expected_revision=1)
        store.checkpoint_task(key, "test", "edited", ws, expected_revision=2)
        origin = store.handoff(key, ws)["task"]["checkpoint_origin"]
        self.assertIsNone(origin["git_head"])
        self.assertIsNone(origin["head_changed"])
        self.assertFalse(origin["checkout_changed"])
        git(self.path, "commit", "-qm", "Initial", "--allow-empty")
        self.assertIsNone(store.bootstrap(ws)["tasks"][0]["checkpoint_origin"]["head_changed"])
        other = Store(store.path)
        other.claim_task(key, ws, expected_revision=3)
        other.checkpoint_task(key, "deploy", "tested", ws, expected_revision=4)
        self.assertNotIn("checkpoint_origin", store.handoff(key, ws)["task"])
        self.assertNotIn("checkpoint_origin", store.bootstrap(ws)["tasks"][0])

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_linked_worktree_nested_repo_and_same_name_clone(self):
        git(self.path, "init", "-q")
        git(self.path, "commit", "-qm", "Initial", "--allow-empty")
        git(self.path, "pack-refs", "--all")
        primary = resolve_project(self.sub, self.home)
        self.assertEqual(primary.revision, git(self.path, "rev-parse", "HEAD"))
        self.assertEqual(primary.location.kind, "git")
        linked = self.root / "linked"
        git(self.path, "worktree", "add", "-q", "--detach", str(linked))
        other = resolve_project(linked, self.home)
        self.assertEqual(other.identity, primary.identity)
        self.assertNotEqual(other.location.checkout, primary.location.checkout)
        self.assertEqual(other.location.kind, "worktree")
        writer = ProjectStore(primary)
        writer.remember(**FACT)
        reader = ProjectStore(other)
        self.assertEqual(reader.recall("quantity")["current"]["matches"][0]["claims"][0]["action"], "use")
        git(linked, "commit", "-qm", "Other", "--allow-empty")
        card = reader.recall("quantity")["current"]["matches"][0]
        self.assertEqual(card["claims"][0]["action"], "recheck")
        self.assertNotIn(FACT["text"], str(card))
        stale = reader.remember(**(FACT | {"title": "Past", "version": primary.revision}))
        prior = reader.context(task_id=stale["task_id"], workspace=other.workspace, for_use=True)
        self.assertEqual(prior["matches"][0]["claims"][0]["action"], "recheck")
        self.assertEqual(writer.recall("quantity")["current"]["matches"][0]["claims"][0]["action"], "use")
        fake = self.root / "unrelated"
        fake.mkdir()
        shutil.copyfile(linked / ".git", fake / ".git")
        self.assertNotEqual(resolve_project(fake, self.home).identity, primary.identity)
        clone = self.root / "independent" / self.path.name
        git(self.root, "clone", "-q", "--no-local", str(self.path), str(clone))
        self.assertNotEqual(resolve_project(clone, self.home).identity, primary.identity)
        git(self.sub, "init", "-q")
        nested = resolve_project(self.sub, self.home)
        self.assertNotEqual(nested.identity, primary.identity)
        self.assertEqual(ProjectStore(nested).recall("quantity")["current"]["matches"], [])

    def test_recall_includes_the_best_match_from_each_wing_and_preserves_page_offsets(self):
        bind(self.home, self.project.identity, wings=["orders", "empty", "delivery"])
        store = ProjectStore(resolve_project(self.path, self.home))

        def page(wing, query, *, limit):
            size = {"orders": 3, "empty": 0, "delivery": 1}[wing]
            return {"has_more": size > limit,
                    "matches": [{"task_id": f"{wing}-{i}", "redacted": False, "preview": query,
                                 "preview_offset": 800 + i} for i in range(min(limit, size))]}

        with patch.object(Archive, "search", side_effect=page):
            answer = store.recall("quantity", limit=3)
            self.assertEqual([x["task_id"] for x in answer["history"]], ["orders-0", "delivery-0", "orders-1"])
            self.assertEqual([x["preview_offset"] for x in answer["history"]], [800, 800, 801])
            self.assertTrue(answer["history_omitted"])
            self.assertTrue(all(not x["usable"] and x["action"] == "recheck" for x in answer["history"]))
            self.assertFalse(store.recall("quantity", limit=5)["history_omitted"])
        self.assertFalse(self.project.db.exists())

    def sample_archive(self, snapshot=None):
        if snapshot is None:
            snapshot = Path(__file__).resolve().parents[1] / "examples/mempalace.jsonl"
        folder = self.home / "archives"
        db = folder / "export.sqlite3"
        report = import_drawers(snapshot, wing="orders", workspace="orders", target=db,
                                expected_sha256=sha256(snapshot.read_bytes()).hexdigest(), apply=True)
        before = sha256(db.read_bytes()).hexdigest()
        catalog = folder / "catalog.json"
        catalog.write_text(json.dumps({"schema": 1, "projects": [{"wing": "orders", "group": "notes",
                           "key": "export", "dbsha": before, "verified": report["imported"]}]}), encoding="utf-8")
        pins = self.home / "dist"
        pins.mkdir()
        (pins / "catalog.sha256").write_text(sha256(catalog.read_bytes()).hexdigest(), encoding="ascii")
        return catalog, db, before

    def long_archive(self, texts):
        snapshot = self.root / "panel.jsonl"
        items = [dict(drawer_id=f"case-{i}", wing="orders", room="contracts", content=text)
                 for i, text in enumerate(texts)]
        snapshot.write_text("".join(canonical(item) + "\n" for item in items), encoding="utf-8")
        _, db, before = self.sample_archive(snapshot)
        bind(self.home, self.project.identity, wings=["orders"])
        return Archive(resolve_project(self.path, self.home)), db, before

    def test_recall_pages_search_the_archive_only_once_even_when_the_encoder_is_unavailable(self):
        archive, _, _ = self.long_archive(["quantity one", "quantity two"])
        store = ProjectStore(archive.project, encoder_dir=self.home / "missing")
        for i in range(3):
            store.remember(**(FACT | dict(title=f"quantity {i}")))
        first = store.recall("quantity", limit=1, page="first")
        self.assertTrue(first["history_omitted"])
        self.assertEqual(first["history"][0]["action"], "recheck")
        self.assertTrue(first["encoder_warning"])
        with patch.object(Archive, "search", side_effect=AssertionError("repeated archive search")):
            tail = store.recall("quantity", page=first["current"]["next_page"])
        self.assertEqual(set(tail), {"trust", "current", "encoder_warning"})
        self.assertEqual(len(tail["current"]["matches"]), 2)
        self.assertIsNone(tail["current"]["next_page"])

    def test_archive_preview_locates_literal_tail_with_original_unicode_offsets(self):
        text = "ßы " * 1200 + "Lichtstraße"
        archive, db, before = self.long_archive([text])
        for mode in ("lexical", "concepts"):
            page = archive.search("orders", "LICHTSTRASSE", mode=mode)
            item, = page["matches"]
            self.assertIn("Lichtstraße", item["preview"][:360])
            self.assertGreater(item["preview_offset"], 0)
            self.assertEqual(item["preview"], text[item["preview_offset"]:][:600])
            reread = archive.show("orders", task_id=item["task_id"], offset=item["preview_offset"], limit=600)
            self.assertEqual(reread["text"], item["preview"])
        reply = ProjectStore(archive.project).recall("LICHTSTRASSE")
        self.assertIn("Lichtstraße", reply["history"][0]["preview"])
        self.assertEqual(reply["history"][0]["action"], "recheck")
        self.assertEqual(sha256(db.read_bytes()).hexdigest(), before)

    def test_archive_budget_counts_utf8_bytes_and_keeps_history_visible(self):
        texts = ["quartz " + "🌏" * 640 + str(i) for i in range(10)]
        archive, _, _ = self.long_archive(texts)
        page = archive.search("orders", "quartz", limit=10)
        self.assertLessEqual(len(canonical(page).encode()), 24576)
        self.assertEqual(len(page["matches"]), 10)
        self.assertFalse(page["has_more"])
        self.assertTrue(all(row["has_more"] and "quartz" in row["preview"] for row in page["matches"]))
        self.assertEqual(len(archive.search("orders", "quartz", limit=1)["matches"][0]["preview"]), 600)
        with patch("continuum_next.archive._note", return_value=(
                dict(id="🌏" * 500, room="🍊" * 250, source="🌳" * 220), texts[0])):
            small = archive.search("orders", "quartz", limit=10)
        self.assertLessEqual(len(canonical(small).encode()), 24576)
        self.assertGreater(len(small["matches"]), 0)
        self.assertTrue(small["has_more"])
        self.assertEqual(small["omitted_tasks"], 10 - len(small["matches"]))

    def test_long_archive_notes_do_not_consume_the_candidate_budget(self):
        texts = ["part " + str(i) + " " + "bar " * 5430 + "quartz" for i in range(5)]
        archive, db, before = self.long_archive(texts)
        for mode, limit in (("lexical", 5), ("concepts", 10), ("auto", 3)):
            page = archive.search("orders", "quartz", limit=limit, mode=mode)
            self.assertEqual(len(page["matches"]), min(5, limit))
            self.assertEqual(len({m["task_id"] for m in page["matches"]}), min(5, limit))
            self.assertEqual(page["omitted_tasks"], max(0, 5 - limit))
            self.assertEqual(page["has_more"], limit < 5)
            self.assertEqual((page["action"], page["usable"]), ("recheck", False))
        self.assertEqual(sha256(db.read_bytes()).hexdigest(), before)

    def test_auto_archive_falls_back_only_for_encoder_failure(self):
        self.sample_archive()
        bind(self.home, self.project.identity, wings=["orders"])
        project = resolve_project(self.path, self.home)
        archive = Archive(project)
        (self.home / "model").mkdir()
        result = ProjectStore(project).recall("quantity")
        self.assertEqual(result["archive_errors"], [])
        self.assertEqual(result["archive_encoder_fallback"], ["orders"])
        self.assertEqual(result["history"][0]["action"], "recheck")
        page = archive.search("orders", "quantity")
        self.assertEqual((page["mode"], page["search_mode"]), ("auto", "concepts"))
        self.assertIn("encoder_warning", page)
        with self.assertRaises(EncoderError):
            archive.search("orders", "quantity", mode="hybrid")
        (self.home / "dist/passages.sha256").write_text("0" * 64, encoding="ascii")
        with self.assertRaises(IntegrityError):
            archive.search("orders", "quantity?")
        with patch.object(Archive, "_passages", side_effect=EncoderError("encoder unavailable")):
            page = archive.search("orders", "quantity?")
            self.assertEqual(page["search_mode"], "concepts")
            self.assertTrue(page["matches"])

    def test_bad_catalog_entry_does_not_hide_current_or_adjacent_notes(self):
        catalog, _, _ = self.sample_archive()
        pin = self.home / "dist/catalog.sha256"
        doc = json.loads(catalog.read_bytes())
        bind(self.home, self.project.identity, wings=["orders", "broken"])
        store = ProjectStore(resolve_project(self.path, self.home))
        store.remember(**FACT)
        base = doc["projects"][0] | {"wing": "broken"}
        for bad in ({"wing": "broken"}, base | {"key": None}, base | {"dbsha": []},
                    base | {"counts": None}, base | {"verified": True}):
            with self.subTest(row=bad):
                catalog.write_bytes(json.dumps({"schema": 1, "projects": [bad, *doc["projects"]]}).encode())
                pin.write_text(sha256(catalog.read_bytes()).hexdigest(), encoding="ascii")
                result = store.recall("quantity")
                self.assertEqual(result["archive_errors"], ["broken"])
                self.assertEqual(result["history"][0]["wing"], "orders")
                self.assertEqual(result["current"]["matches"][0]["claims"][0]["action"], "use")
                with self.assertRaises(ValueError):
                    Archive(store.project).projects()

    def test_archive_groups_fail_independently_but_do_not_resolve_ambiguity(self):
        catalog, db, before = self.sample_archive()
        pin = self.home / "dist/catalog.sha256"
        row, = json.loads(catalog.read_bytes())["projects"]
        bind(self.home, self.project.identity, wings=["orders"])
        store = ProjectStore(resolve_project(self.path, self.home))
        store.remember(**FACT)
        archive = Archive(store.project)

        def publish(*items):
            catalog.write_bytes(json.dumps({"schema": 1, "projects": list(items)}).encode())
            pin.write_text(sha256(catalog.read_bytes()).hexdigest(), encoding="ascii")

        for group in ("summaries", "graph"):
            publish(dict(row, group=group, verified=True), row)
            page = archive.search("orders", "quantity")
            hit, = page["matches"]
            self.assertEqual(archive.show("orders", hit["task_id"])["text"], hit["preview"])
            self.assertEqual(store.recall("quantity")["history"][0]["task_id"], hit["task_id"])
            with self.assertRaises(ValueError):
                archive.search("orders", "quantity", group=group)
            with self.assertRaises(ValueError):
                archive.projects()
        for other in (row, dict(row, group=None), dict(row, verified=False)):
            publish(row, other)
            self.assertEqual(store.recall("quantity")["archive_errors"], ["orders"])
        side = db.with_suffix(".json")
        for ids in (None, "decision-01", [None], ["decision-01"], {"decision-01": True}):
            side.write_bytes(json.dumps({"redacted": ids}).encode())
            publish(dict(row, side_sha256=sha256(side.read_bytes()).hexdigest()))
            result = store.recall("quantity")
            self.assertEqual(result["current"]["matches"][0]["claims"][0]["action"], "use")
            if not isinstance(ids, (list, dict)) or None in ids:
                self.assertEqual(result["archive_errors"], ["orders"])
            else:
                self.assertTrue(result["history"][0]["redacted"])
        self.assertEqual(sha256(db.read_bytes()).hexdigest(), before)

    def test_invalid_multilingual_group_does_not_hide_active_recall(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("optional numpy not installed")
        catalog, _, _ = self.sample_archive()
        bind(self.home, self.project.identity, wings=["orders"])
        store = ProjectStore(resolve_project(self.path, self.home))
        store.remember(**FACT)
        archive = Archive(store.project)
        task = archive.search("orders", "quantity")["matches"][0]["task_id"]
        folder = catalog.parent / "passages"
        folder.mkdir()
        vector = np.zeros(384, dtype="<f4")
        vector[0] = 1
        model = SimpleNamespace(np=np, fingerprint="fixture", encode=lambda _: vector.tobytes())
        raw = vector.tobytes() * 2
        (folder / "export.f32").write_bytes(raw)
        manifest = catalog.parent / "passages.json"
        pin = self.home / "dist/passages.sha256"
        valid = {"ids": [task], "starts": [0], "spans": [[0, 60]]}

        def publish(parts, *, missing=False):
            payload = json.dumps(parts).encode()
            (folder / "export.json").write_bytes(payload)
            entry = {"file": sha256(payload).hexdigest(), "vectors": sha256(raw).hexdigest(), "count": 1}
            doc = {"source": sha256(catalog.read_bytes()).hexdigest(), "model": model.fingerprint,
                   "groups": {} if missing else {"export": entry}}
            manifest.write_bytes(json.dumps(doc).encode())
            pin.write_text(sha256(manifest.read_bytes()).hexdigest(), encoding="ascii")

        with patch("continuum_next.archive.embeddings.load", return_value=model):
            publish(valid)
            self.assertEqual(store.recall("quantity?")["history"][0]["task_id"], task)
            for change in (None, {"ids": None}, {"ids": [[]]}, {"starts": [-1]}, {"starts": [True]},
                           {"spans": [[]]}, {"spans": []}, {"spans": [["0"]]}):
                with self.subTest(change=change):
                    publish(valid | (change or {}), missing=change is None)
                    result = store.recall("quantity?")
                    self.assertEqual(result["archive_errors"], ["orders"])
                    self.assertEqual(result["current"]["matches"][0]["claims"][0]["action"], "use")
                    self.assertFalse(result["history"])
                    with self.assertRaises(IntegrityError):
                        archive.search("orders", "quantity?", mode="multilingual")

    def test_only_explicitly_bound_archive_is_searchable_and_never_accepted(self):
        catalog, db, before = self.sample_archive()
        with self.assertRaises(ValueError):
            Archive(self.project).search("orders", "quantity")
        preview = bind_archive(self.project, "orders")
        self.assertEqual(preview["status"], "preview")
        with self.assertRaises(ConflictError):
            bind_archive(self.project, "orders", "0" * 64)
        self.assertFalse((self.home / "bindings").exists())
        self.assertEqual(bind_archive(self.project, "orders", preview["digest"])["status"], "bound")
        approved = resolve_project(self.path, self.home)
        self.assertEqual(bind_archive(approved, "orders", preview["digest"])["status"], "already_bound")
        archive = Archive(approved)
        self.assertEqual(archive.projects()["total_archives"], 1)
        store = ProjectStore(approved)
        limited = store.recall("quantity корзину", limit=1)
        self.assertEqual(len(limited["history"]), 1)
        self.assertTrue(limited["history_omitted"])
        self.assertFalse(store.recall("quantity корзину", limit=2)["history_omitted"])
        with patch.object(Archive, "_passages", return_value={limited["history"][0]["task_id"]: 0, "next": 0}):
            page = archive.search("orders", "quantity", mode="multilingual", limit=1)
            self.assertTrue(page["has_more"])
            self.assertIsNone(page["omitted_tasks"])
            self.assertEqual(len(page["matches"]), 1)
        result = store.recall("quantity")
        self.assertTrue(result["history"])
        self.assertFalse(result["history"][0]["usable"])
        self.assertEqual(result["current"]["matches"], [])
        self.assertEqual(store.recall("quantity", include_archive=False)["history"], [])
        self.assertFalse(approved.db.exists())
        task = result["history"][0]["task_id"]
        page = archive.show("orders", task, limit=8)
        next_page = archive.show("orders", drawer_id=page["origin"]["id"], offset=page["next_offset"])
        self.assertEqual(page["text"] + next_page["text"], archive.show("orders", task)["text"])
        self.assertEqual(next_page["action"], "recheck")
        self.assertEqual(sha256(db.read_bytes()).hexdigest(), before)
        catalog.write_text("{}", encoding="utf-8")
        with self.assertRaises(IntegrityError):
            archive.projects()
        store.remember(**FACT)
        degraded = store.recall("quantity")
        self.assertEqual(degraded["archive_errors"], ["orders"])
        self.assertTrue(degraded["current"]["matches"])

    def test_staged_project_rechecks_workspace_after_snapshot_change(self):
        store = ProjectStore(self.project)
        ws = self.project.workspace
        self.assertEqual(store.rebuild_index(ws, staged=True)["tasks"], 0)
        store.remember(**FACT)
        other = Store(store.path)
        with other._tx(write=True) as db:
            db.execute("DELETE FROM search_terms WHERE workspace=?", (ws,))
        self.assertFalse(store.status(ws)["index_ready"])
        read = store._packet

        def interleave(*args):
            other.create_task("Other", "Test", "Check", workspace="foreign")
            return read(*args)

        with (patch.object(store, "_packet", side_effect=interleave),
              self.assertRaisesRegex(IntegrityError, "another workspace")):
            store.rebuild_index(ws, staged=True)
        self.assertFalse(other.status(ws)["index_ready"])
        self.assertEqual(other.audit("foreign")["events"], 1)

    def test_cli_and_auto_config_do_not_pin_installation_directory(self):
        def cli(cwd, *args, status=0):
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
            result = subprocess.run([sys.executable, "-B", "-P", "-m", "continuum_next", "--json",
                                     "--auto", "--home", str(self.home), *args], env=env, cwd=cwd,
                                    encoding="utf-8", capture_output=True, timeout=20)
            self.assertEqual(result.returncode, status, result.stderr)
            return result.stderr if status else json.loads(result.stdout)

        config = cli(self.path, "mcp-config")
        self.assertNotIn("cwd", config)
        self.assertIn("-I", config["args"])
        self.assertNotIn(str(self.path), config["args"])
        self.assertFalse(cli(self.sub, "project")["initialized"])
        self.assertFalse(self.home.exists())
        cli(self.path, "--db", "other.db", "project", status=2)
        cli(self.path, "--workspace", "other", "project", status=2)
        cli(self.path, "--watch", "unknown", "project", status=2)
        saved = cli(self.path, "remember", "Пример", "--text", "Проверка количества")
        self.assertEqual(cli(self.sub, "recall", "Пример")["current"]["matches"][0]["task_id"], saved["task_id"])
        self.assertEqual(cli(self.sub, "reindex", "--staged"), cli(self.path, "reindex"))
        audit = cli(self.path, "audit")
        self.assertEqual(audit["events"], 3)
        target = self.root / "backup.sqlite3"
        self.assertEqual(cli(self.sub, "backup", str(target))["backup"], str(target))
        from continuum_next import Store
        self.assertEqual(Store(target, create=False).audit(self.project.workspace), audit)

        args = ["--strict", "correct-note", saved["task_id"], "Количество", "--rev", "3",
                "--reason", "Исправлен тип", "--text", "Строка", "--observation", "В кавычках",
                "--source", "schema", "--conditions", "local", "--version", "api-v1", "--project-version", "v1"]
        corrected = cli(self.sub, *args)
        repeat = ProjectStore(self.project).correct_note(
            saved["task_id"], expected_revision=3, reason="Исправлен тип", title="Количество", text="Строка",
            observation="В кавычках", source="schema", conditions="local", version="api-v1",
            project_version="v1", strict=True)
        self.assertEqual(repeat, {**corrected, "created": False, "repeated": True})
        self.assertEqual(cli(self.path, "recall", "Пример")["current"]["matches"][0]["superseded_by"],
                         corrected["task_id"])
        cli(self.path, *args, "--text", "Другое исправление", status=3)
        withdraw = ["withdraw-note", corrected["task_id"], "--rev", "3", "--reason", "Другой стенд"]
        receipt = cli(self.sub, *withdraw)
        self.assertEqual((receipt["revision"], receipt["recorded_state"], receipt["repeated"]), (6, "withdrawn", False))
        self.assertEqual(cli(self.path, *withdraw), {**receipt, "repeated": True})
        cli(self.path, *withdraw, "--reason", "Другая причина", status=3)
