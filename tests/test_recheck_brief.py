"""Совместный просмотр: область, сравнение с поочерёдным чтением, запрет утечек."""
from hashlib import sha256
from contextlib import redirect_stdout
from io import StringIO
import json
from random import Random
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store, cli
from continuum_next.brief import brief
from continuum_next.ledger import canonical
from continuum_next.recheck import _bundle, recheck_plan
import test_review_scope


class Projections(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.original = sha256(b"old").hexdigest()
        sources = []
        for name, env in (("x", "prod"), ("x", "stage"), ("y", "prod"), ("z", "prod")):
            sources.append(dict(kind="file", path=name, source=name, conditions=env))
            (self.root / name).write_bytes(b"old")
        watch = self.root / "watch.json"
        watch.write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
        self.s = Store(self.root / "journal.db", watch=watch)

    def task(self, sources="x", env="prod", *, extra=(), closed=True, test=None):
        task = self.s.create_task("hidden-value", "hidden-value", "hidden-value", version="app")["id"]
        self.s.claim_task(task, expected_revision=1)
        entries = []
        for name in sources:
            claim = dict(kind="claim", id=name, text="hidden-value")
            if test:
                claim["test"] = test
            entries.extend([claim, self.obs(name, name, env)])
        entries.extend(extra)
        if closed:
            entries.extend([dict(kind="claim", id="result", text="hidden-value", requires=list(sources)),
                            self.obs("report", "result", env)])
            self.s.finish_task(task, "hidden-value", expected_revision=2, entries=entries, conclusions=["result"])
        else:
            self.s.checkpoint_task(task, "hidden-value", "hidden-value", expected_revision=2, entries=entries)
        return task

    def obs(self, source, claim, env="prod"):
        return dict(kind="evidence", id="obs." + source, claim=claim, stance="supports",
                    conditions=env, text="hidden-value", source=source, sha256=self.original)

    def test_drift_without_task_version_does_not_erase_dependency_version_conflict(self):
        for version, count in (("v1", 1), ("v2", 2)):
            with self.subTest(version=version):
                store = Store(self.root / (version + ".db"), strict=True)
                key = store.create_task("test", "check", "read")["id"]
                store.claim_task(key, expected_revision=1)
                store.checkpoint_task(key, "read", "old", expected_revision=2, release=False, entries=[
                    dict(kind="claim", id="a", text="meter"), dict(self.obs("x", "a"), project_version="v2"),
                    dict(kind="claim", id="b", text="summary", requires=["a"]),
                    dict(self.obs("y", "b"), project_version=version)])
                store.verify_source(key, "obs.x", conditions="prod", sha256="1" * 64,
                                    expected_revision=3, reason="changed")
                plan = store.recheck_plan(max_checks=1, conditions="prod")
                self.assertEqual((plan["bundle"]["would_clear"], plan["bundle"]["manual"]), (count, 2 - count))
                self.assertEqual(plan["checks"][0]["last_count"], count)
                store.verify_source(key, "obs.x", conditions="prod", sha256=self.original,
                                    expected_revision=4, reason="restored")
                result = store.context(task_id=key, conditions="prod", for_use=True)
                self.assertEqual(sum(r["action"] == "use" for r in result["matches"][0]["claims"]), count)
                self.assertEqual(store.recheck_plan(max_checks=1)["bundle"]["manual"], 2 - count)

    def test_extra_active_parent_targets_do_not_block_the_matching_pair(self):
        cases = [
            (("v2", "prod"), ("v1", "prod"), {"conditions": "prod"}, 1),
            (("v1", "stage"), ("v1", "prod"), {"version": "v1"}, 1),
            (("v2", "stage"), ("v1", "prod"), {}, 1),
            (("v2", "stage"), ("v2", "prod"), {}, 0),
            (("v2", "stage"), ("v1", "stage"), {}, 0),
        ]
        for n, (extra, child, opts, expected) in enumerate(cases):
            with self.subTest(extra=extra, child=child):
                store = Store(self.root / f"target-{n}.db", strict=True)
                key = store.create_task("test", "check", "read")["id"]
                store.claim_task(key, expected_revision=1)
                reading = dict(self.obs("z", "b", child[1]), project_version=child[0])
                store.checkpoint_task(key, "read", "old", expected_revision=2, release=False, entries=[
                    dict(kind="claim", id="a", text="meter"), dict(self.obs("x", "a"), project_version="v1"),
                    dict(self.obs("y", "a", extra[1]), project_version=extra[0]),
                    dict(kind="claim", id="b", text="report", requires=["a"]), reading])
                store.verify_source(key, "obs.z", conditions=child[1], sha256="1" * 64,
                                    expected_revision=3, reason="changed")
                plan = store.recheck_plan(max_checks=1, **opts)
                self.assertEqual(plan["bundle"]["would_clear"], expected)
                self.assertEqual(plan["checks"][0]["last_count"], expected)
                store.checkpoint_task(key, "verify", "new", expected_revision=4,
                                      entries=[dict(reading, id="fresh", sha256="1" * 64)])
                result = store.context(task_id=key, for_use=True, **opts)
                rows = {r["id"]: r["action"] for r in result["matches"][0]["claims"]}
                self.assertEqual(rows["b"], "use" if expected else "recheck")

    def test_drift_does_not_remove_project_version_blocker(self):
        self.task(closed=False)
        for payload in (b"old", b"changed", b"old"):
            (self.root / "x").write_bytes(payload)
            check, = self.s.recheck_plan(version="next", conditions="prod")["checks"]
            self.assertEqual(check["last_count"], 0)
            self.assertIn("version_different", [g["reason"] for g in check["affected"][0]["remaining"]])

    def test_matching_stale_alternative_is_enough_for_this_version(self):
        self.task(closed=False, extra=[dict(self.obs("y", "x"), project_version="next")])
        (self.root / "y").write_bytes(b"changed")
        checks = self.s.recheck_plan(version="next", conditions="prod")["checks"]
        self.assertEqual([(c["source"], c["last_count"]) for c in checks], [("y", 1)])

    def test_complete_prerequisite_needs_authorized_watch_not_just_fresh_evidence(self):
        store = Store(self.root / "complete.db", strict=True)
        key = store.create_task("test", "check", "read", version="app")["id"]
        store.claim_task(key, expected_revision=1)
        store.checkpoint_task(key, "read", "old", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="a", text="meter", complete_basis=True), self.obs("x", "a"),
            dict(kind="claim", id="b", text="report", requires=["a"]), self.obs("y", "b")])
        opts = dict(version="app", conditions="prod")

        def blocked(view):
            plan = view.recheck_plan(max_checks=1, **opts)
            self.assertEqual((plan["bundle"]["would_clear"], plan["bundle"]["manual"]), (0, 2))
            self.assertEqual(plan["checks"], [])
            self.assertEqual([r["remaining"][0]["reason"] for r in plan["unresolved"]], ["watch_required"] * 2)

        blocked(store)
        store.verify_source(key, "obs.x", sha256=self.original, conditions="prod", expected_revision=3, reason="read")
        store.checkpoint_task(key, "again", "new", entries=[dict(self.obs("x", "a"), id="new")], expected_revision=4)
        blocked(store)
        before = store.audit()
        for src, env in (("x", "stage"), ("other", "prod")):
            manifest = self.root / "other.json"
            source = dict(kind="file", path="x", source=src, conditions=env)
            manifest.write_text(json.dumps(dict(workspace="lab", sources=[source])), encoding="utf-8")
            blocked(Store(store.path, watch=manifest, strict=True))
        view = Store(store.path, watch=self.root / "watch.json", strict=True)
        self.assertEqual(view.recheck_plan(max_checks=1, **opts)["bundle"]["total"], 0)
        self.assertEqual(view.audit(), before)
        (self.root / "x").unlink()
        pending = view.recheck_plan(max_checks=1, **opts)
        self.assertEqual(pending["bundle"]["would_clear"], 2)
        self.assertEqual([c["source"] for c in pending["checks"]], ["x"])
        self.assertEqual(pending["checks"][0]["artifact"], {})
        store.claim_task(key, expected_revision=5)
        store.checkpoint_task(key, "read", "more", expected_revision=6,
                              entries=[self.obs("outside", "a")])
        mixed = view.recheck_plan(max_checks=1, **opts)
        self.assertEqual([c["source"] for c in mixed["checks"]], ["x"])
        self.assertEqual(mixed["bundle"]["would_clear"], 2)

    def test_artifact_follows_verification_conditions_not_original_bench(self):
        store = Store(self.root / "manual.db")
        key = store.create_task("check", "meter", "read", version="app")["id"]
        store.claim_task(key, expected_revision=1)
        store.checkpoint_task(key, "read", "old", expected_revision=2, release=False, entries=[
            dict(kind="claim", id="a", text="calibrated"), self.obs("x", "a", "prod")])
        new = sha256(b"stage").hexdigest()
        store.verify_source(key, "obs.x", conditions="stage", sha256=new,
                            expected_revision=3, reason="separate bench")
        prod, = store.recheck_plan(conditions="prod")["checks"]
        stage, = store.recheck_plan(conditions="stage")["checks"]
        self.assertEqual(prod["artifact"], {})
        self.assertEqual(stage["artifact"], {"sha256": new})
        self.assertEqual(stage["observed_conditions"], "prod")
        self.assertEqual(prod["previous"], stage["previous"])

    def test_budget_handles_manual_groups_and_minimizes_redundant_steps(self):
        self.task()
        self.task(extra=[self.obs("y", "x")])
        self.task(closed=False, extra=[dict(self.obs("counter", "x"), stance="contradicts")])
        for name in ("x", "y"):
            (self.root / name).write_bytes(b"changed")
        before = self.s.audit()
        plain = self.s.recheck_plan()
        self.assertNotIn("bundle", plain)
        zero = self.s.recheck_plan(max_checks=0)
        self.assertEqual(zero["bundle"]["check_ids"], [])
        plan = self.s.recheck_plan(max_checks=2)
        self.assertNotEqual(zero["snapshot"], plan["snapshot"])
        self.assertEqual(plan["checks"], plain["checks"])
        bundle = plan["bundle"]
        self.assertEqual((bundle["would_clear"], bundle["manual"], bundle["total"]), (2, 1, 3))
        self.assertEqual(bundle["check_ids"], [plain["checks"][0]["id"]])
        self.assertEqual(before, self.s.audit())
        for wrong in (True, -1, 9):
            with self.assertRaisesRegex(ValueError, "max_checks"):
                self.s.recheck_plan(max_checks=wrong)

    def test_weighted_rechecks_keep_full_multiplicity(self):
        cases = [[frozenset([str(i)])] for i in range(16)] * 100
        cases.extend([[frozenset(["8"])]] * 40)
        cases.append([frozenset()])
        result = _bundle(cases, 4)
        self.assertIn("8", result["check_ids"])
        self.assertEqual((result["would_clear"], result["manual"]), (440, 1))

    def test_global_budget_combines_independent_plans_and_breaks_ties_by_id(self):
        pairs = [[frozenset(a), frozenset(b)] for a, b in zip("abcdefgh", "ijklmnop")]
        cases = pairs * 3 + [[frozenset("x")], [frozenset("ax"), frozenset()]]
        for order in (cases, cases[::-1]):
            for budget, wanted, hits in ((7, "abcijkx", 10), (8, "abcdijkl", 12)):
                self.assertEqual(_bundle(order, budget), dict(
                    max_checks=budget, check_ids=list(wanted), would_clear=hits,
                    total=26, manual=1, method="exact"))

    def test_shared_schema_leaves_seven_client_checks_in_the_budget(self):
        names = "abcdefghijklmnopqrst"
        watch = self.root / "watch.json"
        sources = [dict(kind="file", path=name, source=name, conditions="prod") for name in "x" + names]
        watch.write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
        for name in names:
            (self.root / name).write_bytes(b"old")
        self.s = Store(self.root / "journal.db", watch=watch)
        for name in names:
            self.task("x" + name)
        for name in "x" + names:
            (self.root / name).write_bytes(b"new")

        before = self.s.audit()
        checks = self.s.recheck_plan()["checks"]
        ids = {check["source"]: check["id"] for check in checks}
        clients = sorted(ids[name] for name in names)
        for budget in (1, 2, 8):
            plan = self.s.recheck_plan(max_checks=budget)
            self.assertEqual(plan["checks"], checks)
            wanted = sorted([ids["x"]] + clients[:budget - 1]) if budget > 1 else []
            self.assertEqual(plan["bundle"], dict(max_checks=budget, check_ids=wanted,
                             would_clear=budget - 1, total=20, manual=0, method="exact"))
        self.assertEqual(before, self.s.audit())

    def test_shared_checks_clear_overlapping_groups_and_keep_multiplicities(self):
        cases = [["a"]] * 3 + [["r", "s"], ["r", "s", "sq"]]
        cases += [["r", "s", "xy"]] * 2 + [["r", "s", "xy", "rz"]] * 2
        cases += [["r", "s", "xy", "y"]] * 2 + [["r", "s", ""]]
        groups = [list(map(frozenset, case)) for case in cases]
        for budget, wanted, hits in ((1, "a", 3), (2, "a", 3), (3, "rsy", 8), (4, "arsy", 11)):
            self.assertEqual(_bundle(groups, budget), dict(
                max_checks=budget, check_ids=list(wanted), would_clear=hits,
                total=12, manual=1, method="exact"))

    def test_search_limits_apply_to_the_sum_of_components(self):
        independent = [[frozenset([str(i)])] for i in range(100)]
        result = _bundle(independent, 8)
        self.assertEqual(result["check_ids"], sorted(str(i) for i in range(100))[:8])
        self.assertEqual(result["would_clear"], 8)

        # Каждая цепочка по отдельности укладывается в лимиты. Две превышают
        # либо 50 000 комбинаций, либо 2 000 000 проверок групп при меньшем числе комбинаций.
        for size in (16, 15):
            cases = []
            for prefix in ("x", "y"):
                groups = [frozenset([prefix + str(i)]) for i in range(size)]
                cases.extend([group] for group in groups)
                cases.extend([left, right] for left, right in zip(groups, groups[1:]))
                if size == 15:
                    cases.append(groups)
            with self.assertRaisesRegex(ValueError, "too many combinations"):
                _bundle(cases, 8)
            if size == 16:
                # После общей проверки каждой цепочке доступны семь шагов.
                # При раздельном подсчёте обе прошли бы предел 50 000 комбинаций.
                with self.assertRaisesRegex(ValueError, "too many combinations"):
                    _bundle([case + [frozenset("s")] for case in cases], 8)

    def test_bundle_matches_exhaustive_masks(self):
        random = Random(231)
        for _ in range(200):
            ids = [str(i) for i in range(random.randint(1, 7))]
            cases = [[frozenset(random.sample(ids, random.randint(0, len(ids))))
                      for _ in range(random.randint(1, 3))] for _ in range(random.randint(1, 12))]
            budget = random.randrange(5)
            choices = []
            for mask in range(1 << len(ids)):
                if mask.bit_count() <= budget:
                    selection = [name for i, name in enumerate(ids) if mask & (1 << i)]
                    covered = sum(all(group.intersection(selection) for group in case) for case in cases)
                    choices.append((-covered, len(selection), selection))
            best, _, wanted = min(choices)
            actual = _bundle(cases, budget)
            self.assertEqual((actual["would_clear"], actual["check_ids"]), (-best, wanted))

    def test_grouping(self):
        keys = [self.task(), self.task(), self.task("xy"), self.task(env="stage")]
        self.s.publish_rule("independent", "ok", kind="business", scope="area", reason="ok",
                            source="z", conditions="prod", expected_revision=0, sha256=self.original)
        for name in ("x", "y"):
            (self.root / name).write_bytes(b"changed")
        before = self.s.audit()
        plan = recheck_plan(self.s, "lab")
        self.assertEqual(plan, recheck_plan(self.s, "lab"))
        self.assertEqual(before, self.s.audit())
        self.assertEqual(len(plan["checks"]), 3)
        x = plan["checks"][0]
        self.assertEqual((x["source"], x["conditions"], x["affected_count"], x["last_count"]),
                         ("x", "prod", 3, 2))
        self.assertIsNone(x["cost"])
        self.assertEqual({r["task_id"] for r in x["affected"]}, set(keys[:3]))
        third = next(r for r in x["affected"] if r["task_id"] == keys[2])
        self.assertEqual([r["claim"] for r in third["remaining"]], ["y"])
        sequential = [(obs["source"], obs["conditions"]) for key in keys
                      for obs in self.s.handoff(key)["evidence"] if obs.get("applicability") == "stale"]
        common = [(c["source"], c["conditions"]) for c in plan["checks"]]
        self.assertEqual((len(sequential), len(common), set(sequential) - set(common)), (5, 3, set()))
        (self.root / "x").write_bytes(b"old")
        self.assertNotEqual(plan["snapshot"], recheck_plan(self.s, "lab")["snapshot"])

    def test_stale_side_of_a_live_alternative_cannot_clear_the_conflict(self):
        for target in ("a", "b"):
            with self.subTest(target=target):
                store = Store(self.root / f"alternative-{target}.db", strict=True)
                key = store.create_task("test", "check", "read", version="app")["id"]
                store.claim_task(key, expected_revision=1)
                store.checkpoint_task(key, "read", "old", expected_revision=2, release=False, entries=[
                    dict(kind="claim", id="a", text="First"), self.obs("a", "a"),
                    dict(kind="claim", id="b", text="Second", alternatives=["a"]), self.obs("b", "b")])
                store.verify_source(key, "obs." + target, conditions="prod", sha256="1" * 64,
                                    expected_revision=3, reason="changed")
                plan = store.recheck_plan(max_checks=1, conditions="prod", version="app")
                self.assertEqual((plan["bundle"]["would_clear"], plan["bundle"]["manual"]), (0, 2))
                self.assertFalse(plan["bundle"]["check_ids"])
                self.assertEqual(plan["checks"][0]["last_count"], 0)
                store.checkpoint_task(key, "again", "new", expected_revision=4, release=False, entries=[
                    dict(self.obs(target, target), id="fresh", sha256="1" * 64)])
                self.assertEqual([row["state"] for row in store.handoff(key)["claims"]], ["contested"] * 2)
                store.checkpoint_task(key, "resolve", "review", expected_revision=5, entries=[
                    dict(kind="withdraw", target="b", reason="rejected")])
                self.assertEqual(store.recheck_plan(max_checks=1)["bundle"]["total"], 0)

    def test_alternatives_and_conflicts(self):
        self.task(extra=[self.obs("z", "x")])
        self.task(extra=[self.obs("y", "x")])
        self.task(test="test one")
        self.task(test="test two")
        self.task(closed=False, extra=[dict(self.obs("counter", "x"), stance="contradicts")])
        for name in ("x", "y"):
            (self.root / name).write_bytes(b"changed")
        checks = recheck_plan(self.s, "lab")["checks"]
        self.assertEqual(len(checks), 4)
        x = next(c for c in checks if c["source"] == "x" and c["operation"] == "verify_source")
        self.assertEqual((x["affected_count"], x["last_count"]), (2, 1))
        self.assertTrue(any(r["remaining"] and r["remaining"][0]["reason"] == "conflict" for r in x["affected"]))
        self.assertTrue(any(len(r["clears"][0]["any_of"]) == 2 for r in x["affected"]))

    def test_brief(self):
        key = self.task(closed=False)
        good = brief(self.s, "lab", key)
        self.assertEqual(good["decisions"][0]["text"], "hidden-value")
        self.assertEqual(good["proposed"]["next_step"], "hidden-value")
        (self.root / "x").write_bytes(b"changed")
        result = brief(self.s, "lab", key, max_bytes=1024)
        self.assertNotIn("hidden-value", canonical(result))
        self.assertEqual(result["warnings"][0]["action"], "recheck")
        self.assertEqual(result["proposed"]["handoff"]["revision"], 3)
        self.assertLessEqual(len(canonical(result).encode()), 1024)
        with self.assertRaises(ValueError):
            brief(self.s, "lab", key, max_bytes=True)
        huge = self.task(closed=False, extra=[dict(kind="claim", id="extra", text="語" * 1400),
                                            self.obs("z", "extra")])
        limited = brief(self.s, "lab", huge, max_bytes=1024)
        self.assertEqual(limited["omitted"]["decisions"], 1)
        self.assertLessEqual(len(canonical(limited).encode()), 1024)

    def test_worktree(self):
        setup = test_review_scope.WorktreeReview()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        main, exp = setup.open(setup.main), setup.open(setup.exp)
        baseline = recheck_plan(main, setup.ws)
        changed = recheck_plan(exp, setup.ws)
        self.assertNotEqual(baseline["snapshot"], changed["snapshot"])
        self.assertNotEqual(baseline["scope"], changed["scope"])
        active = brief(main, setup.ws, setup.note)
        other = brief(exp, setup.ws, setup.note)
        self.assertTrue(active["decisions"])
        self.assertTrue(other["warnings"])
        self.assertNotIn("Use integer", canonical(other))

    def test_cli_and_rule(self):
        key = self.task()
        self.s.publish_rule("affected", "hidden-value", kind="business", scope="area", reason="ok",
                            source="x", conditions="prod", expected_revision=0, sha256=self.original)
        (self.root / "x").write_bytes(b"changed")
        for args, expected in ((["recheck-plan"], self.s.recheck_plan()),
                               (["recheck-plan", "--max-checks", "1"], self.s.recheck_plan(max_checks=1)),
                               (["brief", key], self.s.brief(key))):
            output = StringIO()
            with redirect_stdout(output):
                result = cli.main(["--db", str(self.s.path), "--watch", str(self.root / "watch.json"),
                                   "--json", *args])
            self.assertEqual(result, 0)
            self.assertEqual(json.loads(output.getvalue()), expected)
            self.assertNotIn("hidden-value", output.getvalue())
        self.assertTrue(any(r.get("rule") == "affected"
                            for c in self.s.recheck_plan()["checks"] for r in c["affected"]))
