"""Временные строки живут только до закрытия одного соединения SQLite."""
import sqlite3

from . import embeddings, search_index


def prepare(conn: sqlite3.Connection, workspace: str, read: search_index.Read) -> dict:
    conn.execute("CREATE TEMP TABLE staged_events AS SELECT * FROM events WHERE workspace=?", (workspace,))
    conn.execute("CREATE TEMP TABLE staged_snapshots(workspace, task_id, version, retired, seq, checksum, packet)")
    conn.execute("CREATE TEMP TABLE staged_terms(workspace, token, task_id, in_title)")
    tasks = search_index._task_ids(conn, workspace)
    terms = 0
    for key in tasks:
        snapshot, keys, title = search_index._projection(read(key))
        conn.execute("INSERT INTO staged_snapshots VALUES(?,?,?,?,?,?,?)", snapshot)
        conn.executemany("INSERT INTO staged_terms VALUES(?,?,?,?)",
                         ((workspace, term, key, term in title) for term in sorted(keys)))
        terms += len(keys)
    return dict(workspace=workspace, cursor=search_index._cursor(conn, workspace), tasks=len(tasks), terms=terms)


def acquire(conn: sqlite3.Connection, workspace: str) -> bool:
    # Старый WAL-снимок нельзя повышать после чужого коммита. На первом этапе
    # изменялась только TEMP. После смены снимка всё проверяем под блокировкой.
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    # seq уникален. Одинаковое число строк плюс включение дают равенство обоих журналов.
    return bool(conn.execute("""
        SELECT (SELECT COUNT(*) FROM staged_events) = (SELECT COUNT(*) FROM events WHERE workspace=?)
           AND NOT EXISTS (SELECT * FROM staged_events EXCEPT SELECT * FROM events WHERE workspace=?)
    """, (workspace, workspace)).fetchone()[0])


def publish(conn: sqlite3.Connection, workspace: str) -> None:
    search_index.ensure_schema(conn)
    embeddings.clear(conn, workspace)
    for table in ("snapshots", "terms"):
        conn.execute(f"DELETE FROM search_{table} WHERE workspace=?", (workspace,))
        conn.execute(f"INSERT INTO search_{table} SELECT * FROM staged_{table}")
    # INSERT и DELETE помечают строки. Снимаем отметки только в конце того же коммита.
    conn.execute("DELETE FROM search_dirty WHERE workspace=?", (workspace,))
    search_index._seal(conn, workspace)
