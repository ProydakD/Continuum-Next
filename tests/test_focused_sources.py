"""Фокус задаёт порядок. У пути и символа остаются собственные основания."""
import tempfile
import unittest
from pathlib import Path

from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from test_261_search import TARGET, observation


SOURCE = "jobs/rollup.ts"


class FocusedSources(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        folder = root / "example"
        folder.mkdir()
        (folder / "package.json").write_bytes(b"{}")
        self.store = ProjectStore(resolve_project(folder, root / "profile"), actor="qa", strict=True)
        self.ws = self.store.scope

    def cards(self, task, query, *, conditions="prod", require_match=True):
        args = dict(query=query, task_id=task, workspace=self.ws, conditions=conditions, version=TARGET["version"],
                    for_use=True, require_origin=True, require_match=require_match, semantic=True)
        context = self.store.context(**args)
        self.assertEqual(context, self.store.context(full_scan=True, **args))
        found = context["matches"]
        if task:
            self.assertEqual((found[0]["task_id"], found[0]["relation"]), (task, "focus"))
        return found

    def note(self, title, source=SOURCE):
        return self.store.remember(title, "Daily total", observation="Rows: 100", source=source,
                                   conditions="prod", version="trace1", project_version=TARGET["version"])

    def test_exact_method_cannot_borrow_a_focused_neighbors_claim(self):
        task = self.note("Report.commit$()")["task_id"]
        for query in ("Report.commit()", "Report.commit", "Other.commit$()", "Report.Commit$()"):
            with self.subTest(query=query):
                card, = self.cards(task, query)
                self.assertEqual(card["claims"][0]["action"], "recheck")
                self.assertNotIn("Daily total", canonical(card))
                self.assertNotIn("Rows: 100", canonical(card))
        for query in ("Report.commit$()", None):
            self.assertEqual(self.cards(task, query)[0]["claims"][0]["action"], "use")

    def test_focus_keeps_the_requested_path_and_environment_on_one_measurement(self):
        task = self.store.create_task("Import", "Jobs", "Check", self.ws, version=TARGET["version"])["id"]
        self.store.claim_task(task, self.ws, expected_revision=1)
        self.store.checkpoint_task(task, "Check", "Report", self.ws, expected_revision=2, entries=[
            dict(kind="claim", id="result", text="Prepared"),
            observation(SOURCE, "stage"), observation("backups/rollup.ts", key="other")])
        for focus in (task, None):
            for query in (SOURCE, "unknown/rollup.ts"):
                with self.subTest(focus=focus, query=query):
                    matches = self.cards(focus, query, require_match=False)
                    self.assertTrue(matches)
                    self.assertEqual(matches[0]["claims"][0]["action"], "recheck")
                    self.assertNotIn("Prepared", canonical(matches))
        for path, env, key in ((SOURCE, "stage", "main"), ("backups/rollup.ts", "prod", "other")):
            row, = self.cards(task, path, conditions=env)[0]["claims"]
            self.assertEqual(row["action"], "use")
            self.assertEqual([obs["id"] for obs in row["evidence"] if obs["active"]], [key])

    def test_unmeasured_focus_cannot_supply_a_path_or_method_to_a_related_note(self):
        other = self.note("Report.apply()")["task_id"]
        task = self.store.create_task("Review", "Import", "Check", self.ws, related=[other])["id"]
        for query in ("Report.apply_()", "missing/rollup.ts"):
            focus, linked = self.cards(task, query)
            self.assertEqual((linked["relation"], linked["task_id"]), ("linked", other))
            self.assertEqual(linked["claims"][0]["action"], "recheck")
            self.assertNotIn("Rows: 100", canonical([focus, linked]))
        self.assertEqual(self.cards(task, SOURCE)[1]["claims"][0]["action"], "use")

    def test_renamed_note_has_its_own_address_and_measurement(self):
        for title, action in (("Итог", "use"), ("TotalCount$", "recheck")):
            with self.subTest(title=title):
                old = self.note("TotalCount", "former/" + title)
                task = old["task_id"]
                updated = self.store.correct_note(task, expected_revision=old["revision"], reason="Исправление",
                                                  title=title, text="Fixed", observation="Rows: 102",
                                                  source="latest/" + title, conditions="prod", version="trace2",
                                                  project_version=TARGET["version"])
                for query, expected in (("TotalCount", action), ("TotalCount()", "recheck"),
                                        ("former/" + title, "recheck"), ("latest/" + title, "use")):
                    previous, current = self.cards(task, query)[:2]
                    self.assertEqual(previous["claims"][0]["action"], "exclude")
                    self.assertEqual(current["task_id"], updated["task_id"])
                    self.assertEqual(current["claims"][0]["action"], expected)
                    if expected != "use":
                        self.assertNotIn("Rows: 102", canonical(current))
