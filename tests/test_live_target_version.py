"""Одна цель у поисковой карточки, совместного выбора и живого дочитывания."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store
from continuum_next.compact_sources import expand_context
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from continuum_next.watch import Watch


SOURCE = "reports/dispatch.csv"
QUOTE = "Проверено 37 отправлений"


class LiveTargetVersion(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.app = self.root / "app"
        self.app.mkdir()

    def project(self):
        project = resolve_project(self.app, self.root / "home")
        return ProjectStore(project, actor="tester", strict=True)

    def record(self, store, version="v1", measured="v2", *, basis=None):
        ws = store.scope or "lab"
        task = store.create_task("Dispatch", "Count", "Inspect", ws, version=version)["id"]
        store.claim_task(task, ws, expected_revision=1)
        claim = dict(kind="claim", id="ready", text="Отчёт готов")
        reading = dict(kind="evidence", id="count", claim="ready", source=SOURCE, version="r1",
                       conditions="prod", stance="supports", text=QUOTE)
        if measured is not None:
            reading["project_version"] = measured
        entries = []
        if basis:
            claim["requires"] = ["schema"]
            entries = [
                dict(kind="claim", id="schema", text="Схема проверена", complete_basis=True),
                dict(kind="evidence", id="fields", claim="schema", source=basis.name, text="3 поля",
                     stance="supports", conditions="prod", sha256=sha256(basis.read_bytes()).hexdigest()),
            ]
        store.checkpoint_task(task, "Inspect", "Counted", ws, expected_revision=2, entries=entries + [claim, reading])
        return task

    def check_reads(self, store, task, *, version=None, target=None, denied=None, query=SOURCE):
        ws = store.scope or "lab"
        opts = dict(conditions="prod", strict=True, require_origin=True, version=version)
        before = store.audit(ws)
        selected = store.select(task, ["ready"], ws, joint=True, page="first", **opts)
        self.assertEqual(selected["joint"]["usable"], denied is None)
        if denied:
            self.assertEqual(selected["excluded"][0]["reason"], denied)
            self.assertNotIn(QUOTE, canonical(selected))
        else:
            self.assertEqual(selected["joint"]["target"], dict(conditions="prod", version=target))
            self.assertEqual(selected["included"][0]["evidence"][0]["text"], QUOTE)

        methods = ("context", "recall") if isinstance(store, ProjectStore) else ("context",)
        for method in methods:
            for mode in ("full", "refs"):
                with self.subTest(method=method, mode=mode, version=version, query=query):
                    if method == "context":
                        result = store.context(query, ws, for_use=True, evidence_mode=mode, **opts)
                    else:
                        result = store.recall(query, include_archive=False, evidence_mode=mode, **opts)["current"]
                    card, = expand_context(result)["matches"]
                    self.assertEqual(card["task_id"], task)
                    claim = next(row for row in card["claims"] if row["id"] == "ready")
                    obs, = claim["evidence"]
                    pin = dict(revision=card["revision"], head=card["head"], live=True,
                               evidence_ids=[obs["id"]], claim_ids=[claim["id"]], **opts)
                    if "watch" in result:
                        pin["watch_digest"] = result["watch"]["digest"]
                    if denied:
                        with self.assertRaisesRegex(ValueError, "evidence is unavailable"):
                            store.handoff(task, ws, **pin)
                        self.assertEqual(claim["action"], "recheck")
                        self.assertIn(denied, claim["reasons"])
                        self.assertFalse(obs["active"])
                        self.assertNotIn("text_omitted", obs)
                        self.assertNotIn(QUOTE, canonical(result))
                    else:
                        reply = store.handoff(task, ws, **pin)
                        self.assertEqual(reply["evidence"], [dict(id="count", claim="ready", text=QUOTE)])
                        self.assertEqual(claim["action"], "use")
                        self.assertTrue(obs["active"])
                        self.assertEqual(obs.get("text_omitted", False), mode == "refs")
                        self.assertEqual(obs.get("text"), QUOTE if mode == "full" else None)
        self.assertEqual(store.audit(ws), before)

    def test_folder_defaults_to_task_version_for_source_and_id(self):
        store = self.project()
        self.assertEqual(store.project.location.kind, "folder")
        task = self.record(store)
        for query in (SOURCE, task):
            self.check_reads(store, task, query=query, denied="version_different")

    def test_explicit_version_and_historical_quotes(self):
        store = self.project()
        task = self.record(store)
        self.check_reads(store, task, version="v1", denied="version_different")
        self.check_reads(store, task, version="v2", target="v2")
        history = store.context(SOURCE, store.scope, for_use=False)
        card, = history["matches"]
        self.assertEqual(card["claims"][0]["evidence"][0]["text"], QUOTE)
        reply = store.handoff(task, store.scope, revision=card["revision"], live=False, evidence_ids=["count"])
        self.assertEqual(reply["evidence"][0]["text"], QUOTE)

    def test_each_task_has_its_own_target_before_ranking(self):
        store = Store(self.root / "dispatch.db", actor="tester")
        first = self.record(store, "v1", "v1")
        second = self.record(store, "v2", "v2")
        mismatched = self.record(store, "v1", "v2")
        opts = dict(conditions="prod", strict=True, for_use=True, explain=True)
        result = store.context(SOURCE, **opts)
        self.assertEqual(result, store.context(SOURCE, full_scan=True, **opts))
        cards = result["matches"]
        self.assertEqual({row["task_id"]: row["claims"][0]["action"] for row in cards},
                         {first: "use", second: "use", mismatched: "recheck"})
        self.assertEqual(cards[-1]["explanation"]["reason"], "version_different")
        best, = store.context(SOURCE, limit=1, **opts)["matches"]
        self.assertIn(best["task_id"], {first, second})

    def test_legacy_task_without_version_needs_a_known_project_measurement(self):
        store = Store(self.root / "legacy.db", actor="tester")
        known = self.record(store, None, "v2")
        self.check_reads(store, known, target="v2")
        unknown = self.record(store, None, None)
        self.check_reads(store, unknown, query=unknown, denied="version_unknown")

    def test_git_head_overrides_task_but_not_explicit_version(self):
        git = self.app / ".git"
        git.mkdir()
        head = "b" * 40
        (git / "HEAD").write_text(head, encoding="ascii")
        store = self.project()
        task = self.record(store, measured=head)
        self.check_reads(store, task, target=head)
        self.check_reads(store, task, version="v1", denied="version_different")

    def test_unborn_head_does_not_authorize_matching_task_and_measurement(self):
        git = self.app / ".git"
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
        store = self.project()
        task = self.record(store, measured="v1")
        self.check_reads(store, task, denied="version_unknown")
        self.check_reads(store, task, version="v1", target="v1")

    def test_complete_watched_basis_shares_the_implicit_target_with_its_child(self):
        store = Store(self.root / "watched.db", actor="tester")
        schema = self.root / "columns.csv"
        schema.write_bytes(b"id,weight,city")
        source = dict(kind="file", path=schema.name, source=schema.name, conditions="prod")
        store.watch = Watch.preview(self.root, dict(workspace="lab", sources=[source]))
        task = self.record(store, measured="v1", basis=schema)
        self.check_reads(store, task, target="v1")
