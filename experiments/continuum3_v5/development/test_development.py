"""Новые сессии, ограничения, закрытая оценка только после сдачи каждой ветви."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..transport.queue import Queue
from .experiment import advance, grade, plan, read, save
from .history import digest, events, projection, retrieve
from .session import perform, safe_task
from .. import memory, sql


def example():
    return dict(case="open", family="shop", split="dev", requirement="Adjust invoice field rounding",
                files={"a.js": "const foo = true;", "a.test.js": "check();"}, editable=["a.js"],
                history=[dict(at=f"2020-03-0{i+1}", text=s, evidence=digest(s))
                         for i, s in enumerate(("Added invoice field.", "Updated layout."))])


class Visible:
    @staticmethod
    def validate(case, patch):
        if set(patch) - {"a.js"}:
            raise ValueError("outside")

    @staticmethod
    def visible(case, patch):
        return dict(ok=True, reason="ok", patch_sha256=digest(patch), stdout="ok", stderr="", exit_code=0)

    @staticmethod
    def grade(case, patch, sha):
        return dict(ok=patch == {"a.js": "const foo = false;"}, reason="mock", patch_sha256=sha)


class Development(unittest.TestCase):
    def test_isolated_scope_context_revocation_and_no_transfer(self):
        task = example()
        rows = list(events(task))
        foreign = dict(rows[0], id="foreign", scope="other")
        stale = dict(rows[0], id="stale", version="older")
        retract = dict(op="withdraw", id="drop", target=rows[0]["id"], reason="retracted")
        extras = [foreign, stale]
        with TemporaryDirectory() as work:
            for method, cls in (("FULL", memory.Journal), ("SQL", sql.Journal)):
                for index, permutation in enumerate((extras, extras[::-1])):
                    db = Path(work) / f"{method}{index}"
                    with cls(db) as book:
                        for change in rows + permutation + [retract]:
                            book.apply(change)
                    with cls(db) as book:
                        visible, _ = retrieve(book, "shop", rows[0]["version"], method, task["requirement"])
                    self.assertEqual(visible, task["history"][1:])
                visible, _ = projection(dict(task, history=[]), method, Path(work) / (method + "empty"))
                self.assertEqual(visible, [])
            self.assertEqual(projection(task, "LOCAL", Path(work) / "local")[0], [])

    def test_same_context_and_first_difference(self):
        task = example()
        with TemporaryDirectory() as work:
            full = projection(task, "FULL", Path(work) / "full")[0]
            indexed = projection(task, "SQL", Path(work) / "sql")[0]
            self.assertEqual(full, indexed[::-1])
            only = dict(task, history=task["history"][:1])
            self.assertEqual(projection(only, "FULL", Path(work) / "one")[0],
                             projection(only, "SQL", Path(work) / "same")[0])

    def test_paths_and_atomic_edit(self):
        task = example()
        safe_task(task)
        with self.assertRaises(ValueError):
            safe_task(dict(task, files={**task["files"], "../outside": ""}))
        with self.assertRaises(ValueError):
            safe_task(dict(task, requirement="mail someone@example.test"))
        for path in ("a.test.js", "../a.js"):
            self.assertEqual(perform(task, {}, "replace_text", {"path": path}, Visible)[2], "denied")
        self.assertEqual(perform(task, {}, "replace_text",
                                 dict(path="a.js", before="o", after="x"), Visible)[2], "unmatched")
        patched, _, action = perform(task, {}, "replace_text",
                                     dict(path="a.js", before="true", after="false"), Visible)
        self.assertEqual(action, "edit")
        self.assertEqual(perform(task, patched, "run_visible_tests", {}, Visible)[2], "test")
        self.assertEqual(perform(task, patched, "submit_patch", {}, Visible)[1]["sha256"], digest(patched))

    def test_offline_lifecycle(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "run"
            path = root / "private/tasks/open/task.json"
            task = example()
            save(path, task)
            from .experiment import sha
            panel = dict(stage="dev", series="fixture-dev", cases=[dict(
                case="open", family="shop", split="dev", task_sha256=sha(path))])
            self.assertEqual(plan(out, panel, root, 21)["assignments"], 10)
            db = out / "journal.db"
            with Queue(db, create=True) as q:
                q.prepare(read(out / "plan.json"))
            with self.assertRaises(FileNotFoundError):
                grade(out, db, Visible)
            for verb, args in [("replace_text", dict(path="a.js", before="true", after="false")),
                               ("run_visible_tests", {}), ("submit_patch", {})]:
                def fixture(payload, dispatch):
                    body = json.loads(payload)
                    reply = dict(id="fixture_" + digest(dispatch), model=body["model"], status="completed",
                                 service_tier="default", reasoning=dict(effort="xhigh"),
                                 output=[dict(type="function_call", call_id="call_" + digest(dispatch),
                                              name=verb, arguments=json.dumps(args))])
                    return 200, json.dumps(reply).encode(), "test", {}

                with Queue(db) as q:
                    q.run(fixture, workers=2)
                result = advance(out, db, Visible)
                self.assertEqual(result["state"]["submit" if verb == "submit_patch" else "added"], 10)
                self.assertEqual(advance(out, db, Visible)["state"]["added"], 0)
            self.assertEqual(grade(out, db, Visible), {"assigned": 10, "accepted": 10})
            with Queue(db) as q:
                self.assertEqual(q.status()["unique_receipts"], 30)
