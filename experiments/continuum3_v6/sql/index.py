"""V: автономный индекс открытой проекции Worlds/1 и отбор целых оснований."""

from __future__ import annotations

from itertools import combinations
import json
from pathlib import Path
import sqlite3

from .storage import encode, initialize, match_text

_APP = 0x54365653
_SCHEMA = f"""
BEGIN IMMEDIATE;
PRAGMA application_id={_APP};
PRAGMA user_version=1;
CREATE TABLE snapshot(generation INTEGER NOT NULL);
INSERT INTO snapshot VALUES(0);
CREATE TABLE history(
    pos INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    field TEXT NOT NULL,
    version TEXT NOT NULL,
    env TEXT NOT NULL,
    text TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE INDEX exact ON history(source,field,version,env);
CREATE VIRTUAL TABLE words USING fts5(text,content='history',content_rowid='pos');
CREATE TABLE links(
    child TEXT NOT NULL REFERENCES history(id),
    parent TEXT NOT NULL,
    PRIMARY KEY (child,parent)
) WITHOUT ROWID;
CREATE INDEX reverse_links ON links(parent,child);
COMMIT;
"""
_INSERT = "INSERT INTO history(id,source,field,version,env,text,body) VALUES(?,?,?,?,?,?,?)"
_EXACT = ("SELECT pos,body FROM history "
          "WHERE source=? AND field=? AND version=? AND env=? ORDER BY pos")
_CLOSURE = """
WITH RECURSIVE needed(id) AS (
    VALUES(?)
    UNION
    SELECT parent FROM links JOIN needed ON child=needed.id
)
SELECT h.pos,h.body FROM needed LEFT JOIN history h ON h.id=needed.id ORDER BY h.pos
"""
_TOP = ("SELECT h.body FROM words JOIN history h ON h.pos=words.rowid "
        "WHERE words MATCH ? ORDER BY bm25(words),h.pos LIMIT ?")
_SCORE = "SELECT bm25(words) FROM words WHERE rowid=? AND words MATCH ?"


def _record(event: dict) -> tuple:
    return (event["id"], event["source"], event["field"], event["version"],
            event["env"], event["text"], encode(event))


def _terms(query: dict) -> tuple:
    return query["source"], query["field"], query["version"], query["env"]


def _links(event: dict):
    return ((event["id"], parent) for parent in dict.fromkeys(event["requires"]))


class SearchIndex:
    """Моментальный срез V, отдельный от событийного журнала Journal/1."""

    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(path, isolation_level=None)
        try:
            initialize(self.db, _APP, _SCHEMA)
        except BaseException:
            self.db.close()
            raise
        self._selection = None
        self._queries = 0
        self._rows = 0

    def __enter__(self) -> SearchIndex:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self.db.close()

    def build(self, events: list[dict]) -> None:
        """Начальный импорт видимого снимка целиком; не API единичной записи II."""
        with self.db as db:
            db.execute("BEGIN IMMEDIATE")
            if self._generation():
                raise ValueError("build needs an empty index")
            db.executemany(_INSERT, map(_record, events))
            db.executemany("INSERT INTO links VALUES(?,?)",
                           (link for event in events for link in _links(event)))
            db.execute("INSERT INTO words(words) VALUES('rebuild')")
            db.execute("UPDATE snapshot SET generation=1")

    def _generation(self) -> int:
        return self.db.execute("SELECT generation FROM snapshot").fetchone()[0]

    def _replace(self, event: dict) -> None:
        db = self.db
        old = db.execute("SELECT pos,text FROM history WHERE id=?", (event["id"],)).fetchone()
        if old is not None and old[1] != event["text"]:
            db.execute("INSERT INTO words(words,rowid,text) VALUES('delete',?,?)", old)
        pos = db.execute(_INSERT + " ON CONFLICT(id) DO UPDATE SET "
                         "source=excluded.source,field=excluded.field,version=excluded.version,"
                         "env=excluded.env,text=excluded.text,body=excluded.body RETURNING pos",
                         _record(event)).fetchone()[0]
        if old is None or old[1] != event["text"]:
            db.execute("INSERT INTO words(rowid,text) VALUES(?,?)", (pos, event["text"]))
        db.execute("DELETE FROM links WHERE child=?", (event["id"],))
        db.executemany("INSERT INTO links VALUES(?,?)", _links(event))
        db.execute("UPDATE snapshot SET generation=generation+1")

    def put(self, event: dict) -> None:
        with self.db as db:
            db.execute("BEGIN IMMEDIATE")
            self._replace(event)

    def withdraw(self, event_id: str) -> None:
        with self.db as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM history WHERE id=?", (event_id,)).fetchone()
            if not row:
                raise ValueError("missing event")
            self._replace(dict(json.loads(row[0]), active=False))

    def metrics(self) -> dict:
        return {"rows": self._rows, "queries": self._queries, "generation": self._generation()}

    def snapshot(self) -> list[dict]:
        rows = self.db.execute("SELECT body FROM history ORDER BY pos")
        return [json.loads(body) for (body,) in rows]

    def plans(self, query: dict) -> dict:
        tests = {"exact": (_EXACT, _terms(query)), "closure": (_CLOSURE, ("id",)),
                 "bm25": (_TOP, (match_text(query["text"]), 8)),
                 "hybrid": (_SCORE, (1, match_text(query["text"]))),
                 "reverse": ("SELECT child FROM links WHERE parent=?", ("id",))}
        return {key: [row[3] for row in self.db.execute("EXPLAIN QUERY PLAN " + sql, args)]
                for key, (sql, args) in tests.items()}

    def _fetch(self, sql: str, args: tuple) -> list:
        rows = self.db.execute(sql, args).fetchall()
        self._queries += 1
        self._rows += len(rows)
        return rows

    def _pin(self) -> None:
        self.db.execute("BEGIN")
        self._selection = self._fetch("SELECT generation FROM snapshot", ())[0][0]

    def candidates(self, query: dict) -> list[dict]:
        """Точные корни до фильтрации — для общего алгоритма на двух хранилищах."""
        with self.db:
            self._pin()
            return [json.loads(body) for _, body in self._fetch(_EXACT, _terms(query))]

    def read(self, ids: list[str]) -> list[dict]:
        """Не отправлять даже прежние активные записи при смене снимка."""
        with self.db as db:
            db.execute("BEGIN")
            generation = self._fetch("SELECT generation FROM snapshot", ())[0][0]
            if generation != self._selection:
                raise ValueError("stale selection")
            result = []
            for event_id in ids:
                row = self._fetch("SELECT body FROM history WHERE id=?", (event_id,))
                if not row:
                    raise KeyError(event_id)
                result.append(json.loads(row[0][0]))
            return result

    def _bundle(self, pos: int, root: dict, query: dict, variant: str) -> dict[int, dict]:
        if variant == "no_links":
            rows = [(pos, encode(root))]
        else:
            rows = self._fetch(_CLOSURE, (root["id"],))
        bundle = {}
        seen = set()
        for position, body in rows:
            if body is None:
                return {}
            entry = json.loads(body)
            if variant != "no_status" and not entry["active"]:
                return {}
            if (entry["version"], entry["env"]) != (query["version"], query["env"]):
                return {}
            if variant != "no_links" and not seen.issuperset(entry["requires"]):
                return {}  # нет основания в уже подтверждённом префиксе
            seen.add(entry["id"])
            bundle[position] = entry
        return bundle

    def choose(self, query: dict, variant: str = "exact", max_records: int = 8,
               max_bytes: int = 4096) -> list[str]:
        """[] означает явный отказ. Неизвестный вариант и отказ БД — ошибки."""
        if variant not in {"exact", "hybrid", "bm25", "no_status", "no_links", "no_run"}:
            raise ValueError("unknown variant")
        if query["need"] < 1 or max_records < 0 or max_bytes < 2:
            raise ValueError("invalid packing parameters")
        with self.db:
            self._pin()
            phrase = match_text(query["text"])
            if variant == "bm25":
                result = []
                if phrase:
                    for (body,) in self._fetch(_TOP, (phrase, max_records)):
                        packet = result + [json.loads(body)]
                        if len(encode(packet).encode()) <= max_bytes:
                            result = packet
                return [item["id"] for item in result]

            choices = []
            for pos, body in self._fetch(_EXACT, _terms(query)):
                root = json.loads(body)
                bundle = self._bundle(pos, root, query, variant)
                if not bundle or len(bundle) > max_records:
                    continue
                score = 0.0
                if variant == "hybrid" and phrase:
                    found = self._fetch(_SCORE, (pos, phrase))
                    if found:
                        score = found[0][0]
                choices.append((score, pos, root["run"], bundle))

            # Не отбрасываем равноправные пути: более короткая комбинация может
            # уложиться в лимит за счёт пересечения транзитивных оснований.
            best = []
            for roots in combinations(sorted(choices), query["need"]):
                if variant != "no_run" and len({row[2] for row in roots}) != len(roots):
                    continue
                packet = {}
                for _, _, _, bundle in roots:
                    packet.update(bundle)
                if len(packet) > max_records or (best and len(packet) >= len(best)):
                    continue
                records = [packet[key] for key in sorted(packet)]
                if len(encode(records).encode()) <= max_bytes:
                    best = [item["id"] for item in records]
                    if len(best) == query["need"]:
                        break
            return best
