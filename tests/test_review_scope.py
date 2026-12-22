"""Пересмотр источника в общем журнале двух рабочих копий."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from concurrent.futures import ThreadPoolExecutor

from continuum_next import ConflictError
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

    def test_global_confirmation_is_independent_and_idempotent(self):
        exp = self.open(self.exp)
        local = exp.scan(self.ws)
        shared = self.open(self.exp, review_scope="project")
        with self.assertRaises(ConflictError):
            shared.scan(self.ws, confirm=local["digest"])
        exp.scan(self.ws, confirm=local["digest"])
        self.assertEqual(exp.scan(self.ws, confirm=local["digest"])["status"], "repeated")
        plan = shared.scan(self.ws)
        self.assertEqual(plan["affected_tasks"], 3)
        with ThreadPoolExecutor(2) as pool:
            states = list(pool.map(lambda _: shared.scan(self.ws, confirm=plan["digest"])["status"], range(2)))
        self.assertCountEqual(states, ["applied", "repeated"])
        self.assertEqual(self.state(self.main), ("recheck", "recheck", False, "use"))
        self.assertEqual(self.open(self.main).handoff(self.note, self.ws, revision=3)["claims"][0]["state"],
                         "supported")
        self.assertEqual(self.open(self.main).audit(self.ws)["events"], 16)
        # Возврат старой версии в main не отменяет отзыв всего проекта.
        main = self.open(self.main)
        self.assertFalse(main.scan(self.ws).get("restorations"))
        with self.assertRaises(ConflictError):
            main.remember("after global", "old", source="api", conditions="local",
                          observation="old", sha256_hex=sha256(self.original).hexdigest())

    def test_late_publication_and_rebuild(self):
        store = self.open(self.exp)
        store.scan(self.ws, confirm=store.scan(self.ws)["digest"])
        main = self.open(self.main)
        late = main.remember("late", "integer", source="api", conditions="local", observation="schema",
                             sha256_hex=sha256(self.original).hexdigest())["task_id"]
        self.assertEqual(store.handoff(late, self.ws, revision=3)["claims"][0]["state"], "stale")
        (self.exp / "schema.json").write_bytes(self.original)
        restoration = store.scan(self.ws)
        self.assertEqual(len(restoration["restorations"]), 1)
        store.scan(self.ws, confirm=restoration["digest"])
        for reader in (main, store):
            reader.rebuild_index(self.ws)
            for view, expected in ((main, "use"), (store, "recheck")):
                args = dict(workspace=self.ws, task_id=late, for_use=True)
                self.assertEqual(view.context(**args), view.context(**args, full_scan=True))
                self.assertEqual(self.action(view, late), expected)
        fresh = store.remember("new", "integer", source="api", conditions="local",
                               observation="remeasured", sha256_hex=sha256(self.original).hexdigest())
        self.assertEqual(self.action(store, fresh["task_id"]), "use")

    def test_boundaries(self):
        change = dict(source="api", conditions="local", reason="observed",
                      sha256=sha256(self.changed).hexdigest(), workspace=self.ws)
        exp = self.open(self.exp)
        local = exp.impact(**change)
        with self.assertRaises(ConflictError):
            self.open(self.main).impact(**change, confirm=local["digest"])
        branch = self.open(self.exp, review_scope="branch:experiment")
        report = branch.impact(**change)
        git(self.exp, "switch", "--detach")
        with self.assertRaisesRegex(ValueError, "branch"):
            branch.impact(**change, confirm=report["digest"])
        git(self.exp, "switch", "experiment")
        branch.impact(**change, confirm=report["digest"])
        self.assertEqual(exp.handoff(self.note, self.ws, revision=4)["claims"][0]["state"], "stale")
        git(self.exp, "switch", "--detach")
        git(self.exp, "branch", "-D", "experiment")
        git(self.exp, "switch", "-c", "experiment")
        self.assertEqual(exp.handoff(self.note, self.ws, revision=4)["claims"][0]["state"], "supported")
        with self.assertRaises(ConflictError):
            branch.impact(**change, confirm=report["digest"])
        a, b = [self.open(self.main, review_scope="release:stable:" + c * 64) for c in "ab"]
        report = a.impact(**change)
        a.impact(**change, confirm=report["digest"])
        self.assertEqual(self.action(a, self.note), "recheck")
        self.assertEqual(self.action(b, self.note), "use")
        self.assertEqual(self.action(self.open(self.main), self.note), "use")

    def test_isolate(self):
        store = self.open(self.exp)
        preview = store.scan(self.ws)
        self.assertEqual(preview["affected_tasks"], 3)
        self.assertEqual(self.state(self.exp), ("recheck", "recheck", False, "use"))
        self.assertEqual(self.state(self.main), ("use", "use", True, "use"))
        store.scan(self.ws, confirm=preview["digest"])
        self.assertEqual(self.state(self.exp), ("recheck", "recheck", False, "use"))
        self.assertEqual(self.state(self.main), ("use", "use", True, "use"))
