"""Снимки и инкрементальная выдача без импорта движка, стенда или судьи."""

from __future__ import annotations

from collections import OrderedDict
import json
from pathlib import Path
import sqlite3

from .storage import FILTERS, audit, chain, encode, encode_event, head, initialize, match_text


# ID узла = ревизия его первой публикации. Все рёбра направлены назад.
# UNION (не UNION ALL) обходит общее основание ромба ровно один раз.
_DESCENDANTS = """
WITH RECURSIVE descendants(node) AS (
    VALUES(?)
    UNION
    SELECT child FROM edges JOIN descendants ON parent = node WHERE child <= ?
)
"""
_SUPPORT = """
WITH RECURSIVE ancestors(node) AS (
    VALUES(?)
    UNION
    SELECT parent FROM edges JOIN ancestors ON child = node
)
SELECT a.node, o.rev, e.id FROM ancestors a
LEFT JOIN observations o ON o.node=a.node AND o.version=? AND o.conditions=?
    AND o.rev<=? AND (o.withdrawn IS NULL OR o.withdrawn>?)
LEFT JOIN events e ON e.rev=o.rev
"""


class Journal:
    """События подтверждаются после COMMIT. Один файл задаёт одну ветвь."""

    def __init__(self, path: str | Path, *, cache_size: int = 128):
        if type(cache_size) is not int or cache_size < 0:
            raise ValueError("invalid cache_size")
        db = sqlite3.connect(path, isolation_level=None)
        try:
            initialize(db)
        except BaseException:
            db.close()
            raise
        self._db = db
        self._cache = OrderedDict()
        self._cache_limit = cache_size
        self._stats = dict(hits=0, misses=0, evictions=0, invalidations=0, external=0,
                           historical=0, disabled=0, missing=0)
        self._snapshot = None

    @property
    def db(self) -> sqlite3.Connection:
        return self._db

    def cache_info(self) -> dict:
        return {**self._stats, "capacity": self._cache_limit, "size": len(self._cache)}

    def __enter__(self) -> Journal:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._cache.clear()
        self._db.close()

    def _head(self) -> tuple[int, bytes]:
        current = head(self._db)
        if current != self._snapshot:  # изменение другим соединением
            self._stats["external"] += len(self._cache)
            self._cache.clear()
            self._snapshot = current
        return current

    def _invalidate(self, node: int, rev: int) -> None:
        if self._cache:
            affected = {n for (n,) in self._db.execute(
                _DESCENDANTS + "SELECT node FROM descendants", (node, rev)
            )}
            for key in list(self._cache):
                if key[0] in affected:
                    self._stats["invalidations"] += 1
                    del self._cache[key]

    def _put(self, event: dict, rev: int) -> None:
        db = self._db
        scope, key, *coordinates = (event[k] for k in FILTERS)
        parents = event.get("requires", [])
        row = db.execute("SELECT birth FROM nodes WHERE scope=? AND key=?", (scope, key)).fetchone()
        if row:
            node = row[0]
            original = db.execute("SELECT body FROM events WHERE rev=?", row).fetchone()[0]
            if parents != json.loads(original).get("requires", []):
                raise ValueError("changed prerequisites")
            self._invalidate(node, rev)
        else:
            node = rev
            db.execute("INSERT INTO nodes VALUES(?,?,?)", (node, scope, key))
            for parent in parents:
                row = db.execute("SELECT birth FROM nodes WHERE scope=? AND key=? AND birth<?",
                                 (scope, parent, rev)).fetchone()
                if not row:
                    raise ValueError("unknown prerequisite")
                db.execute("INSERT INTO edges VALUES(?,?)", (node, row[0]))
        db.execute("INSERT INTO observations VALUES(?,?,?,?,?,?,NULL)", (rev, node, *coordinates))

    def _withdraw(self, event: dict, rev: int) -> None:
        row = self._db.execute(
            "SELECT o.rev, o.node FROM observations o JOIN events e USING(rev) "
            "WHERE e.id=? AND o.withdrawn IS NULL", (event["target"],)
        ).fetchone()
        if not row:
            raise ValueError("no active observation")
        self._db.execute("UPDATE observations SET withdrawn=? WHERE rev=?", (rev, row[0]))
        self._invalidate(row[1], rev)

    def _commit(self) -> None:
        self._db.execute("COMMIT")

    def apply(self, event: dict) -> dict:
        body = encode_event(event)
        with self._db as db:
            db.execute("BEGIN IMMEDIATE")
            rev, digest = self._head()
            old = db.execute("SELECT rev, body FROM events WHERE id=?", (event["id"],)).fetchone()
            if old:
                if old[1] != body:
                    raise ValueError("event ID reused")
                db.rollback()
                return {"rev": old[0], "repeated": True}
            rev += 1
            digest = chain(digest, body)
            db.execute("INSERT INTO events VALUES(?,?,?,?)", (rev, event["id"], body, digest))
            if event["op"] == "put":
                self._put(event, rev)
            else:
                self._withdraw(event, rev)
            self._commit()
            self._snapshot = rev, digest
        return {"rev": rev, "repeated": False}

    def _history(self, request: dict, rev: int) -> list[dict]:
        terms = ["o.rev<=?"]
        params = [rev]
        for field in FILTERS:
            if field in request:
                terms.append(f"{field}=?")
                params.append(request[field])
        if request["op"] == "facts":
            terms.append("(withdrawn IS NULL OR withdrawn>?)")
            params.append(rev)
        rows = self._db.execute(
            "SELECT o.rev, e.body, o.withdrawn FROM observations o "
            "JOIN nodes n ON n.birth=o.node JOIN events e ON e.rev=o.rev "
            "WHERE " + " AND ".join(terms) + " ORDER BY o.rev", params
        )
        return [{"event": json.loads(body), "rev": r, "withdrawn": w if w and w <= rev else None}
                for r, body, w in rows]

    def _evaluate(self, node: int, version: str, conditions: str, rev: int) -> tuple:
        basis = []
        blocked = False
        for ancestor, observation, event_id in self._db.execute(
            _SUPPORT, (node, version, conditions, rev, rev)
        ):
            if observation is not None:
                basis.append((observation, event_id))
            elif ancestor == node:
                active = self._db.execute(
                    "SELECT 1 FROM observations WHERE node=? AND rev<=? "
                    "AND (withdrawn IS NULL OR withdrawn>?) LIMIT 1", (node, rev, rev)
                ).fetchone()
                return ("context" if active else "withdrawn"), ()
            else:
                blocked = True
        if blocked:
            return "prerequisite", ()
        return None, tuple(sorted(basis))

    def _select(self, request: dict, key: str, rev: int, current: bool) -> dict:
        row = self._db.execute("SELECT birth FROM nodes WHERE scope=? AND key=? AND birth<=?",
                               (request["scope"], key, rev)).fetchone()
        if row is None:
            self._stats["missing"] += 1
            return {"key": key, "action": "exclude", "reason": "missing", "basis": []}
        index = row[0], request["version"], request["conditions"]
        if current and index in self._cache:
            self._stats["hits"] += 1
            self._cache.move_to_end(index)
            reason, basis = self._cache[index]
        else:
            category = "historical" if not current else "misses" if self._cache_limit else "disabled"
            self._stats[category] += 1
            reason, basis = self._evaluate(*index, rev)
            if current and self._cache_limit:
                self._cache[index] = reason, basis
                if len(self._cache) > self._cache_limit:
                    self._stats["evictions"] += 1
                    self._cache.popitem(last=False)
        return {"key": key, "action": "recheck" if reason else "use", "reason": reason,
                "basis": [{"id": event_id, "rev": r} for r, event_id in basis]}

    def search(self, text: str, *, scope: str, version: str, conditions: str,
               max_records: int = 8, max_bytes: int = 4096) -> list[dict]:
        """IV: сначала полные основания наиболее близких по BM25 наблюдений."""
        expression = match_text(text)
        if not expression:
            return []
        request = dict(scope=scope, version=version, conditions=conditions)
        result = []
        with self._db as db:
            db.execute("BEGIN")
            latest, _ = self._head()
            keys = db.execute(
                "SELECT n.key FROM documents d JOIN observations o ON o.rev=d.rowid "
                "JOIN nodes n ON n.birth=o.node "
                "WHERE documents MATCH ? AND n.scope=? AND o.version=? AND o.conditions=? "
                "AND o.withdrawn IS NULL ORDER BY bm25(documents),o.rev DESC",
                (expression, scope, version, conditions)
            )
            included = set()
            for key in dict.fromkeys(k for (k,) in keys):
                row = self._select(request, key, latest, True)
                pending = [item["rev"] for item in row["basis"] if item["rev"] not in included]
                if not pending or len(included) + len(pending) > max_records:
                    continue
                packet = [json.loads(db.execute("SELECT body FROM events WHERE rev=?", (rev,))
                                     .fetchone()[0]) for rev in pending]
                if len(encode(result + packet).encode()) <= max_bytes:
                    result.extend(packet)
                    included.update(pending)
        return result

    def query(self, request: dict) -> dict:
        op = request["op"]
        with self._db as db:
            db.execute("BEGIN")
            latest, _ = self._head()
            rev = request.get("at", latest)
            after = request.get("after", 0)
            if not 0 <= after <= rev <= latest or request.get("cursor", latest) != latest:
                return {"rev": latest, "error": "stale_cursor"}
            if op == "audit":
                if rev != latest:
                    raise ValueError("audit requires current head")
                audit(db)
                return {"rev": latest, "ok": True}
            if op == "changes":
                limit = request.get("limit", 20)
                if type(limit) is not int or not 1 <= limit <= 100:
                    raise ValueError("invalid limit")
                end = min(rev, after + limit)
                rows = db.execute("SELECT body FROM events WHERE rev>? AND rev<=? ORDER BY rev",
                                  (after, end))
                return {"rev": rev, "events": [json.loads(body) for (body,) in rows],
                        "next": end if end < rev else None}
            if op in ("history", "facts"):
                return {"rev": rev, "rows": self._history(request, rev)}
            if op == "select":
                return {"rev": rev, "rows": [
                    self._select(request, key, rev, rev == latest) for key in request["keys"]
                ]}
            if op == "impact":
                row = db.execute("SELECT birth FROM nodes WHERE scope=? AND key=? AND birth<=?",
                                 (request["scope"], request["key"], rev)).fetchone()
                if row is None:
                    return {"rev": rev, "keys": []}
                keys = db.execute(_DESCENDANTS + "SELECT key FROM descendants JOIN nodes "
                                  "ON birth=node WHERE birth<>? ORDER BY key", (row[0], rev, row[0]))
                return {"rev": rev, "keys": [key for (key,) in keys]}
            raise ValueError("unknown query")
