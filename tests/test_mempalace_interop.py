"""Необязательная проверка обмена через настоящий MemPalace в отдельном временном профиле."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from continuum_next import Store
from continuum_next.mempalace_import import import_drawers

_CREATE = """
import json
import os
from pathlib import Path
import sys

def offline(event, args):
    if event == "socket.connect":
        raise RuntimeError("offline test")

sys.addaudithook(offline)
from mempalace.palace import get_collection
from mempalace.backends.registry import reset_backends

backend = os.environ["MEMPALACE_BACKEND"]
path = os.environ["MEMPALACE_PALACE_PATH"]
db = get_collection(path, collection_name="mempalace_drawers", create=True, backend=backend)
meta = dict(wing="orders", room="api", source_file="orders.md", filed_at="2026-03-05T10:00:00Z")
db.add(ids=["d2", "d1", "other", "memo"],
       documents=["type.", "Previous quantity ", "Another wing.", "Last run used v1."],
       metadatas=[dict(meta, parent_drawer_id="parts", chunk_index=i, chunks=2) for i in [1, 0]]
                 + [dict(meta, wing="other", parent_drawer_id="incomplete", chunk_index=0, chunks=2),
                    dict(meta, chunk_index=17)],
       embeddings=[[1.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 0.0]])
assert db.count() == 4
from mempalace.mcp_server import tool_get_drawer

records = [tool_get_drawer(key) for key in ("parts", "memo")]
assert [r.get("content") for r in records] == ["Previous quantity type.", "Last run used v1."], records
Path("actual.json").write_text(json.dumps(records), encoding="utf-8")
reset_backends()
"""


@unittest.skipUnless(importlib.util.find_spec("mempalace") and importlib.util.find_spec("chromadb"),
                     "для проверки реального формата нужен Python с MemPalace и ChromaDB")
class InteropTests(unittest.TestCase):
    def test_isolated_palace_matches_full_mcp_records(self):
        for backend in ("chroma", "sqlite_exact"):
            with self.subTest(backend=backend), tempfile.TemporaryDirectory() as work:
                root = Path(work).resolve()
                palace = root / "palace"
                env = {k: v for k, v in os.environ.items()
                       if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "LANG")}
                env.update(HOME=str(root), USERPROFILE=str(root), MEMPALACE_PALACE_PATH=str(palace),
                           MEMPALACE_BACKEND=backend, ANONYMIZED_TELEMETRY="False", HF_HUB_OFFLINE="1")
                child = subprocess.run([sys.executable, "-I", "-B", "-c", _CREATE], env=env, cwd=root,
                                       capture_output=True, timeout=60)
                self.assertEqual(child.returncode, 0, child.stderr.decode("utf8", errors="replace"))
                db = palace / (backend + ".sqlite3")
                # MemPalace 3.12 sqlite_exact может оставить данные в WAL после
                # остановки процесса. Проверяем отказ и закрываем только фикстуру.
                if Path(str(db) + "-wal").exists():
                    with self.assertRaisesRegex(ValueError, "WAL"):
                        import_drawers(db, wing="orders", workspace="shop")
                    conn = sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)
                    try:
                        self.assertEqual(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
                    finally:
                        conn.close()
                before = db.read_bytes()
                with self.assertRaisesRegex(ValueError, "число фрагментов"):
                    import_drawers(db, wing="other", workspace="shop")
                export = root / "orders.jsonl"
                result = subprocess.run([sys.executable, "-B", "tools/export_mempalace.py", str(db),
                                         "--wing", "orders", "--output", str(export)],
                                        capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                summary = json.loads(result.stdout)
                self.assertEqual(summary["backend"], backend)
                self.assertEqual((summary["physical_rows"], summary["drawers"], summary["rejected"]), (3, 2, 0))
                target = root / "archive.sqlite3"
                args = dict(wing="orders", workspace="shop", target=target, apply=True)
                files = set(palace.iterdir())
                cmd = [sys.executable, "-B", "-m", "continuum_next", "--workspace", "shop", "--json",
                       "import-mempalace", str(db), "--wing", "orders", "--target", str(target)]
                preview = json.loads(subprocess.check_output(cmd, timeout=20))
                self.assertFalse(target.exists())
                self.assertEqual(preview["sha256"], summary["input_sha256"])
                self.assertEqual(preview["planned"], 2)
                first = json.loads(subprocess.check_output(
                    [*cmd, "--apply", "--expect-sha256", preview["sha256"]], timeout=20))
                self.assertEqual(first["imported"], 2)
                self.assertEqual(set(palace.iterdir()), files)
                self.assertEqual(import_drawers(export, **args)["skipped"], 2)
                again = import_drawers(root / "actual.json", **args)
                self.assertEqual((again["imported"], again["skipped"], again["rejected"]), (0, 2, 0))
                self.assertEqual(first["audit"], again["audit"])
                self.assertEqual(db.read_bytes(), before)
                match, = Store(target).context("quantity", "shop")["matches"]
                self.assertEqual(match["origin"]["id"], "parts")
                self.assertFalse(match["claims"][0]["usable"])
