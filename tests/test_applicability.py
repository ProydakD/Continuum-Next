"""Контрпримеры к независимой проверке отдельных источников."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from continuum_next import ConflictError, Store
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from continuum_next.selection import select_claims
from continuum_next.suggestions import save_suggestions, suggest


def proof(key, claim, conditions, **fields):
    return dict(kind="evidence", id=key, source=key, claim=claim, stance="supports",
                text="measured", version="source-" + key, conditions=conditions, **fields)


def chain():
    return [dict(kind="claim", id="A", text="calibrated"), proof("a", "A", "staging"),
            dict(kind="claim", id="B", text="latency within SLA", requires=["A"]),
            proof("b", "B", "prod")]


RULE = dict(key="latency", text="within SLA", kind="business", scope="client", reason="measurement",
            source="b", version="source-b", conditions="prod", expected_revision=0)


class Applicability(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.store = Store(self.root / "state.db", actor="writer")
        self.key = self.store.create_task("SLA", "test", "measure", version="v1")["id"]
        self.store.claim_task(self.key, expected_revision=1)

    def read(self, **kw):
        args = dict(task_id=self.key, for_use=True, **kw)
        result = self.store.context(**args)
        self.assertEqual(result, self.store.context(full_scan=True, **args))
        return next(c for c in result["matches"][0]["claims"] if c["id"] == "B")

    def test_select_refuses_first_and_last_fragments(self):
        self.store.checkpoint_task(self.key, "more", "paired", expected_revision=2, entries=chain())
        packet = self.store.handoff(self.key)
        complete = dict(packet, totals={"claims": 2, "evidence": 2}, next_offset=None)
        self.assertEqual(select_claims(complete, ["B"]), select_claims(packet, ["B"]))
        for partial in (dict(complete, next_offset=2, evidence=[]),
                        dict(complete, claims=packet["claims"][1:])):
            with self.assertRaisesRegex(ValueError, "complete handoff"):
                select_claims(partial, ["B"])

    def test_local_reason_and_suggested_check_point_to_the_same_claim(self):
        entries = chain()
        entries[0]["test"] = "calibrate"
        entries[1]["project_version"] = "v2"
        entries[2]["test"] = "measure"
        self.store.checkpoint_task(self.key, "more", "paired", expected_revision=2, entries=entries)
        selection = self.store.select(self.key, ["B"], conditions="staging", version="v1")
        item, = selection["excluded"]
        self.assertEqual(item["reason"], "conditions_different")
        self.assertEqual(item["example_path"], ["B"])
        self.assertEqual(item["suggested_check"], "measure")
        self.assertEqual(item["blocked_by"], ["A"])
        same = self.read(conditions="staging", version="v1")
        self.assertEqual(same["example_path"], item["example_path"])
        self.assertIn("prerequisite", same["reasons"])
        other = self.store.select(self.key, ["B"], conditions="prod", version="v1")["excluded"][0]
        self.assertEqual((other["example_path"], other["suggested_check"]), (["B", "A"], "calibrate"))

    def test_select_names_the_projected_blocker(self):
        entries = chain()
        entries[0]["test"] = "calibrate"
        entries[2]["test"] = "time-request"
        self.store.checkpoint_task(self.key, "more", "paired", expected_revision=2, entries=entries)
        packet = self.store.handoff(self.key)
        row = select_claims(packet, ["B"], conditions="prod")["excluded"][0]
        self.assertEqual(row["example_path"], ["B", "A"])
        self.assertEqual(row["suggested_check"], "calibrate")
        self.assertEqual(row["blocked_by"], ["A"])
        staging = select_claims(packet, ["B"], conditions="staging")["excluded"][0]
        self.assertEqual(staging["suggested_check"], "time-request")
        self.assertEqual(staging["blocked_by"], [])

    def test_strict_atomic_then_add_and_withdraw_independent_support(self):
        before = self.store.audit()
        finish = dict(task_id=self.key, result="OK", expected_revision=2, conclusions=["B"], entries=chain())
        with self.assertRaisesRegex(ConflictError, "B -> A"):
            self.store.finish_task(**finish, strict=True)
        self.assertEqual(before, self.store.audit())
        self.store.finish_task(**finish)
        for filters in ({}, {"conditions": "prod"}, {"conditions": "staging"}):
            self.assertEqual(self.read(**filters)["action"], "recheck")
        self.assertEqual(self.read()["example_path"], ["B", "A"])
        self.assertNotIn("text", self.read())
        self.assertFalse(select_claims(self.store.handoff(self.key), ["B"])["included"])
        self.store.reopen_task(self.key, "recheck", "measure", expected_revision=3)
        self.store.claim_task(self.key, expected_revision=4)
        self.store.checkpoint_task(self.key, "measure", "OK", expected_revision=5, release=False,
                                   entries=[proof("cal", "A", "prod")])
        self.assertEqual(self.read(strict=True, conditions="prod")["action"], "use")
        self.assertEqual(self.read(strict=True, conditions="staging")["action"], "recheck")
        self.assertEqual(self.read(strict=True)["action"], "use")
        self.store.checkpoint_task(self.key, "measure", "withdraw", expected_revision=6,
                                   entries=[dict(kind="withdraw", target="cal", reason="bad sample")])
        self.assertEqual(self.read()["action"], "recheck")
        self.assertEqual(self.store.handoff(self.key, revision=3)["task"]["status"], "done")

    def test_versions_paired_with_conditions_not_source_identities(self):
        entries = chain() + [proof("a2", "A", "prod", project_version="v2"),
                             proof("b2", "B", "staging", project_version="v2")]
        self.store.checkpoint_task(self.key, "more", "paired", expected_revision=2, entries=entries, release=False)
        unfiltered = self.store.context("SLA", for_use=True)["matches"][0]["claims"]
        self.assertFalse(unfiltered[-1]["usable"])
        self.assertFalse(self.read(version="v2")["usable"])
        strict = Store(self.store.path, actor="writer", strict=True)
        with self.assertRaises(ConflictError):
            strict.finish_task(self.key, "wrong", expected_revision=3, conclusions=["B"], strict=False)
        strict.finish_task(self.key, "OK", expected_revision=3, conclusions=["B"], conditions="prod",
                           entries=[proof("new", "A", "prod")])
        self.assertTrue(self.read(strict=True)["usable"])

    def test_rule_cannot_hide_unknown_or_mismatched_environment(self):
        entries = chain()
        del entries[1]["conditions"]
        self.store.checkpoint_task(self.key, "more", "unknown", expected_revision=2, entries=entries)
        self.assertFalse(self.read()["usable"])
        before = self.store.audit()
        options = dict(**RULE, origin_task=self.key, origin_evidence="b")
        with self.assertRaises(ConflictError):
            self.store.publish_rule(**options, strict=True)
        self.assertEqual(before, self.store.audit())
        rule = self.store.publish_rule(**options)
        self.assertTrue(rule["current"])
        self.assertFalse(rule["usable"])
        self.assertFalse(self.store.context(task_id=rule["id"])["matches"][0]["rule"]["usable"])

    def test_selective_publication_evaluates_final_group(self):
        self.store.checkpoint_task(self.key, "more", "start", expected_revision=2, entries=chain()[:-1],
                                   release=False)
        signals = [dict(source="report", version="1", conditions="prod", check="latency",
                        claim="B", output="1 passed in 1s")]
        plan = suggest(self.store, self.key, signals)
        before = self.store.audit()
        with self.assertRaisesRegex(ConflictError, "B -> A"):
            save_suggestions(self.store, self.key, signals, expected_revision=3, result="check", next_step="next",
                             accept=plan["digest"], groups=[plan["groups"][0]["id"]], strict=True)
        self.assertEqual(before, self.store.audit())

    def test_strict_binding_no_watch(self):
        home = self.root / "home"
        project = resolve_project(self.root, home)
        bindings = home / "bindings"
        bindings.mkdir(parents=True)
        (bindings / (project.identity + ".json")).write_text('{"schema":1,"strict":true}', encoding="utf8")
        store = ProjectStore(resolve_project(self.root, home))
        args = dict(title="latency", text="OK", observation="measured", source="meter",
                    conditions="prod", version="meter-1")
        before = store.audit(project.workspace)
        with self.assertRaisesRegex(ConflictError, "version_unknown"):
            store.remember(**args)
        with self.assertRaisesRegex(ConflictError, "version_unknown"):
            store.publish_rule(**RULE, workspace=project.workspace)
        self.assertEqual(before, store.audit(project.workspace))
        store.remember("unconfirmed", "draft")
        store.remember(**args, project_version="v1")
        self.assertEqual(store.recall("latency", version="v1")["current"]["matches"][0]["claims"][0]["action"], "use")
        self.assertFalse(store.recall("latency", version="v2")["current"]["matches"][0]["claims"][0]["usable"])

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_explicit_complete_basis_follows_content_not_readme(self):
        repo, home = self.root / "git", self.root / "home"
        repo.mkdir()

        def git(*args):
            subprocess.run(["git", "-c", "user.name=local", "-c", "user.email=local@example.test",
                            "-c", "commit.gpgsign=false", *args], cwd=repo, check=True, capture_output=True)

        git("init", "-q")
        source = repo / "schema"
        source.write_bytes(b"integer")
        git("add", "schema")
        git("commit", "-qm", "schema")
        project = resolve_project(repo, home)
        manifest = json.dumps(dict(workspace=project.workspace, sources=[
            dict(source="schema", conditions="prod", kind="file", path="schema")])).encode()
        bindings = home / "bindings"
        bindings.mkdir(parents=True)
        (bindings / (project.identity + ".watch.json")).write_bytes(manifest)
        (bindings / (project.identity + ".json")).write_text(json.dumps(dict(
            schema=1, watch_sha256=sha256(manifest).hexdigest())), encoding="utf8")
        store = ProjectStore(resolve_project(repo, home))
        digest = sha256(source.read_bytes()).hexdigest()
        note = dict(text="quantity", observation="measured", source="schema", conditions="prod", sha256_hex=digest)
        store.remember(title="complete", complete_basis=True, strict=True, **note)
        store.remember(title="partial", **note)
        saved = store.remember("opaque", "answer", observation="measured", source="other", conditions="prod",
                               version="f" * 40, project_version=project.revision, strict=True)
        self.assertTrue(store.context(workspace=project.workspace, task_id=saved["task_id"],
                                      for_use=True, strict=True)["matches"][0]["claims"][0]["usable"])
        opts = dict(RULE, workspace=project.workspace, version=None, sha256=digest, source="schema")
        store.publish_rule(**opts, complete_basis=True, strict=True)
        store.publish_rule(**dict(opts, key="unknown"))
        store.publish_rule(**dict(opts, key="pinned"), project_version=project.revision)

        def states():
            return {r["key"]: (r["current"], r["usable"]) for r in store.project_rules(project.workspace)["rules"]}

        self.assertEqual(states(), {"latency": (True, True), "unknown": (True, False), "pinned": (True, True)})
        (repo / "README").write_bytes(b"docs")
        git("add", "README")
        git("commit", "-qm", "docs")
        self.assertEqual(states(), {"latency": (True, True), "unknown": (True, False), "pinned": (True, False)})
        self.assertTrue(store.recall("latency")["current"]["matches"][0]["rule"]["usable"])
        self.assertEqual(sorted(c["claims"][0]["action"] for c in store.recall("quantity")["current"]["matches"]),
                         ["recheck", "use"])
        source.write_bytes(b"string")
        self.assertEqual(states()["latency"], (False, False))
        self.assertEqual(store.recall("latency")["current"]["matches"][0]["claims"][0]["action"], "recheck")
        source.unlink()
        self.assertFalse(states()["latency"][1])
