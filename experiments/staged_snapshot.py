"""Граница WAL-снимка: рабочий прототип без изменения настоящего индекса."""
import json
from pathlib import Path
import sqlite3
import tempfile

from continuum_next import Store
from continuum_next.store import _workspace_heads


def trial(workspace, split):
    with tempfile.TemporaryDirectory() as work:
        source = Store(Path(work) / "trial.db", actor="view")
        source.create_task("Initial", "Read", "Save")
        second = Store(source.path, actor="writer")
        with source._tx() as conn:
            heads = _workspace_heads(conn, "lab")
            conn.execute("CREATE TEMP TABLE staged AS SELECT task_id FROM events WHERE workspace='lab'")
            second.create_task("During", "Read", "Save", workspace=workspace)
            if _workspace_heads(conn, "lab") != heads:
                raise ValueError("unstable snapshot")
            if split:
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
            try:
                # Нулевая запись нужна для запроса блокировки реального файла.
                conn.execute("DELETE FROM events WHERE 0")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY_SNAPSHOT:
                    raise
                return "busy_snapshot"
            if conn.execute("SELECT COUNT(*) FROM temp.staged").fetchone()[0] != 1:
                raise ValueError("temp stage lost")
            return "reject" if heads != _workspace_heads(conn, "lab") else "publish"


def measure():
    return {f"{workspace}_{mode}": trial(workspace, mode == "split")
            for workspace in ("lab", "other") for mode in ("upgrade", "split")}


if __name__ == "__main__":
    print(json.dumps(measure()))
