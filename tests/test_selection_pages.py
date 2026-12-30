"""Живой срез и цитаты имеют одну привязку, история запрашивается отдельно."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import unittest

from continuum_next import ConflictError, Store
from continuum_next.ledger import canonical
import test_origin_basis
import test_select_refs
from test_select_refs import measured


def size(page):
    return len(canonical(page).encode("utf-8"))


class SelectionPages(unittest.IsolatedAsyncioTestCase):
    setUp = test_select_refs.SelectRefs.setUp
    record = test_select_refs.SelectRefs.record
    connect = test_select_refs.SelectRefs.connect
    call = test_select_refs.SelectRefs.call

    def read(self, fetch, budget):
        pages, cursors = [], set()
        cursor = "first"
        while cursor is not None:
            self.assertNotIn(cursor, cursors)
            cursors.add(cursor)
            page = fetch(page=cursor, max_bytes=budget)
            self.assertLessEqual(size(page), budget)
            pages.append(page)
            cursor = page["next_page"]
        return pages

    def restore(self, pages, *groups):
        result = {key: [] for key in groups}
        partial = ""
        for page in pages:
            for key in ("snapshot", "head", "task_id", "revision", "joint", "watch", "live"):
                self.assertEqual(page.get(key), pages[0].get(key))
            if len(pages) > 1:
                self.assertFalse(page["complete"])
            if part := page.get("fragment"):
                self.assertTrue(part["json"])
                self.assertEqual(part["offset"], len(partial))
                partial += part["json"]
                if part["end"]:
                    row = json.loads(partial)
                    self.assertEqual(row["id"], part["id"])
                    result[part["group"]].append(row)
                    partial = ""
            else:
                self.assertFalse(partial)
                self.assertTrue(any(page[key] for key in groups))
                for key in groups:
                    result[key].extend(page[key])
        self.assertFalse(partial)
        return result

    def test_long_chain_shared_ancestor_and_explicit_refs(self):
        entries = measured("n0")
        for i in range(1, 160):
            entries.extend(measured(f"n{i}", f"n{i-1}"))
        task = self.record(entries + measured("side", "n55"))
        ids = ["side", "n159"]
        before = self.store.audit()
        for mode, budget in (("full", 24576), ("refs", 8192)):
            expected = self.store.select(task, ids, joint=True, evidence_mode=mode)
            self.assertGreater(size(expected), 24576)
            pages = self.read(lambda **kw: self.store.select(task, ids, joint=True, evidence_mode=mode, **kw),
                              budget)
            self.assertEqual(pages[0]["joint"], expected["joint"])
            rows = self.restore(pages, "included", "basis", "excluded")
            self.assertEqual(rows, {key: expected[key] for key in rows})
            self.assertEqual(len(rows["basis"]), 159)
        self.assertEqual(self.store.audit(), before)

    def test_retrieve_can_read_a_graph_larger_than_one_page_of_references(self):
        entries = measured("n0")
        for i in range(1, 24):
            entries.extend(measured(f"n{i}", f"n{i-1}"))
        task = self.record(entries)
        request = dict(task_id=task, claim_ids=["n23"], version="v2", conditions="prod")
        full = self.store.select(task, ["n23"], version="v2", conditions="prod", joint=True, evidence_mode="refs")
        self.assertGreater(size(full), 4096)
        pages = self.read(lambda **kw: self.store.retrieve(**kw, **request), 4096)
        self.assertGreater(len(pages), 1)
        for page in pages:
            self.assertEqual((page["route"], page["fallback"], page["status"]), ("select", "evidence_refs", "partial"))
            target = page["target"].copy()
            target["ids"] = target.pop("claim_ids")
            self.assertEqual(self.store.select(**target), page["result"])
            self.assertEqual(page["result"]["joint"], full["joint"])
        restored = self.restore([page["result"] for page in pages], "included", "basis", "excluded")
        self.assertEqual(restored, {key: full[key] for key in restored})
        token = pages[0]["next_page"]
        question = "What supports the joint decision?"
        described = self.store.retrieve(**request, query=question, max_bytes=4096)
        self.assertEqual(described["result"], pages[0]["result"])
        self.assertNotEqual(described["next_page"], token)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.retrieve(**request, query=question, page=token, max_bytes=4096)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.retrieve(**request, page=token, max_bytes=8192)
        self.store.checkpoint_task(task, "Check", "Updated", expected_revision=full["revision"])
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.retrieve(**request, page=token, max_bytes=4096)

    def test_large_observation_and_addressed_followup(self):
        entry = measured("leaf", quote=('🧪\n"\\' * 340))
        task = self.record(entry)
        ids = ["leaf"]
        direct = self.store.select(task, ids)
        for budget in (1024, 4096, 8192, 12288, 24576):
            pages = self.read(lambda **kw: self.store.select(task, ids, **kw), budget)
            self.assertEqual(self.restore(pages, "included")["included"], direct["included"])
            refs = self.store.select(task, ids, page="first", max_bytes=budget, evidence_mode="refs")
            self.assertFalse(refs["complete"])
            self.assertTrue(refs["included"][0]["evidence"][0]["text_omitted"])
            follow = dict(live=True, revision=refs["revision"], head=refs["head"], claim_ids=ids,
                          snapshot=refs["snapshot"], evidence_ids=["obs.leaf"])
            quotes = self.read(lambda **kw: self.store.handoff(task, **follow, **kw), budget)
            self.assertEqual(self.restore(quotes, "evidence")["evidence"],
                             [dict(claim="leaf", id="obs.leaf", text=entry[1]["text"])])

    def test_minimum_and_exact_fit(self):
        task = self.record(measured("a", env="🌏" * 490))
        params = dict(joint=True, page="first")
        with self.assertRaisesRegex(ValueError, "minimum") as caught:
            self.store.select(task, ["a"], **params, max_bytes=1024)
        minimum = int(re.search(r"minimum (\d+)", str(caught.exception))[1])
        with self.assertRaisesRegex(ValueError, f"minimum {minimum}"):
            self.store.select(task, ["a"], **params, max_bytes=minimum - 1)
        self.assertEqual(size(self.store.select(task, ["a"], **params, max_bytes=minimum)), minimum)
        exact = size(self.store.select(task, ["a"], **params))
        for delta in (-1, 0, 1):
            page = self.store.select(task, ["a"], **params, max_bytes=exact + delta)
            self.assertEqual(page["complete"], delta >= 0)
            self.assertLessEqual(size(page), exact + delta)

    def test_filters_and_live_history_boundaries(self):
        task = self.record(measured("a", quote="private-a") + measured("b", "a", env="stage"))
        deny = self.store.select(task, ["a", "b"], joint=True, page="first")
        self.assertFalse(deny["joint"]["usable"])
        self.assertNotIn("private-a", canonical(deny))
        quote = dict(revision=3, head=deny["head"], evidence_ids=["obs.a"])
        for options in ({}, dict(live=True), dict(live=False, claim_ids=["a"]),
                        dict(live=True, claim_ids=["a", "b"], joint=True),
                        dict(live=True, claim_ids=["a"], conditions="stage"),
                        dict(live=True, claim_ids=["a"], snapshot=deny["snapshot"])):
            with self.assertRaises((ValueError, ConflictError)):
                self.store.handoff(task, **quote, **options)
        self.store.checkpoint_task(task, "Check", "Retired", expected_revision=3,
                                   entries=[dict(kind="withdraw", target="obs.a", reason="old")])
        with self.assertRaises(ConflictError):
            self.store.handoff(task, **quote, live=True, claim_ids=["a"])
        historical = self.store.handoff(task, **quote, live=False)
        self.assertFalse(historical["live"])
        self.assertIn("private-a", canonical(historical))
        with self.assertRaises(ConflictError):
            self.store.handoff(task, revision=3, head="0" * 64, evidence_ids=["obs.a"], live=False)
        blocked = self.store.select(task, ["a"], joint=True, page="first")
        self.assertFalse(blocked["joint"]["usable"])
        self.assertNotIn("private-a", canonical(blocked))

    def test_cursor_tracks_target_reader_and_revision(self):
        task = self.record(measured("a", quote="😊" * 1300) + measured("b", "a"))
        args = dict(ids=["b"], version="v2", conditions="prod", joint=True, max_bytes=1024)
        cursor = self.store.select(task, page="first", **args)["next_page"]
        self.assertTrue(cursor)
        for change in (dict(ids=["a"]), dict(version="v3"), dict(conditions="stage"), dict(joint=False),
                       dict(max_bytes=4096), dict(evidence_mode="refs")):
            with self.assertRaisesRegex(ValueError, "restart"):
                self.store.select(task, **(args | change), page=cursor)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.with_review_scope("project").select(task, page=cursor, **args)
        self.store.checkpoint_task(task, "Check", "New", expected_revision=3)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.select(task, page=cursor, **args)

    def test_watch_and_profile_changes_reject_pages_and_live_quotes(self):
        task = self.record(measured("a", quote="проверка" * 150))
        proof = self.root / "requirements.txt"
        proof.write_bytes(b"client==r1\n")
        manifest = self.root / "watch.json"
        source = dict(kind="dependency", package="client", path=proof.name, source="meter.a", conditions="prod")
        manifest.write_text(json.dumps(dict(workspace="lab", sources=[source])), encoding="utf-8")
        watched = Store(self.store.path, watch=manifest)
        first = watched.select(task, ["a"], joint=True, page="first", max_bytes=1024)
        cursor = first["next_page"]
        self.assertTrue(cursor)
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.select(task, ["a"], joint=True, page=cursor, max_bytes=1024)
        follow = dict(live=True, revision=3, claim_ids=["a"], evidence_ids=["obs.a"], joint=True, max_bytes=1024,
                      snapshot=first["snapshot"], watch_digest=first["watch"]["digest"])
        part = watched.handoff(task, **follow)
        self.assertTrue(part["next_page"])
        with self.assertRaisesRegex(ValueError, "restart"):
            watched.handoff(task, revision=3, live=False, evidence_ids=["obs.a"], max_bytes=1024,
                            page=part["next_page"])
        proof.write_bytes(b"client==r2\n")
        with self.assertRaisesRegex(ValueError, "restart"):
            watched.select(task, ["a"], joint=True, page=cursor, max_bytes=1024)
        with self.assertRaises(ConflictError):
            watched.handoff(task, page=part["next_page"], **follow)

    def test_same_local_id_in_different_rule_editions(self):
        opts = dict(kind="business", scope="client", conditions="prod", source="meter", project_version="v2",
                    version="r1")
        for key in ("first", "second"):
            initial = self.store.publish_rule(key, "text", expected_revision=0, reason=f"old {key}", **opts)
            task = initial["id"]
            self.store.publish_rule(key, "updated", expected_revision=1, reason=f"new {key}", **opts)
            old = self.store.handoff(task, revision=1, head=initial["head"], live=False, evidence_ids=["primary"])
            self.assertEqual(old["evidence"][0]["text"], f"old {key}")
            self.assertFalse(old["live"])
            new = self.store.handoff(task, revision=2, live=True, claim_ids=["rule"], evidence_ids=["primary"])
            self.assertEqual(new["evidence"][0]["text"], f"new {key}")
            self.assertNotEqual(new["snapshot"], old["snapshot"])
            if key == "first":
                previous = new["snapshot"]
            else:
                with self.assertRaises(ConflictError):
                    self.store.handoff(task, revision=2, live=True, claim_ids=["rule"], evidence_ids=["primary"],
                                       snapshot=previous)

    def test_origin_head_invalidates_references_even_if_still_usable(self):
        lab = test_origin_basis.OriginBasis()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        source = lab.origin()
        rule = lab.publish(source)
        target = dict(version="v1", conditions="prod", joint=True)
        refs = lab.store.select(rule, ["rule"], **target, page="first", evidence_mode="refs")
        follow = dict(revision=refs["revision"], watch_digest=refs["watch"]["digest"], snapshot=refs["snapshot"],
                      live=True, claim_ids=["rule"], evidence_ids=["primary"], **target)
        self.assertEqual(lab.store.handoff(rule, **follow)["evidence"][0]["text"], "measurement")
        lab.store.reopen_task(source, "review", "read", expected_revision=3)
        self.assertTrue(lab.store.select(rule, ["rule"], **target)["joint"]["usable"])
        with self.assertRaises(ConflictError):
            lab.store.handoff(rule, **follow)
        (lab.root / "b").write_bytes(b"v2")
        with self.assertRaises(ConflictError):
            lab.store.handoff(rule, **follow)

    def test_cli_and_readable_output(self):
        task = self.record(measured("a"))

        def cli(*args):
            return subprocess.check_output([sys.executable, *self.args, *args], cwd=self.root,
                                           encoding="utf-8", env={**os.environ, **self.env}, timeout=30)

        select = ["select", task, "a", "--joint", "--page", "first", "--evidence-mode", "refs"]
        refs = json.loads(cli("--json", "--strict", *select))
        self.assertEqual(refs, self.store.select(task, ["a"], joint=True, page="first", strict=True,
                                                 evidence_mode="refs"))
        show = ["show", task, "--at", "3", "--live", "--joint", "--claim-ids", "a", "--evidence-ids", "obs.a",
                "--head", refs["head"], "--snapshot", refs["snapshot"]]
        self.assertIn("obs.a", cli(*select))
        self.assertIn("sample a", cli("--strict", *show))
        self.assertEqual(json.loads(cli("--json", "--strict", *show))["evidence"][0]["text"], "sample a")

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    async def test_stdio_pages_and_selective_quotes(self):
        task = self.record(measured("a", quote="λ" * 1200) + measured("b", "a"))
        params = dict(task_id=task, claim_ids=["b"], joint=True)
        async with self.connect() as client:
            for mode in ("full", "refs"):
                pages = self.read(lambda **kw: self.store.select(task, ["b"], joint=True, evidence_mode=mode,
                                                                  **kw), 1024)
                cursor = "first"
                for expected in pages:
                    page = await self.call(client, "select", **params, page=cursor, max_bytes=1024,
                                               evidence_mode=mode)
                    self.assertEqual(page, expected)
                    cursor = page["next_page"]
                self.assertIsNone(cursor)
            pin = dict(revision=3, live=True, evidence_ids=["obs.a"], snapshot=page["snapshot"])
            quotes = await self.call(client, "handoff", **params, **pin)
            self.assertEqual([row["id"] for row in quotes["evidence"]], ["obs.a"])
            await self.call(client, "handoff", **params, **pin, offset=1, error=True)
