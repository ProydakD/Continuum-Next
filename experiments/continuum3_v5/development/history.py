"""Сопоставимая история: прошлые изменения, не утверждения о текущем дереве."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from time import perf_counter_ns

from .. import memory, sql


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return sha256(wire(value)).hexdigest()


def events(task):
    """Версия относится ко всему доступному префиксу, не к исследуемой правке."""
    version = "prefix:" + digest(task["history"])[:20]
    for i, record in enumerate(task["history"]):
        yield dict(op="put", id=f"event.{i}", key=f"past.{i}", source="git",
                   scope=task["family"], version=version, conditions="history",
                   source_version=record["evidence"][:28], payload=record)


def bm25(observations, requirement):
    # Отдельный индекс ранжирования SQL, без знания нужной пробы и без отсечения строк.
    keywords = sorted(set(re.findall(r"[a-z0-9_]+", requirement.lower())))
    expression = " OR ".join('"' + word + '"' for word in keywords)
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE notes USING fts5(body, tokenize='porter unicode61')")
        db.executemany("INSERT INTO notes(rowid,body) VALUES(?,?)",
                       [(r["rev"], r["event"]["payload"]["text"]) for r in observations])
        scores = dict(db.execute("SELECT rowid, bm25(notes) FROM notes WHERE notes MATCH ?", (expression,))) if expression else {}
        return sorted(observations, key=lambda r: (scores.get(r["rev"], 0), -r["rev"]))
    finally:
        db.close()


def retrieve(journal, scope, version, method, requirement):
    prefix = dict(scope=scope, version=version, conditions="history")
    data = journal.query(dict(op="history", **prefix))
    entries = data["rows"]
    keys = list(dict.fromkeys(r["event"]["key"] for r in entries))
    selection = journal.query(dict(op="select", **prefix, keys=keys, at=data["rev"]))
    allowed = {(ref["id"], ref["rev"]) for group in selection["rows"] if group["action"] == "use"
               for ref in group["basis"]}
    rows = [r for r in entries if (r["event"]["id"], r["rev"]) in allowed and r["withdrawn"] is None]
    order = bm25(rows, requirement) if method == "SQL" else sorted(rows, key=lambda r: -r["rev"])
    return [r["event"]["payload"] for r in order], dict(
        rev=data["rev"], input_hash=digest(entries), selection=digest(selection),
        eligible=sorted(allowed), order=[r["rev"] for r in order])


def projection(task, method, db):
    start = perf_counter_ns()
    rows = list(events(task))
    trace = dict(method=method, prefix_sha256=digest(rows))
    records = []
    if method == "NOTE":
        records = list(task["history"])
    elif method in ("FULL", "LOCAL", "SQL"):
        backend = sql.Journal if method == "SQL" else memory.Journal
        if Path(db).exists():
            raise FileExistsError("use a fresh, isolated history")
        with backend(db) as book:
            if method != "LOCAL":
                for event in rows:
                    if book.apply(event)["repeated"]:
                        raise ValueError("unexpected duplicate history")
            trace["audit"] = book.query({"op": "audit"})
            if not trace["audit"]["ok"]:
                raise ValueError("history failed audit")
        trace["setup_ns"] = perf_counter_ns() - start
        # Каждый профиль закрывается; только подтверждённая история переходит в новую сессию.
        with backend(db) as reopened:
            records, trace["read"] = retrieve(reopened, task["family"], rows[0]["version"] if rows else "empty",
                                              method, task["requirement"])
            if hasattr(reopened, "metrics"):
                trace["native"] = reopened.metrics()
    elif method != "EMPTY":
        raise ValueError("unknown history")
    if sorted(digest(r) for r in records) != sorted(digest(r) for r in (
            [] if method in ("LOCAL", "EMPTY") else task["history"])):
        raise ValueError("lost observations or cross-project leakage")
    visible = [{"date": r["at"], "change": r["text"]} for r in records]
    return visible, dict(trace, elapsed_ns=perf_counter_ns() - start,
                         records=len(visible), bytes=len(wire(visible)), visible_sha256=digest(visible))
