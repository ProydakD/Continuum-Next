"""Опыт 092. Два реальных соединения с WAL, 65 задач и две синтетические модели."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from continuum_next import ConflictError, Store, embeddings


def probe():
    started, release = Event(), Event()

    class Model:
        def __init__(self, path):
            self.fingerprint = (path / "fixture-version").read_text(encoding="utf-8")

        def encode(self, text):
            if self.fingerprint == "old" and not started.is_set():
                started.set()
                if not release.wait(30):
                    raise TimeoutError("probe did not release first writer")
            return sha256((self.fingerprint + text).encode()).digest() * 48

        def similarity(self, x, y):
            return float(x == y)

    with tempfile.TemporaryDirectory() as work, patch.object(embeddings, "load", side_effect=Model):
        directory = Path(work)
        path = directory / "publish.db"
        first = Store(path, actor="old-client", encoder_dir=directory)
        second = Store(path, actor="new-client", encoder_dir=directory)
        version = directory / "fixture-version"
        version.write_text("old", encoding="utf-8")
        for number in range(65):
            first.create_task(f"schema-{number}", "verify", "pending")
        ledger = first.audit()
        with ThreadPoolExecutor(1) as pool:
            previous = pool.submit(first.rebuild_index, staged=True)
            try:
                if not started.wait(10):
                    raise TimeoutError("first client did not start")
                version.write_text("new", encoding="utf-8")
                second.rebuild_index()
            finally:
                release.set()
            conflict = False
            try:
                previous.result(timeout=15)
            except ConflictError:
                conflict = True
        with closing(sqlite3.connect(path)) as conn:
            rows = conn.execute("SELECT model, COUNT(*) FROM search_vectors GROUP BY model").fetchall()
        try:
            cached = second.context("schema", semantic=True)["matches"]
        except embeddings.EncoderError:
            cached = None
        full = second.context("schema", semantic=True, full_scan=True)["matches"]
        return dict(conflict=conflict, cache=rows, unchanged=second.audit() == ledger,
                    identical=cached == full, hits=len(full))


if __name__ == "__main__":
    print(json.dumps(probe()))
