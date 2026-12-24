"""Историческая применимость на одном стенде, без чтения текущих измерений."""
import importlib.util
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from continuum_next import Store
from continuum_next.cli import execute, parser, render
from continuum_next.ledger import canonical
import test_review_scope


TARGET = dict(version="v1", conditions="prod", strict=True)


def proof(key, claim, conditions="prod"):
    return dict(kind="evidence", id=key, claim=claim, stance="supports", text="private observation",
                source="ci/" + claim, conditions=conditions, version="100")


class DiffApplicability(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(Path(work.name) / "diff.db", actor="historian")
        self.key = self.store.create_task("History", "Compare", "Run", version="v1")["id"]
        self.store.claim_task(self.key, expected_revision=1)

    def append(self, revision, *entries):
        self.store.checkpoint_task(self.key, "Run", "private result", expected_revision=revision,
                                   release=False, entries=list(entries))

    def diff(self, start, end, **options):
        return self.store.task_diff(self.key, from_revision=start, to_revision=end,
                                    compare_applicability=True, **(TARGET | options))

    def test_move_and_return_are_visible_only_between_different_endpoints(self):
        self.append(2, dict(kind="claim", id="A", text="private calibration"), proof("a1", "A"),
                    dict(kind="claim", id="B", text="private result", requires=["A"]),
                    proof("b1", "B"), proof("b2", "B", "dev"))
        self.append(3, dict(kind="withdraw", target="a1", reason="moved"), proof("a2", "A", "dev"))
        self.append(4, dict(kind="withdraw", target="a2", reason="restored"), proof("a3", "A"))
        anchor = self.store.audit()
        ordinary = self.store.task_diff(self.key, from_revision=3, to_revision=4)
        self.assertNotIn("target", ordinary)
        self.assertNotIn("applicability_changes", ordinary)
        for env in ("prod", "dev"):
            for start, end in ((3, 4), (4, 5)):
                report = self.diff(start, end, conditions=env)
                self.assertEqual(report["claims"], [])
                self.assertEqual(report["unchanged_claims"], 2)
                self.assertNotIn("private", canonical(report))
                rows = report["applicability_changes"]
                self.assertEqual([r["id"] for r in rows], ["A", "B"])
                for side, rev in (("before", start), ("after", end)):
                    packet = self.store.select(self.key, ["A", "B"], revision=rev, **dict(TARGET, conditions=env))
                    usable = {r["id"] for r in packet["included"]}
                    self.assertEqual(usable, {r["id"] for r in rows if r[side]["usable"]})
                    if not usable:
                        self.assertIn("conditions_different", rows[0][side]["reasons"])
                        self.assertEqual(rows[1][side]["reasons"], ["prerequisite"])
                        self.assertEqual(rows[1][side]["example_path"], ["B", "A"])
            self.assertEqual(self.diff(3, 5, conditions=env)["applicability_changes"], [])
        self.assertEqual(self.diff(4, 4)["applicability_changes"], [])
        args = parser().parse_args(["--db", str(self.store.path), "--strict", "task-diff", self.key,
                                    "--from", "3", "--to", "4", "--compare-applicability",
                                    "--version", "v1", "--conditions", "prod"])
        enhanced = execute(args)
        self.assertEqual(enhanced, self.diff(3, 4))
        self.assertEqual({k: enhanced[k] for k in ordinary}, ordinary)
        for text in ("Историческая применимость", "v1", "prod", "B → A", "context --for-use"):
            self.assertIn(text, render(enhanced))
        self.assertEqual(self.store.audit(), anchor)

    def test_explicit_coordinates_and_effective_policy(self):
        for name, value in (("version", None), ("conditions", " "), ("version", 1), ("conditions", []),
                            ("strict", 0), ("compare_applicability", "false")):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                self.store.task_diff(self.key, from_revision=1, to_revision=2,
                                     **(dict(TARGET, compare_applicability=True) | {name: value}))
        unverified = proof("x", "A")
        del unverified["version"]
        self.append(2, dict(kind="claim", id="A", text="proposal"), unverified)
        self.append(3, dict(kind="withdraw", target="A", reason="private withdrawal"))
        new, = self.diff(1, 3, strict=False)["applicability_changes"]
        self.assertIsNone(new["before"])
        self.assertTrue(new["after"]["usable"])
        withdrawn, = self.diff(3, 4, strict=False)["applicability_changes"]
        self.assertEqual(withdrawn["after"]["reasons"], ["withdrawn"])
        self.store = Store(self.store.path, strict=True)
        strict = self.diff(1, 3, strict=False)
        self.assertEqual(strict["target"], TARGET)
        self.assertIn("source_identity_unknown", strict["applicability_changes"][0]["after"]["reasons"])
        # Смена причины отказа не означает смену пригодности.
        self.assertEqual(self.diff(3, 4, strict=False)["applicability_changes"], [])

    def test_republication_can_drop_a_prerequisite_and_reuse_the_rule_id(self):
        self.append(2, dict(kind="claim", id="A", text="private basis"), proof("a", "A"),
                    dict(kind="claim", id="B", text="private rule", requires=["A"]), proof("b", "B"))
        rule = dict(kind="constraint", scope="client", reason="private reason", source="ci/B",
                    version="100", project_version="v1")
        key = self.store.publish_rule("limit", "private rule", expected_revision=0, origin_task=self.key,
                                      origin_evidence="b", conditions="prod", **rule)["id"]
        self.store.publish_rule("limit", "private new", expected_revision=1, conditions="dev", **rule)
        report = self.store.task_diff(key, from_revision=1, to_revision=2, compare_applicability=True, **TARGET)
        self.assertNotIn("private", canonical(report))
        dep, changed = report["applicability_changes"]
        self.assertEqual((dep["id"], dep["before"]["usable"], dep["after"]), ("dep.1", True, None))
        self.assertEqual((changed["id"], changed["before"]["usable"], changed["after"]["usable"]),
                         ("rule", True, False))

    def test_historical_review_is_local_and_pending_watch_is_ignored(self):
        lab = test_review_scope.WorktreeReview()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        main, exp = lab.open(lab.main), lab.open(lab.exp)
        query = dict(task_id=lab.task, workspace=lab.ws, compare_applicability=True, strict=True,
                     version=main.project.revision, conditions="local", to_revision=3, from_revision=1)
        self.assertEqual(exp.handoff(lab.task, lab.ws)["claims"][0]["state"], "stale")
        with patch.object(exp.watch, "observe", side_effect=AssertionError("live watch")):
            rows = exp.task_diff(**query)["applicability_changes"]
            self.assertEqual([r["after"]["usable"] for r in rows], [True, True])
        exp.scan(lab.ws, confirm=exp.scan(lab.ws)["digest"])
        query.update(from_revision=3, to_revision=4)
        shared, local = main.task_diff(**query), exp.task_diff(**query)
        self.assertNotEqual(shared["review_fingerprint"], local["review_fingerprint"])
        self.assertEqual(shared["applicability_changes"], [])
        self.assertEqual([r["after"]["usable"] for r in local["applicability_changes"]], [False, False])


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class DiffPages(unittest.IsolatedAsyncioTestCase):
    async def test_pages_pin_target_scope_and_bounds_but_not_later_events(self):
        from mcp import Client, StdioServerParameters

        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        store = Store(Path(work.name) / "pages.db", actor="historian")
        key = store.create_task("Long", "Compare", "Run", version="v1")["id"]
        store.claim_task(key, expected_revision=1)
        # Длинные пути отказа заставляют разбивать четвёртую группу ещё и по байтам.
        ids = [f"c{i:060d}" for i in range(40)]
        for i, claim in enumerate(ids):
            entry = dict(kind="claim", id=claim, text="private", alternatives=ids[:1] if i == 1 else [],
                         requires=ids[i - 1:i] if i > 1 else [])
            store.checkpoint_task(key, "Run", "Result", expected_revision=i + 2, release=False,
                                  entries=[entry, proof(f"e{i}", claim, "test")])
        bounds = dict(task_id=key, from_revision=1, to_revision=42)
        request = dict(bounds, compare_applicability=True, **TARGET)
        with patch.object(store, "_decode", wraps=store._decode) as decode:
            expected = store.task_diff(**request)
            self.assertEqual(decode.call_count, 42)
        totals = dict(claims=40, evidence=40, conflicts=2, applicability_changes=40)
        params = StdioServerParameters(command=sys.executable, args=[
            "-B", "-m", "continuum_next", "--db", str(store.path), "serve"])
        async with Client(params, mode="legacy", read_timeout_seconds=30) as client:
            async def call(args, *, error=False):
                reply = await client.call_tool("continuum_task_diff", args)
                self.assertEqual(bool(reply.is_error), error, str(reply.content)[:500])
                return reply.structured_content

            first = await call(request)
            self.assertEqual(first["digest"], sha256(canonical(expected).encode()).hexdigest())
            self.assertEqual(first["next_offset"], 20)
            pin = dict(offset=20, digest=first["digest"])
            for change in (dict(version="v2"), dict(conditions="dev"), dict(strict=False),
                           dict(review_scope="project"), dict(from_revision=2), dict(to_revision=41)):
                await call(request | pin | change, error=True)
            await call(bounds | pin, error=True)
            await call(request | dict(offset=20), error=True)
            store.checkpoint_task(key, "Later", "New", expected_revision=42)
            pages = [first]
            while (offset := pages[-1]["next_offset"]) is not None:
                page = await call(request | dict(pin, offset=offset))
                if page["next_offset"] is not None:
                    self.assertGreater(page["next_offset"], offset)
                pages.append(page)
            for page in pages:
                self.assertEqual(page["totals"], totals)
                self.assertEqual(page["target"], TARGET)
                self.assertEqual(page["digest"], pin["digest"])
                self.assertLessEqual(len(canonical(page).encode()), 24576)
                self.assertLessEqual(sum(len(page[k]) for k in totals), 20)
            self.assertTrue(any(0 < len(p["applicability_changes"]) < 20 and not p["conflicts"]
                                for p in pages[:-1]))
            for group in totals:
                self.assertEqual([r for p in pages for r in p[group]], expected[group])
