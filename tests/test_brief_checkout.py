"""Передача шага через brief зависит от рабочей копии читателя."""
from contextlib import chdir, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from continuum_next import Store, cli
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from test_global_memory import git


STEP = "Сверить локальный черновик draft.ts"


class BriefCheckout(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.main, self.other, self.home = root / "writer", root / "reader", root / "profile"
        self.main.mkdir()
        self.manifest = self.main / "package.json"
        self.manifest.write_bytes(b'{"type":"module"}')

    def open(self, path, **options):
        return ProjectStore(resolve_project(path, self.home), strict=True, **options)

    def save(self, writer, *, version=None, conditions="local"):
        ws = writer.scope
        key = writer.create_task("Modules", "Check format", "Read manifest", ws, version=version)["id"]
        writer.claim_task(key, ws, expected_revision=1)
        saved = writer.checkpoint_task(key, STEP, "Draft", ws, expected_revision=2, entries=[
            dict(kind="claim", id="format", text="ES modules"),
            dict(kind="evidence", id="manifest", claim="format", source="package.json", stance="supports",
                 text="Read type", conditions=conditions, sha256=sha256(self.manifest.read_bytes()).hexdigest())])
        return key, saved

    def linked(self):
        if not shutil.which("git"):
            self.skipTest("requires git")
        git(self.main, "init", "-q")
        git(self.main, "add", "package.json")
        git(self.main, "commit", "-qm", "Initial")
        git(self.main, "worktree", "add", "-q", "--detach", str(self.other))
        (self.main / "draft.ts").write_text("export const n = 1", encoding="utf-8")
        return self.open(self.main), self.open(self.other)

    def read_cli(self, path, key, *options):
        out = StringIO()
        with chdir(path), redirect_stdout(out):
            code = cli.main(["--auto", "--home", str(self.home), "--strict", *options,
                             "brief", key, "--conditions", "local"])
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_same_commit_only_writer_has_the_draft(self):
        writer, reader = self.linked()
        ws = writer.scope
        key, saved = self.save(writer)
        writer.rebuild_index(ws)
        before = writer.audit(ws, diagnostics=True)
        self.assertFalse((self.other / "draft.ts").exists())
        current = writer.brief(key, ws, conditions="local")
        self.assertEqual(current["proposed"]["next_step"], STEP)
        self.assertFalse(current["warnings"])
        self.assertEqual(current["task"]["checkpoint_origin"], writer.handoff(key, ws)["task"]["checkpoint_origin"])
        for view in (reader, self.open(self.other, review_scope="project")):
            card = view.brief(key, ws, conditions="local")
            comparison = view.handoff(key, ws)["task"]["checkpoint_origin"]
            self.assertEqual(comparison, dict(saved["checkpoint_origin"], checkout_changed=True, head_changed=False))
            self.assertEqual(card["task"]["checkpoint_origin"], comparison)
            self.assertEqual(view.bootstrap(ws)["tasks"][0]["checkpoint_origin"], comparison)
            self.assertNotEqual(card["snapshot"], current["snapshot"])
            self.assertIn("checkout_changed", [w.get("reason") for w in card["warnings"]])
            self.assertEqual(card["proposed"], {"handoff": {"task_id": key, "revision": 3}})
            self.assertNotIn(STEP, canonical(card))
            self.assertEqual(card["decisions"], current["decisions"])
            self.assertEqual(card["decisions"][0]["action"], "use")
            self.assertEqual(view.handoff(key, ws, revision=3)["task"]["checkpoint_origin"], saved["checkpoint_origin"])
        self.assertEqual(writer.brief(key, ws, conditions="local"), current)
        self.assertEqual(writer.audit(ws, diagnostics=True), before)
        reader.claim_task(key, ws, expected_revision=3)
        historical = reader.bootstrap(ws, at_seq=saved["updated_seq"])
        self.assertEqual(historical["tasks"][0]["checkpoint_origin"], saved["checkpoint_origin"])

    def test_next_step_warns_on_the_first_page_and_keeps_a_verified_fact(self):
        writer, reader = self.linked()
        key, saved = self.save(writer)
        opts = dict(query="package.json", version=writer.project.revision, conditions="local")
        self.assertFalse(writer.next_step(writer.scope, **opts)["warnings"])
        baseline = writer.audit(writer.scope)
        for size in (1024, 4096, 8192, 12288, 24576):
            step = reader.next_step(reader.scope, max_bytes=size, **opts)
            self.assertLessEqual(len(canonical(step).encode()), size)
            self.assertIn("checkout_changed", [w.get("reason") for w in step["warnings"]])
            self.assertIn("другой рабочей копии", cli.render(step))
            self.assertNotIn(STEP, canonical(step))
            self.assertEqual(step["next_check"], dict(operation="inspect_handoff", verified=False))
            ref = step["task"]
            self.assertEqual((ref["task_id"], ref["revision"], ref["head"]), (key, 3, saved["head"]))
            if size > 1024:
                self.assertEqual(step["decisions"][0]["action"], "use")
                self.assertEqual(step["decisions"][0]["basis"][0]["id"], "manifest")
        self.assertEqual(writer.audit(writer.scope), baseline)

    def test_cli_shows_checkout_warning_and_handoff(self):
        writer, reader = self.linked()
        key, _ = self.save(writer)
        self.assertEqual(json.loads(self.read_cli(self.other, key, "--json")),
                         reader.brief(key, writer.scope, conditions="local"))
        output = self.read_cli(self.other, key)
        self.assertIn("другой рабочей копии", output)
        self.assertIn(f"show {key} --at 3", output)
        self.assertIn("ES modules", output)
        self.assertNotIn(STEP, output)
        self.assertIn(STEP, self.read_cli(self.main, key))

    def test_changed_head_even_with_an_explicit_matching_version(self):
        writer, reader = self.linked()
        ws = writer.scope
        key, saved = self.save(writer)
        for view, path, moved in ((writer, self.main, False), (reader, self.other, True)):
            with self.subTest(moved=moved):
                git(path, "commit", "-qm", "Another revision", "--allow-empty")
                card = view.brief(key, ws, conditions="local", version=saved["version"])
                self.assertEqual(card["task"]["checkpoint_origin"],
                                 dict(saved["checkpoint_origin"], checkout_changed=moved, head_changed=True))
                reasons = [w.get("reason") for w in card["warnings"]]
                self.assertIn("head_changed", reasons)
                self.assertEqual("checkout_changed" in reasons, moved)
                self.assertNotIn(STEP, canonical(card))
                self.assertEqual(card["decisions"][0]["action"], "use")
                live = view.brief(key, ws, conditions="local")
                self.assertFalse(live["decisions"])
                self.assertIn("version_different", canonical(live["warnings"]))
                self.assertIn("HEAD отличается", cli.render(live))

    def test_small_cards_keep_reader_binding_without_a_stale_step(self):
        writer, reader = self.linked()
        key, _ = self.save(writer)
        ws = writer.scope
        full = reader.brief(key, ws, conditions="local")
        for limit in (1024, 1152, 1280, 1536):
            with self.subTest(limit=limit):
                card = reader.brief(key, ws, conditions="local", max_bytes=limit)
                self.assertLessEqual(len(canonical(card).encode()), limit)
                self.assertEqual(card["snapshot"], full["snapshot"])
                self.assertEqual(card["scope"], full["scope"])
                for field in ("checkout_id", "project_id", "head"):
                    self.assertEqual(card["origin"][field], full["origin"][field])
                self.assertTrue(card["task"]["checkpoint_origin"]["checkout_changed"])
                self.assertFalse(card["task"]["checkpoint_origin"]["head_changed"])
                self.assertEqual(card["proposed"], {"handoff": {"task_id": key, "revision": 3}})
                self.assertEqual(len(card["warnings"]) + card["omitted"]["warnings"], 1)
                self.assertIn("другой рабочей копии", cli.render(card))
        conditions = "integration-eu-west"
        key, _ = self.save(writer, conditions=conditions)
        limited = reader.brief(key, ws, conditions=conditions, max_bytes=1024)
        self.assertLessEqual(len(canonical(limited).encode()), 1024)
        self.assertEqual(limited["omitted"]["warnings"], 1)
        self.assertEqual(limited["proposed"], {"handoff": {"task_id": key, "revision": 3}})
        self.assertIn("другой рабочей копии", cli.render(limited))

    def test_unknown_head_has_no_invented_comparison(self):
        marker = self.main / ".git"
        marker.mkdir()
        head = marker / "HEAD"
        head.write_text("ref: refs/heads/missing", encoding="ascii")
        writer = self.open(self.main)
        key, _ = self.save(writer, version="v1")
        for value in ("ref: refs/heads/missing", "a" * 40):
            head.write_text(value, encoding="ascii")
            card = writer.brief(key, writer.scope, conditions="local", version="v1")
            origin = card["task"]["checkpoint_origin"]
            self.assertFalse(origin["checkout_changed"])
            self.assertIsNone(origin["head_changed"])
            self.assertEqual(card["decisions"][0]["action"], "use")
            self.assertNotIn(STEP, canonical(card))
            self.assertIn("Сравнить HEAD", cli.render(card))

    def test_plain_folder_and_legacy_save_have_no_checkpoint_coordinates(self):
        folder = self.open(self.main)
        key, _ = self.save(folder, version="v1")
        card = folder.brief(key, folder.scope, conditions="local")
        self.assertNotIn("checkpoint_origin", card["task"])
        self.assertEqual(card["proposed"]["next_step"], STEP)
        writer, reader = self.linked()
        old_client = Store(writer.path, scope=writer.scope)
        key, _ = self.save(old_client, version=writer.project.revision)
        card = reader.brief(key, writer.scope, conditions="local")
        self.assertNotIn("checkpoint_origin", card["task"])
        self.assertEqual(card["decisions"][0]["action"], "use")
        self.assertFalse(card["warnings"])
