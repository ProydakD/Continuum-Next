import asyncio
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from continuum_next.archive import Archive
from continuum_next.embeddings import EncoderError
from continuum_next.ledger import canonical
from continuum_next.mempalace_import import import_drawers


class ArchiveRoundtrip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.archive = Archive(SimpleNamespace(home=home, workspace="test", wings=("demo",)))
        self.source = home / "input.json"
        self.target = home / "archives" / "notes.sqlite3"
        self.options = dict(wing="demo", workspace="demo", target=self.target, working_db=home / "live.db")

    def publish(self, *notes):
        self.source.write_text(json.dumps([{"wing": "demo", "id": str(i), **note}
                                           for i, note in enumerate(notes)]), encoding="utf8")
        preview = import_drawers(self.source, **self.options)
        report = import_drawers(self.source, apply=True, expected_sha256=preview["sha256"], **self.options)
        self.assertEqual(report["imported"], len(notes), report["rows"])
        self.assertFalse(self.options["working_db"].exists())
        row = dict(wing="demo", group="notes", key="notes", verified=len(notes),
                   dbsha=sha256(self.target.read_bytes()).hexdigest())
        catalog = self.target.parent / "catalog.json"
        catalog.write_text(json.dumps({"schema": 1, "projects": [row]}), encoding="utf8")
        self.archive.pins.mkdir()
        (self.archive.pins / "catalog.sha256").write_text(sha256(catalog.read_bytes()).hexdigest(), encoding="ascii")

    def test_roundtrip_repeated_text_distinct_ids(self):
        text = "поставка quartz"
        self.publish(dict(content=text, room="a"), dict(content=text, room="b"))
        before = self.target.read_bytes()
        result = self.archive.search("demo", "quartz")
        self.assertEqual({m["drawer_id"] for m in result["matches"]}, {"0", "1"})
        for hit in result["matches"]:
            by_id = self.archive.show("demo", drawer_id=hit["drawer_id"])
            self.assertEqual(by_id, self.archive.show("demo", task_id=hit["task_id"]))
            self.assertEqual((by_id["action"], by_id["usable"], by_id["text"]), ("recheck", False, text))
        self.assertEqual(self.target.read_bytes(), before)

    def test_search_pages_keep_all_ids_after_byte_trimming_and_limit_changes(self):
        self.publish(*(dict(content="quartz " + "📦" * 640, room="🍊" * 250, source="🌳" * 220)
                       for _ in range(37)))
        before = self.target.read_bytes()
        cursor = "first"
        found = []
        limit = 10
        while cursor is not None:
            page = self.archive.search("demo", "quartz", mode="lexical", limit=limit, page=cursor)
            self.assertLessEqual(len(canonical(page).encode()), 24576)
            self.assertEqual((page["action"], page["usable"]), ("recheck", False))
            self.assertTrue(page["matches"])
            if not found:
                self.assertLess(len(page["matches"]), limit)
            found.extend(m["drawer_id"] for m in page["matches"])
            self.assertEqual(page["omitted_tasks"], 37 - len(found))
            cursor = page["next_page"]
            self.assertEqual(page["has_more"], cursor is not None)
            self.assertEqual(len(set(found)), len(found))
            limit = 3 if limit == 10 else 10
        self.assertEqual(set(found), {str(i) for i in range(37)})
        self.assertEqual(self.target.read_bytes(), before)

    def test_archive_cursor_binds_query_mode_group_and_catalog(self):
        self.publish(dict(content="quartz one"), dict(content="quartz two"))
        args = dict(wing="demo", query="quartz", limit=1)
        default = self.archive.search(**args)
        self.assertNotIn("next_page", default)
        first = self.archive.search(**args, page="first")
        cursor = first.pop("next_page")
        self.assertEqual(first, default)
        for change in (dict(query="other"), dict(mode="concepts"), dict(group="graph"), dict(wing="other"),
                       dict(page=cursor[:-1]), dict(page=cursor[:-1] + ("0" if cursor[-1] != "0" else "1"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.archive.search(**(args | dict(page=cursor) | change))
        catalog = self.target.parent / "catalog.json"
        catalog.write_bytes(catalog.read_bytes() + b"\n")
        (self.archive.pins / "catalog.sha256").write_text(sha256(catalog.read_bytes()).hexdigest(), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "snapshot changed"):
            self.archive.search(**args, page=cursor)
        empty = self.archive.search("demo", "nothing", mode="lexical", page="first")
        self.assertFalse(empty["has_more"])
        self.assertIsNone(empty["next_page"])

    def test_auto_continues_fallback_without_loading_a_recovered_encoder(self):
        self.publish(*(dict(content=f"quartz {i}") for i in range(3)))
        (self.archive.project.home / "model").mkdir()
        first = self.archive.search("demo", "quartz", limit=1, page="first")
        self.assertEqual(first["search_mode"], "concepts")
        self.assertTrue(first["encoder_warning"])
        with patch("continuum_next.embeddings.load", side_effect=AssertionError("unexpected encoder retry")):
            tail = self.archive.search("demo", "quartz", page=first["next_page"])
        self.assertEqual(tail["search_mode"], "concepts")
        self.assertTrue(tail["encoder_warning"])
        self.assertIsNone(tail["next_page"])
        self.assertEqual(len({m["task_id"] for m in first["matches"] + tail["matches"]}), 3)

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "optional numpy not installed")
    def test_multilingual_pages_follow_stable_ties_and_pin_passages(self):
        import numpy as np

        self.publish(*(dict(content="quartz") for _ in range(9)))
        tasks = [self.archive.show("demo", drawer_id=str(i))["task_id"] for i in range(9)]
        folder = self.target.parent / "passages"
        folder.mkdir()
        spans = canonical(dict(ids=tasks, starts=list(range(9)), spans=[[0, 6]] * 9)).encode()
        (folder / "notes.json").write_bytes(spans)
        vectors = np.zeros((18, 384), dtype="<f4")
        vectors[:4, 0] = vectors[9:13, 0] = 1
        raw = vectors.tobytes()
        (folder / "notes.f32").write_bytes(raw)
        model = SimpleNamespace(np=np, fingerprint="fixture", encode=lambda _: vectors[0].tobytes())
        entry = dict(file=sha256(spans).hexdigest(), vectors=sha256(raw).hexdigest(), count=9)
        index = dict(source=(self.archive.pins / "catalog.sha256").read_text("ascii"),
                     model=model.fingerprint, groups=dict(notes=entry))
        manifest = self.target.parent / "passages.json"
        manifest.write_bytes(canonical(index).encode())
        pin = self.archive.pins / "passages.sha256"
        pin.write_text(sha256(manifest.read_bytes()).hexdigest(), encoding="ascii")
        with patch("continuum_next.embeddings.load", return_value=model) as load:
            first = self.archive.search("demo", "walnut?", limit=2, page="first")
            self.assertEqual(first["search_mode"], "multilingual")
            self.assertIsNone(first["omitted_tasks"])
            tail = self.archive.search("demo", "walnut?", page=first["next_page"])
            self.assertEqual([m["task_id"] for m in first["matches"] + tail["matches"]], tasks[:4])
            self.assertIsNone(tail["next_page"])
            load.side_effect = EncoderError("encoder unavailable")
            with self.assertRaises(EncoderError):
                self.archive.search("demo", "walnut?", page=first["next_page"])
            load.side_effect = None
            manifest.write_bytes(manifest.read_bytes() + b"\n")
            pin.write_text(sha256(manifest.read_bytes()).hexdigest(), encoding="ascii")
            with self.assertRaisesRegex(ValueError, "snapshot changed"):
                self.archive.search("demo", "walnut?", page=first["next_page"])

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
    def test_archive_search_pages_over_stdio(self):
        from continuum_next.projects import bind_archive, resolve_project
        from test_global_mcp import GlobalMCP

        self.publish(*(dict(content="quartz") for _ in range(11)))
        project_dir = self.archive.project.home / "app"
        project_dir.mkdir()
        (project_dir / "package.json").write_text("{}", encoding="utf8")
        project = resolve_project(project_dir, self.archive.project.home)
        bind_archive(project, "demo", bind_archive(project, "demo")["digest"])

        async def run():
            async with GlobalMCP().session(project_dir, project.home) as client:
                async def search(**kwargs):
                    params = dict(wing="demo", query="quartz", limit=10, **kwargs)
                    reply = await client.call_tool("continuum_archive_search", params)
                    self.assertFalse(reply.is_error, str(reply.content)[:200])
                    return reply.structured_content

                self.assertNotIn("next_page", await search())
                first = await search(page="first")
                tail = await search(page=first["next_page"])
                self.assertIsNone(tail["next_page"])
                self.assertEqual(len({m["task_id"] for m in first["matches"] + tail["matches"]}), 11)

        asyncio.run(run())

    def test_preview_prefers_distinct_words_and_keeps_source_offset(self):
        text = "quartz " * 160 + "ß " * 630 + "walnut, quartz"
        self.publish(dict(content=text))
        for query in ("quartz walnut", "walnut quartz", "quartz, walnut"):
            hit, = self.archive.search("demo", query, mode="lexical")["matches"]
            self.assertIn("walnut, quartz", hit["preview"][:360])
            self.assertEqual(hit["preview"], text[hit["preview_offset"]:][:600])

    def test_large_origin_does_not_block_pagination(self):
        text = "📦" * 3000
        source = "📄" * 3900
        self.publish(dict(content=text, source=source))
        offset = 0
        pieces = []
        while offset is not None:
            page = self.archive.show("demo", drawer_id="0", offset=offset)
            self.assertEqual(page["origin"]["source"], source)
            self.assertTrue(page["text"])
            pieces.append(page["text"])
            if page["next_offset"] is not None:
                self.assertEqual(page["next_offset"], offset + len(page["text"]))
            offset = page["next_offset"]
        self.assertEqual("".join(pieces), text)

    def test_bad_lines_keep_numbers_and_safe_diagnostics(self):
        src = self.source.with_suffix(".jsonl")
        src.write_bytes(b'\nnull\n{"some":"PRIVATE"\n\xff\n{"wing":"demo","content":"fine","id":"a"}\n')
        report = import_drawers(src, apply=True, **self.options)
        self.assertNotIn("PRIVATE", str(report))
        self.assertEqual([(r["row"], r.get("reason"), r.get("detail")) for r in report["rows"]], [
            (2, "invalid_record", None), (3, "invalid_record", "invalid_json"),
            (4, "invalid_record", "invalid_utf8"), (5, None, None)])
        self.assertEqual(report["imported"], 1)

    def test_collection_constraints_apply_at_both_levels(self):
        variants = [{}, {"collection": "other"}, {"metadata": {"collection": "other"}},
                    {"collection": "local", "metadata": {"collection": "other"}},
                    {"metadata": {"collection": "local"}}, {"collection": None}]
        rows = [dict(id=str(i), wing="demo", content="ok", **v) for i, v in enumerate(variants)]
        self.source.write_text(json.dumps(rows), encoding="utf8")
        report = import_drawers(self.source, collection="local", apply=True, **self.options)
        self.assertEqual(report["imported"], 2)
        self.assertEqual([r["row"] for r in report["rows"] if r.get("reason") == "conflicting_collection"],
                         [2, 3, 4, 6])

    def test_group_manifest_warning_counts_groups_not_fragments(self):
        src = self.source.with_suffix(".db")
        with closing(sqlite3.connect(src)) as db:
            db.executescript("""
                CREATE TABLE collections(id, name);
                INSERT INTO collections VALUES(1, 'mempalace_drawers');
                CREATE TABLE documents(id, collection_id, document, metadata_json);
            """)
            for key, declaration in [("a", {}), ("b", {"chunks": 2}), ("c", {"chunk_ids": ["c0", "c1"]})]:
                for index in range(2):
                    meta = dict(wing="demo", parent_drawer_id=key, chunk_index=index)
                    if index == 1:
                        meta.update(declaration)
                    db.execute("INSERT INTO documents VALUES (?,1,?,?)",
                               (key + str(index), "part", json.dumps(meta)))
            db.execute("INSERT INTO documents VALUES ('solo',1,'plain',?)", (json.dumps({"wing": "demo"}),))
            db.commit()
        before = src.read_bytes()
        for apply in (False, True):
            report = import_drawers(src, apply=apply, **self.options)
            self.assertEqual(report["source"]["groups_without_manifest"], 1)
            self.assertEqual(report["total"], 4)
        self.assertEqual(src.read_bytes(), before)
