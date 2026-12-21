import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from continuum_next import IntegrityError, Store, mempalace_import
from continuum_next.display import render_context
from continuum_next.mempalace_import import import_drawers
from continuum_next.privacy import contains_secret
from tools.export_mempalace import export_drawers


def drawer(key="orders.42", content="Запрос quantity возвращал строку", **more):
    return {"drawer_id": key, "content": content, "wing": "orders", "room": "contracts", **more}


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "архив #1.jsonl"
        self.target = self.root / "отдельно #2" / "notes.sqlite3"
        self.working = self.root / "current.db"
        self.options = dict(wing="orders", workspace="shop", target=self.target, working_db=self.working)

    def transfer(self, **kw):
        report = import_drawers(self.source, **(self.options | kw))
        self.assertEqual(report["total"], len(report["rows"]))
        self.assertEqual(report["total"], sum(report[k] for k in ("planned", "imported", "skipped", "rejected")))
        return report

    def snapshot(self, *records):
        self.source.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    def test_cli_preview_apply_and_retry(self):
        fixture = Path(__file__).resolve().parents[1] / "examples" / "mempalace.jsonl"
        initial = fixture.read_bytes()
        self.source.write_bytes(initial)

        def run(*extra, expected=0):
            p = subprocess.run([sys.executable, "-B", "-m", "continuum_next", "--workspace", "shop",
                                "--db", str(self.working), "--json", "import-mempalace", str(self.source),
                                "--wing", "orders", *extra], capture_output=True, encoding="utf8", timeout=20)
            self.assertEqual(p.returncode, expected, p.stderr)
            self.assertNotIn("Traceback", p.stderr)
            return json.loads(p.stdout) if not expected else p.stderr

        target = ["--target", str(self.target)]
        preview = run(*target)
        self.assertEqual((preview["total"], preview["planned"], preview["skipped"], preview["rejected"]), (5, 2, 2, 1))
        self.assertEqual(preview["missing"], {"source": 1})
        self.assertEqual(preview["rows"][3], {"row": 4, "status": "skipped", "reason": "other_wing"})
        self.assertNotIn("quantity", str(preview))
        self.assertFalse(self.target.parent.exists())
        run("--apply", expected=2)
        self.assertIn("--expect-sha256", run(*target, "--apply", expected=2))
        run(*target, "--apply", "--expect-sha256", "0" * 64, expected=2)
        self.assertFalse(self.target.exists())
        args = [*target, "--apply", "--expect-sha256", preview["sha256"]]
        imported = run(*args)
        self.assertEqual((imported["imported"], imported["audit"]["tasks"]), (2, 2))
        self.assertFalse(self.working.exists())
        before = self.target.read_bytes()
        self.assertEqual(run(*target)["planned"], 0)
        self.assertEqual(self.target.read_bytes(), before)
        again = run(*args)
        self.assertEqual((again["imported"], again["skipped"], again["rejected"]), (0, 4, 1))
        self.assertEqual(again["audit"], imported["audit"])
        self.assertEqual(self.source.read_bytes(), initial)
        store = Store(self.target)
        card, = store.context("quantity", "shop")["matches"]
        self.assertEqual(card["task_id"], imported["rows"][0]["task_id"])
        self.assertEqual(card["origin"]["source"], "docs/orders-v1.md")
        self.assertEqual(card["origin"]["date"], "2026-03-05T10:00:00Z")
        self.assertEqual(card["conclusions"], [])
        self.assertEqual(card["claims"][0]["state"], "proposed")
        self.assertFalse(card["claims"][0]["usable"])
        self.assertEqual(store.context("quantity", "another")["matches"], [])
        self.assertEqual(store.bootstrap("shop")["tasks"], [])
        self.assertEqual(store.audit("shop"), imported["audit"])

    def test_scope_and_destination_fail_closed(self):
        self.snapshot(drawer())
        with self.assertRaises(ValueError):
            self.transfer(apply=True, target=self.working)
        self.assertFalse(self.working.exists())
        other = self.root / "working.db"
        Store(other).create_task("Обычная задача", "Цель", "Тест")
        before = other.read_bytes()
        with self.assertRaises(IntegrityError):
            self.transfer(apply=True, target=other)
        self.assertEqual(other.read_bytes(), before)
        self.transfer(apply=True)
        for options in ({"wing": "Orders"}, {"workspace": "other"}, {"collection": "other"}):
            with self.assertRaises(IntegrityError):
                self.transfer(apply=True, **options)
        link = self.root / "alias.sqlite3"
        os.link(self.target, link)
        with self.assertRaises(ValueError):
            self.transfer(apply=True, target=link)
        link.unlink()
        Store(self.target).create_task("Новая задача", "Не архив", "Тест", "shop")
        with self.assertRaises(IntegrityError):
            self.transfer(apply=True)

    def test_incomplete_archives_and_oversized_input_are_refused(self):
        self.snapshot(drawer(content="z" * 1500 + "\n"))
        row, = self.transfer(apply=True)["rows"]
        store = Store(self.target)
        task = store.get_task(row["task_id"], "shop")
        store.reopen_task(task["id"], "Ручной пересмотр", "Сверить", "shop", expected_revision=task["revision"])
        with self.assertRaisesRegex(IntegrityError, "незакрытые"):
            self.transfer()
        with patch.object(mempalace_import, "MAX_BYTES", 100), self.assertRaisesRegex(ValueError, "64 МиБ"):
            self.transfer()

    def test_long_origin_is_renderable_in_small_context_and_complete_in_handoff(self):
        source = "docs/" + "x" * 2500
        self.snapshot(drawer(source_file=source))
        task = self.transfer(apply=True)["rows"][0]["task_id"]
        store = Store(self.target)
        context = store.context("quantity", "shop", max_bytes=2048)
        self.assertTrue(context["truncated"])
        self.assertEqual(context["matches"][0]["origin"]["id"], "orders.42")
        self.assertIn("MemPalace", render_context(context))
        self.assertEqual(store.handoff(task, "shop")["task"]["origin"]["source"], source)
        self.assertEqual(context, store.context("quantity", "shop", max_bytes=2048, full_scan=True))
        store.rebuild_index("shop")
        self.assertEqual(context, store.context("quantity", "shop", max_bytes=2048))

    def test_json_long_notes_are_verbatim_and_never_accepted(self):
        self.source = self.source.with_suffix(".json")
        content = ("Вложение: клиенты заказов 📦\n" * 1500) + "Конец."
        note = drawer(content=content, chunks=2, chunk_ids=["left", "right"],
                      metadata={"wing": "orders", "room": "contracts", "source_file": "orders.md",
                                "filed_at": "2026-06-05", "content_date": "2026-03-01",
                                "line_start": 19, "line_end": 20})
        self.source.write_text(json.dumps([note], ensure_ascii=False), encoding="utf-8-sig")
        report = self.transfer(apply=True)
        row, = report["rows"]
        packet = Store(self.target).handoff(row["task_id"], "shop")
        self.assertGreater(packet["task"]["revision"], 3)
        self.assertEqual(packet["task"]["origin"], row["origin"])
        self.assertEqual(row["origin"]["sha256"], sha256(content.encode()).hexdigest())
        self.assertEqual(row["origin"]["chunk_ids"], ["left", "right"])
        self.assertEqual(row["origin"]["content_date"], "2026-03-01")
        self.assertEqual("".join(c["text"] for c in packet["claims"]), content)
        self.assertTrue(all(c["state"] == "proposed" for c in packet["claims"]))
        self.assertEqual(packet["evidence"], [])

    def test_explicit_chunk_bounds_do_not_discard_independent_source_offsets(self):
        self.snapshot(drawer("orphan", chunks=1, chunk_index=1),
                      drawer("conflict", chunks=1, metadata={"chunks": True}),
                      drawer("partial", chunks=2, chunk_index=0, parent_drawer_id="parent"),
                      drawer("whole", chunks=1, chunk_index=0),
                      drawer("mined", metadata={"chunk_index": 17, "source_file": "orders.md"}))
        report = self.transfer(apply=True)
        self.assertEqual((report["imported"], report["rejected"]), (2, 3))
        self.assertEqual([r["reason"] for r in report["rows"][:3]],
                         ["invalid_chunk_index", "conflicting_chunks", "incomplete_drawer"])
        self.assertEqual([r["origin"]["chunk_index"] for r in report["rows"][3:]], [0, 17])
        self.assertEqual(self.transfer(apply=True)["audit"], report["audit"])

    def test_ambiguous_ids_missing_data_and_incremental_retry(self):
        self.snapshot(drawer("a"), drawer("b"), drawer("c"), drawer("c", "другой текст"),
                      drawer("d", metadata={"wing": "other"}), drawer("e", date="2026-02-31"))
        report = self.transfer(apply=True)
        self.assertEqual((report["imported"], report["rejected"]), (2, 4))
        self.assertEqual(report["rows"][1]["same_content_as"], "a")
        self.assertEqual([r["reason"] for r in report["rows"][2:]],
                         ["id_conflict", "id_conflict", "conflicting_wing", "invalid_date"])
        self.snapshot(drawer("a"), drawer("b", "Изменение"), drawer("c", "Другой текст"))
        again = self.transfer(apply=True)
        self.assertEqual((again["imported"], again["skipped"], again["rejected"]), (1, 1, 1))
        self.assertEqual(again["rows"][1]["reason"], "id_conflict")
        self.assertEqual(again["audit"]["tasks"], 3)
        self.assertEqual(again["rows"][0]["task_id"], report["rows"][0]["task_id"])
        self.assertEqual(Store(self.target).context("Изменение", "shop")["matches"], [])

    def test_invalid_or_sensitive_data_is_not_echoed_or_imported(self):
        self.snapshot(drawer("secret", "api_key = " + "x" * 25),
                      drawer("config", source_file="services/.env.local"), drawer("empty", ""),
                      drawer("huge", "a" * 100001), drawer("ambiguous", chunks=2, chunk_ids=["a"]),
                      drawer("surrogate", "\ud800"), drawer("case", wing="Orders"))
        with self.source.open("a", encoding="utf8") as f:
            f.write('{"wing":"orders","wing":"other"}\n\n[bad]\n')
        report = self.transfer(apply=True)
        self.assertEqual((report["total"], report["rejected"], report["skipped"]), (9, 8, 1))
        self.assertFalse(self.target.exists())
        self.assertNotIn("x" * 25, str(report))
        self.assertNotIn(".env.local", str(report))
        self.assertEqual(report["rows"][0]["reason"], "sensitive_data")

    def test_source_change_rolls_back_whole_batch_even_for_existing_target(self):
        save = mempalace_import._save

        def mutate(*args):
            key = save(*args)
            self.snapshot(drawer("edited"))
            return key

        self.snapshot(drawer())
        with patch.object(mempalace_import, "_save", mutate), self.assertRaises(IntegrityError):
            self.transfer(apply=True)
        self.assertFalse(self.target.exists())
        before = self.transfer(apply=True)["audit"]
        self.snapshot(drawer("two"), drawer("three"))
        with patch.object(mempalace_import, "_save", mutate), self.assertRaises(IntegrityError):
            self.transfer(apply=True)
        self.assertEqual(Store(self.target).audit("shop"), before)

    def test_filter_examples(self):
        for value in ("Authorization: Bearer " + "x" * 25, "-----BEGIN PRIVATE KEY-----",
                      "postgresql://test:example@localhost/db", '{"api_key":"example"}', "GITHUB_TOKEN=testvalue",
                      "services/.env:12", "ghp_" + "X" * 32):
            with self.subTest(value=value):
                self.assertTrue(contains_secret(value))
        for value in ("Замена API key после обновления", "token=$TOKEN", "password=<password>",
                      "token count: 318", "sha256:" + "f" * 64):
            self.assertFalse(contains_secret(value))


class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.db = base / "копия #1.sqlite3"
        self.output = base / "notes.jsonl"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("""
                CREATE TABLE collections (id INTEGER, name TEXT);
                INSERT INTO collections VALUES(1, 'mempalace_drawers');
                CREATE TABLE documents (id TEXT, collection_id INTEGER, document TEXT, metadata_json TEXT);
            """)
            for key, text, wing, extra in [
                ("other", "Другой проект", "users", {}),
                ("chunk-b", "версия", "orders", {"parent_drawer_id": "original", "chunk_index": 1}),
                ("chunk-a", "Старая ", "orders", {"parent_drawer_id": "original", "chunk_index": 0}),
                ("hidden", "password=example", "orders", {}),
            ]:
                info = {"wing": wing, "room": "api", "filed_at": "2026-01-03", "source_file": "api.md", **extra}
                conn.execute("INSERT INTO documents VALUES (?,1,?,?)", (key, text, json.dumps(info)))
            conn.commit()

    def test_reassemble_without_modifying_input_or_leaking_other_wings(self):
        before = self.db.read_bytes()
        result = export_drawers(self.db, wing="orders", output=self.output)
        self.assertEqual((result["physical_rows"], result["drawers"], result["rejected"]), (3, 2, 1))
        self.assertEqual(result["input_sha256"], sha256(before).hexdigest())
        self.assertEqual(self.db.read_bytes(), before)
        text = self.output.read_text(encoding="utf-8")
        self.assertNotIn("password", text)
        self.assertNotIn("Другой", text)
        self.assertIn("Старая версия", text)
        preview = import_drawers(self.output, wing="orders", workspace="shop")
        self.assertEqual(preview["sha256"], result["sha256"])
        self.assertEqual(preview["rows"][1]["origin"]["chunk_ids"], ["chunk-a", "chunk-b"])
        self.assertEqual(preview["rejected"], 1)
        direct = import_drawers(self.db, wing="orders", workspace="shop")
        self.assertEqual(direct["rows"], preview["rows"])
        self.assertEqual(direct["sha256"], result["input_sha256"])
        self.assertEqual(self.db.read_bytes(), before)
        with self.assertRaises(FileExistsError):
            export_drawers(self.db, wing="orders", output=self.output)

    def test_busy_or_unrecognized_snapshot_and_alias_rejected(self):
        params = dict(wing="orders", workspace="shop")
        with self.assertRaisesRegex(ValueError, "совпадать"):
            import_drawers(self.db, **params, apply=True, target=self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("BEGIN EXCLUSIVE")
            with self.assertRaisesRegex(ValueError, "занят|закрытая"):
                import_drawers(self.db, **params)
            conn.rollback()
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("SELECT COUNT(*) FROM documents").fetchone()
            with self.assertRaisesRegex(ValueError, "WAL"):
                import_drawers(self.db, **params)
        alias = self.db.with_name("alias.sqlite")
        os.link(self.db, alias)
        with self.assertRaisesRegex(ValueError, "без ссылок"):
            import_drawers(alias, **params)
        alias.unlink()
        other = self.db.with_name("unrelated.db")
        Store(other)
        with self.assertRaisesRegex(ValueError, "формат MemPalace"):
            import_drawers(other, **params)
        self.assertFalse(self.output.exists())

    def test_fail_closed_on_uncheckpointed_file_and_gaps(self):
        wal = Path(str(self.db) + "-wal")
        wal.touch()
        with self.assertRaisesRegex(ValueError, "WAL"):
            export_drawers(self.db, wing="orders", output=self.output)
        wal.unlink()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("DELETE FROM documents WHERE id='chunk-a'")
            conn.commit()
        with self.assertRaisesRegex(ValueError, "пропуск"):
            export_drawers(self.db, wing="orders", output=self.output)
        self.assertFalse(self.output.exists())

    def test_declared_chunk_count_and_order_survive_sqlite_grouping(self):
        target = self.db.with_name("archive.sqlite3")
        options = dict(wing="orders", workspace="shop", target=target, apply=True)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE documents SET metadata_json=json_set(metadata_json, '$.chunks', 3) "
                         "WHERE id IN ('chunk-a', 'chunk-b')")
            conn.commit()
        before = self.db.read_bytes()
        with self.assertRaisesRegex(ValueError, "число фрагментов"):
            import_drawers(self.db, **options)
        with self.assertRaisesRegex(ValueError, "число фрагментов"):
            export_drawers(self.db, wing="orders", output=self.output)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(target.exists())
        self.assertFalse(self.output.exists())

        # Указатель может быть записан только на первой части.
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE documents SET metadata_json=json_remove(metadata_json, '$.chunks') "
                         "WHERE id='chunk-b'")
            conn.execute("UPDATE documents SET metadata_json=json_set(metadata_json, '$.chunks', 2, "
                         "'$.chunk_ids', json_array('chunk-a','chunk-b')) WHERE id='chunk-a'")
            conn.commit()
        report = import_drawers(self.db, **options)
        self.assertEqual(report["rows"][1]["origin"]["chunk_ids"], ["chunk-a", "chunk-b"])
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE documents SET metadata_json=json_set(metadata_json, '$.chunk_ids', "
                         "json_array('chunk-b','chunk-a')) WHERE id='chunk-a'")
            conn.commit()
        with self.assertRaisesRegex(ValueError, "порядок фрагментов"):
            import_drawers(self.db, **options)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE documents SET metadata_json=json_remove(metadata_json, '$.chunk_ids') "
                         "WHERE id='chunk-a'")
            conn.execute("UPDATE documents SET document='' WHERE id='chunk-b'")
            conn.commit()
        with self.assertRaisesRegex(ValueError, "пустой фрагмент"):
            import_drawers(self.db, **options)
        self.assertEqual(Store(target).audit("shop"), report["audit"])
