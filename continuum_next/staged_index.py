"""Временные строки живут только до закрытия одного соединения SQLite."""
from pathlib import Path
import sqlite3

from . import embeddings, search_index


def vector_profile(conn: sqlite3.Connection, workspace: str) -> list:
    if not embeddings._has_cache(conn):
        return []
    return list(conn.execute("SELECT model, COUNT(*) FROM search_vectors WHERE workspace=? "
                             "GROUP BY model ORDER BY model", (workspace,)))


def prepare(conn: sqlite3.Connection, workspace: str, read: search_index.Read, *,
            encoder_dir: Path | None) -> dict:
    writer = embeddings.Writer(conn, encoder_dir, staged=True) if encoder_dir is not None else None
    conn.execute("CREATE TEMP TABLE staged_events AS SELECT * FROM events WHERE workspace=?", (workspace,))
    conn.execute("CREATE TEMP TABLE staged_snapshots(workspace, task_id, version, retired, seq, checksum, packet)")
    conn.execute("CREATE TEMP TABLE staged_terms(workspace, token, task_id, in_title)")
    tasks = search_index._task_ids(conn, workspace)
    terms = 0
    for key in tasks:
        packet = read(key)
        snapshot, keys, title = search_index._projection(packet)
        conn.execute("INSERT INTO staged_snapshots VALUES(?,?,?,?,?,?,?)", snapshot)
        conn.executemany("INSERT INTO staged_terms VALUES(?,?,?,?)",
                         ((workspace, term, key, term in title) for term in sorted(keys)))
        terms += len(keys)
        if writer:
            writer.add(packet)
    result = dict(workspace=workspace, cursor=search_index._cursor(conn, workspace), tasks=len(tasks), terms=terms)
    if writer:
        result["encoder"] = {"fingerprint": writer.encoder.fingerprint, "vectors": writer.count}
    return result


def acquire(conn: sqlite3.Connection, workspace: str) -> bool:
    # Старый WAL-снимок нельзя повышать после чужого коммита. На первом этапе
    # изменялась только TEMP. После смены снимка всё проверяем под блокировкой.
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    # Сравниваем и дополнительные поля; при изменении схемы нужен новый снимок.
    columns = conn.execute("SELECT * FROM staged_events LIMIT 0").description
    if columns != conn.execute("SELECT * FROM events LIMIT 0").description:
        return False
    names = [column[0].replace('"', '""') for column in columns]
    changed = " OR ".join(f's."{name}" IS NOT e."{name}"' for name in names)
    # seq уникален. LEFT JOIN по ключу находит также исчезнувшие события
    # (e.seq IS NULL), не строя временное дерево EXCEPT из всех payload.
    return bool(conn.execute(f"""
        SELECT (SELECT COUNT(*) FROM staged_events) = (SELECT COUNT(*) FROM events WHERE workspace=?)
           AND NOT EXISTS (SELECT 1 FROM staged_events s LEFT JOIN events e ON e.seq=s.seq
                           WHERE {changed})
    """, (workspace,)).fetchone()[0])


def publish(conn: sqlite3.Connection, workspace: str, *, vectors: bool) -> None:
    search_index.ensure_schema(conn)
    embeddings.clear(conn, workspace)
    if vectors:
        embeddings.ensure_cache(conn)
        conn.execute("INSERT INTO search_vectors SELECT * FROM staged_vectors")
    for table in ("snapshots", "terms"):
        conn.execute(f"DELETE FROM search_{table} WHERE workspace=?", (workspace,))
        conn.execute(f"INSERT INTO search_{table} SELECT * FROM staged_{table}")
    # INSERT и DELETE помечают строки. Снимаем отметки только в конце того же коммита.
    conn.execute("DELETE FROM search_dirty WHERE workspace=?", (workspace,))
    search_index._seal(conn, workspace)
