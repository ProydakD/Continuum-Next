"""Формат событий, физический журнал и сверка проекций в одном снимке."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

_APP = 0x54365351  # T6SQ
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,31}")
FILTERS = ("scope", "key", "version", "conditions", "source", "source_version")
_EMPTY = b"\0" * 32

_SCHEMA = f"""
BEGIN IMMEDIATE;
PRAGMA application_id={_APP};
PRAGMA user_version=1;
CREATE TABLE events (
    rev INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    body TEXT NOT NULL,
    digest BLOB NOT NULL
);
CREATE TABLE nodes (
    birth INTEGER PRIMARY KEY REFERENCES events(rev),
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    UNIQUE (scope, key)
);
CREATE TABLE edges (
    child INTEGER NOT NULL REFERENCES nodes(birth),
    parent INTEGER NOT NULL REFERENCES nodes(birth),
    PRIMARY KEY (child, parent),
    CHECK (parent < child)
) WITHOUT ROWID;
CREATE INDEX children ON edges(parent, child);
CREATE TABLE observations (
    rev INTEGER PRIMARY KEY REFERENCES events(rev),
    node INTEGER NOT NULL REFERENCES nodes(birth),
    version TEXT NOT NULL,
    conditions TEXT NOT NULL,
    source TEXT NOT NULL,
    source_version TEXT NOT NULL,
    withdrawn INTEGER REFERENCES events(rev),
    CHECK (withdrawn IS NULL OR withdrawn > rev)
);
CREATE INDEX supports ON observations(node, version, conditions, rev, withdrawn);
CREATE INDEX contexts ON observations(version, conditions, node);
CREATE INDEX sources ON observations(source, source_version);
CREATE VIRTUAL TABLE documents USING fts5(body, content='events', content_rowid='rev');
CREATE TRIGGER documents_insert AFTER INSERT ON events BEGIN
    INSERT INTO documents(rowid,body) VALUES(new.rev,new.body);
END;
COMMIT;
"""


def initialize(db: sqlite3.Connection, app_id: int = _APP, schema: str = _SCHEMA) -> None:
    app = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    fresh = app == version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone()
    if not fresh and (app, version) != (app_id, 1):
        raise ValueError("not a matching T6 SQL/1 file")
    if fresh:
        db.execute("PRAGMA page_size=4096")
    if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
        raise RuntimeError("WAL required")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA wal_autocheckpoint=1000")
    for name, value in (("foreign_keys", 1), ("synchronous", 2),
                        ("page_size", 4096), ("wal_autocheckpoint", 1000)):
        if db.execute(f"PRAGMA {name}").fetchone()[0] != value:
            raise RuntimeError(f"unexpected {name}")
    if fresh:
        db.executescript(schema)


def encode(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def match_text(text: str) -> str:
    words = dict.fromkeys(re.findall(r"[^\W_]+", text, flags=re.UNICODE))
    return " OR ".join(f'"{word}"' for word in words)


def encode_event(event: dict) -> str:
    op = event.get("op")
    if op == "put":
        fields = {"op", "id", "payload", *FILTERS}
        if set(event) not in (fields, fields | {"requires"}):
            raise ValueError("invalid put fields")
        parents = event.get("requires", [])
        if not isinstance(parents, list) or len(parents) > 8:
            raise ValueError("invalid requires")
        identifiers = [event["id"], *(event[k] for k in FILTERS), *parents]
        if len(encode(event["payload"]).encode()) > 1024:
            raise ValueError("oversized payload")
    elif op == "withdraw":
        if set(event) != {"op", "id", "target", "reason"}:
            raise ValueError("invalid withdraw fields")
        reason = event["reason"]
        if not isinstance(reason, str) or not 1 <= len(reason) <= 128 or reason != reason.strip():
            raise ValueError("invalid reason")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", reason):
            raise ValueError("invalid control character")
        identifiers = [event["id"], event["target"]]
    else:
        raise ValueError("unknown event")
    if not all(isinstance(s, str) and _ID.fullmatch(s) for s in identifiers):
        raise ValueError("invalid identifier")
    if op == "put" and len(set(parents)) != len(parents):
        raise ValueError("duplicate prerequisite")
    return encode(event)


def chain(previous: bytes, body: str) -> bytes:
    return hashlib.sha256(previous + body.encode()).digest()


def head(db: sqlite3.Connection) -> tuple[int, bytes]:
    return db.execute("SELECT rev, digest FROM events ORDER BY rev DESC LIMIT 1").fetchone() or (0, _EMPTY)


def _verify(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError("audit: " + message)


def audit(db: sqlite3.Connection) -> None:
    """Сверить и SQLite, и каждый индексированный факт с журналом с первой ревизии."""
    _verify(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "integrity")
    _verify(not db.execute("PRAGMA foreign_key_check").fetchone(), "foreign keys")
    db.execute("INSERT INTO documents(documents,rank) VALUES('integrity-check',1)")
    nodes = {}
    edges = set()
    observations = {}
    digest = _EMPTY
    rows = db.execute("SELECT rev, id, body, digest FROM events ORDER BY rev")
    for number, (rev, event_id, body, stored) in enumerate(rows, 1):
        event = json.loads(body)
        digest = chain(digest, body)
        _verify(rev == number and stored == digest, f"chain at {rev}")
        _verify(encode_event(event) == body and event_id == event["id"], f"event at {rev}")
        if event["op"] == "withdraw":
            target = observations.get(event["target"])
            _verify(target is not None and target[-1] is None, f"withdraw at {rev}")
            target[-1] = rev
            continue
        scope, key, *coordinates = (event[k] for k in FILTERS)
        parents = event.get("requires", [])
        if (scope, key) not in nodes:
            for parent in parents:
                _verify((scope, parent) in nodes, f"parent at {rev}")
                edges.add((rev, nodes[scope, parent][0]))
            nodes[scope, key] = rev, parents
        birth, original = nodes[scope, key]
        _verify(parents == original and event_id not in observations, f"node at {rev}")
        observations[event_id] = [rev, birth, *coordinates, None]

    _verify(set(db.execute("SELECT birth, scope, key FROM nodes")) ==
            {(entry[0], *key) for key, entry in nodes.items()}, "nodes")
    _verify(set(db.execute("SELECT child, parent FROM edges")) == edges, "edges")
    rows = db.execute("SELECT rev, node, version, conditions, source, source_version, withdrawn "
                      "FROM observations ORDER BY rev")
    for expected in observations.values():
        _verify(rows.fetchone() == tuple(expected), "observation")
    _verify(rows.fetchone() is None, "extra observation")
