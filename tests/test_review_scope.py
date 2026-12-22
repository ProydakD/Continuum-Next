"""Пересмотр источника в общем журнале двух рабочих копий."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from test_global_memory import git, bind


class WorktreeReview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / "profile"
        self.main, self.exp = root / "main", root / "experiment"
        self.main.mkdir()
        git(self.main, "init", "-b", "main")
        self.original = b'{"quantity":"integer"}'
        self.changed = b'{"quantity":"string"}'
        (self.main / "schema.json").write_bytes(self.original)
        git(self.main, "add", ".")
        git(self.main, "commit", "-m", "schema")
        git(self.main, "worktree", "add", "-b", "experiment", str(self.exp))
        project = resolve_project(self.main, self.home)
        self.ws = project.workspace
        sources = [dict(kind="file", source="api", conditions="local", path="schema.json")]
        manifest = json.dumps(dict(workspace=self.ws, sources=sources)).encode()
        bind(self.home, project.identity, watch_sha256=sha256(manifest).hexdigest()).with_suffix(
            ".watch.json").write_bytes(manifest)
        store = self.open(self.main)
        digest = sha256(self.original).hexdigest()
        self.note = store.remember("Quantity", "Use integer", source="api", conditions="local",
                                   observation="schema quantity", sha256_hex=digest)["task_id"]
        self.control = store.remember("Control", "No change", source="other", conditions="local",
                                      observation="independent", sha256_hex=digest)["task_id"]
        self.task = store.create_task("Export", "schema", "test", self.ws)["id"]
        store.claim_task(self.task, self.ws, expected_revision=1)
        store.finish_task(self.task, "Ready", self.ws, expected_revision=2, conclusions=["b"], entries=[
            dict(kind="claim", id="a", text="Numeric"),
            dict(kind="evidence", id="x", claim="a", text="Schema", stance="supports",
                 source="api", conditions="local", sha256=digest),
            dict(kind="claim", id="b", text="Export as number", requires=["a"]),
            dict(kind="evidence", id="y", claim="b", text="Output", stance="supports",
                 source="export", conditions="local", version="v1")])
        self.rule = store.publish_rule("numeric", "Integer", self.ws, kind="business", scope="orders",
                                       reason="schema", source="api", conditions="local",
                                       sha256=digest, expected_revision=0)
        (self.exp / "schema.json").write_bytes(self.changed)

    def open(self, root, **kwargs):
        return ProjectStore(resolve_project(root, self.home), **kwargs)

    def action(self, store, key):
        return store.context(workspace=self.ws, task_id=key, for_use=True)["matches"][0]["claims"][-1]["action"]

    def state(self, root):
        store = self.open(root)
        return (self.action(store, self.note), self.action(store, self.task),
                store.project_rules(self.ws)["rules"][0]["current"], self.action(store, self.control))

    def test_isolate(self):
        store = self.open(self.exp)
        preview = store.scan(self.ws)
        self.assertEqual(preview["affected_tasks"], 3)
        self.assertEqual(self.state(self.exp), ("recheck", "recheck", False, "use"))
        self.assertEqual(self.state(self.main), ("use", "use", True, "use"))
        store.scan(self.ws, confirm=preview["digest"])
        self.assertEqual(self.state(self.exp), ("recheck", "recheck", False, "use"))
        self.assertEqual(self.state(self.main), ("use", "use", True, "use"))
