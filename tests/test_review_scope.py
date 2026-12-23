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

    def test_verification_search_uses_local_projection_after_another_worktree_rebuild(self):
        main, exp = [self.open(p, actor="tester") for p in (self.main, self.exp)]
        ws, key = self.ws, self.control
        revision = main.handoff(key, ws)["task"]["revision"]
        main.reopen_task(key, "new review", "check", ws, expected_revision=revision)
        main.claim_task(key, ws, expected_revision=revision + 1)
        main.verify_source(key, "basis", ws, expected_revision=revision + 2, conditions="local",
                           reason="localUniqueReview", sha256=sha256(self.original).hexdigest())
        for writer in (exp, main):
            writer.rebuild_index(ws)
            for view, expected in ((exp, []), (main, [key])):
                args = dict(query="localUniqueReview", workspace=ws, page="first")
                packet = view.context(**args)
                self.assertEqual(packet, view.context(**args, full_scan=True))
                self.assertEqual([m["task_id"] for m in packet["matches"]], expected)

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

    def test_project_check_does_not_clear_a_checkout_retirement(self):
        main, exp = [self.open(p, actor="review", strict=True) for p in (self.main, self.exp)]
        key, ws = self.control, self.ws
        old, new = (sha256(value).hexdigest() for value in (self.original, self.changed))

        def review(view, digest):
            change = dict(workspace=ws, source="other", conditions="local", sha256=digest, reason="change")
            plan = view.impact(**change)
            self.assertEqual(view.impact(**change, confirm=plan["digest"])["status"], "applied")
            return plan

        def publish(view, title):
            return view.remember(title, "text", source="other", conditions="local",
                                 observation="measure", sha256_hex=old)["task_id"]

        def actions(task, expected):
            self.assertEqual([self.action(view, task) for view in (main, exp)], expected)

        review(exp, new)
        actions(key, ["use", "recheck"])
        revision = main.handoff(key, ws)["task"]["revision"]
        main.reopen_task(key, "check", "verify", ws, expected_revision=revision)
        main.claim_task(key, ws, expected_revision=revision + 1)
        check = dict(conditions="local", reason="old", sha256=old)
        project = main.with_review_scope("project")
        project.verify_source(key, "basis", ws, expected_revision=revision + 2, **check)
        actions(key, ["use", "recheck"])
        # Тот же замер через пакет записей. Одна проекция не разрешает
        # применять чужую сверку до локального возврата источника.
        project.checkpoint_task(key, "verify", "checked", ws, expected_revision=revision + 3,
                                entries=[dict(kind="verification", target="basis", verdict="checked", **check)],
                                release=False)
        actions(key, ["use", "recheck"])
        late = publish(main, "published in main")
        actions(late, ["use", "recheck"])
        before = exp.audit(ws)
        with self.assertRaises(ConflictError):
            publish(exp, "blocked")
        with self.assertRaisesRegex(ConflictError, "superseded"):
            exp.verify_source(key, "basis", ws, expected_revision=revision + 4, **check)
        self.assertEqual(exp.audit(ws), before)

        self.assertEqual(len(review(exp, old)["restorations"]), 1)
        fresh = publish(exp, "after return")
        actions(fresh, ["use", "use"])
        actions(key, ["use", "recheck"])
        actions(late, ["use", "recheck"])
        # Возврат не меняет ни запись, ни смысл предшествующего события.
        prior = exp.handoff(key, ws, revision=revision + 3)
        self.assertEqual(prior["claims"][0]["state"], "stale")
        new_revision = exp.handoff(key, ws)["task"]["revision"]
        exp.verify_source(key, "basis", ws, expected_revision=new_revision, **check)
        actions(key, ["use", "use"])
        actions(late, ["use", "recheck"])

        review(project, new)
        for task in (key, late, fresh):
            actions(task, ["recheck", "recheck"])
        for view in (main, exp):
            with self.assertRaises(ConflictError):
                publish(view, "blocked everywhere")
            view.rebuild_index(ws)
            query = dict(workspace=ws, task_id=key, for_use=True)
            self.assertEqual(view.context(**query), view.context(**query, full_scan=True))
        with self.assertRaisesRegex(ConflictError, "superseded"):
            exp.verify_source(key, "basis", ws, expected_revision=exp.get_task(key, ws)["revision"], **check)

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

    def test_diff_separates_historical_checkout_from_pending_watch(self):
        main, exp = self.open(self.main), self.open(self.exp)
        task, ws = self.task, self.ws
        self.assertEqual(exp.handoff(task, ws)["claims"][0]["state"], "stale")
        self.assertEqual(exp.task_diff(task, ws, from_revision=1, to_revision=3)["claims"][0]["after"]["state"],
                         "supported")
        exp.scan(ws, confirm=exp.scan(ws)["digest"])
        historical = main.task_diff(task, ws, from_revision=3, to_revision=4)
        local = exp.task_diff(task, ws, from_revision=3, to_revision=4)
        self.assertEqual(historical["after"], local["after"])
        self.assertNotEqual(historical["review_fingerprint"], local["review_fingerprint"])
        self.assertEqual(historical["journal_actions"], {"source_reviewed": 1})
        self.assertEqual(historical["claims"], [])
        self.assertEqual(historical["evidence"], [])
        self.assertEqual([row["after"]["state"] for row in local["claims"]], ["stale", "needs_revalidation"])
        self.assertEqual([row["id"] for row in local["evidence"]], ["x"])

    def test_isolate(self):
        store = self.open(self.exp)
        preview = store.scan(self.ws)
        self.assertEqual(preview["affected_tasks"], 3)
        self.assertEqual(self.state(self.exp), ("recheck", "recheck", False, "use"))
        self.assertEqual(self.state(self.main), ("use", "use", True, "use"))
        store.scan(self.ws, confirm=preview["digest"])
        self.assertEqual(self.state(self.exp), ("recheck", "recheck", False, "use"))
        self.assertEqual(self.state(self.main), ("use", "use", True, "use"))
