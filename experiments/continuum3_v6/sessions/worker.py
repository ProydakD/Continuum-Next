"""Один вызов — одна сессия одного обработчика, без доступа к другим ветвям."""

from collections import Counter
from contextlib import closing
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

from ..transport import digest, encode
from .projection import CONTEXT, event, measure_demo, require


MAX_RECORDS, MAX_BYTES = 8, 4096


def text_rank(records, query):
    """Текстовый журнал: TF-IDF с нормировкой, при равенстве — более новое."""
    def tokens(text):
        return Counter(re.findall(r"[^\W_]+", text.casefold()))

    docs = [tokens(row["payload"]["text"] + " " + row["payload"]["probe"]) for row in records]
    df = Counter(word for doc in docs for word in doc)

    def weights(counts):
        return {word: (1 + math.log(tf)) * (1 + math.log((1 + len(docs)) / (1 + df[word])))
                for word, tf in counts.items()}

    question = weights(tokens(query))

    def score(i):
        terms = weights(docs[i])
        norm = math.sqrt(sum(w * w for w in terms.values())) or 1
        return sum(question.get(k, 0) * w for k, w in terms.items()) / norm, i

    return [records[i] for i in sorted(range(len(records)), key=score, reverse=True)]


def select(journal, policy, query, details):
    if policy == "SQL":
        return journal.search(query, **CONTEXT, max_records=MAX_RECORDS, max_bytes=MAX_BYTES)

    facts = [row["event"] for row in journal.query(dict(op="facts", **CONTEXT))["rows"]]
    if policy == "FULL":
        page = journal.store.next_step(query=query, version="project:" + CONTEXT["version"],
                                       conditions=CONTEXT["conditions"], max_bytes=MAX_BYTES,
                                       full_scan=False)
        require(page["strict"] and page["require_origin"], "strict native selection required")
        details.update(match=page["match_status"], truncated=page["truncated"])
        ids = dict.fromkeys(item["id"].removeprefix("e:") for row in page["decisions"]
                            if row["action"] == "use" for item in row["basis"])
        by_id = {obs["id"]: obs for obs in facts}
        return [by_id[key] for key in ids]

    keys = [obs["key"] for obs in facts]
    rows = journal.query(dict(op="select", **CONTEXT, keys=keys))["rows"]
    valid = {row["key"] for row in rows if row["action"] == "use"}
    records = [obs for obs in facts if obs["key"] in valid]
    if policy == "REVERSE":
        return records[::-1]
    if policy == "NOTE":
        return records[:1]
    if policy == "REPLACE":
        return records[1:2]
    require(policy == "SAME", "unknown policy")
    return records


def backup(path, target):
    """В основной файл ещё не обязательно попал COMMIT, находящийся в WAL."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src:
        require(src.execute("PRAGMA journal_mode").fetchone()[0] == "wal", "WAL required")
        wal_bytes = path.with_suffix(".sqlite-wal").stat().st_size
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
            require(dst.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "bad copy")
    return wal_bytes


def session(request):
    step = request["step"]
    if request["operation"] == "measure":
        return dict(observation=measure_demo(step, request["alternate"]))
    backend = request["backend"]
    phase = time.perf_counter_ns()
    path = Path(request["directory"])
    record = event(request["observation"], step) if step < 3 else None
    details = {}
    selected = []
    if backend == "TEXT":
        log = path / "log.jsonl"
        if record:
            with log.open("ab") as stream:
                stream.write(encode(record) + b"\n")
        rows = [json.loads(line) for line in log.read_bytes().splitlines()]
        if not record:
            selected = text_rank(rows, request["query"])
    else:
        db = path / f"{step}.sqlite"
        if backend == "FULL":
            from ..memory import Journal, provenance
            version = provenance(request["wheel"])
            details["wheel_sha256"] = version["sha256"]
            journal = Journal(db, wheel=request["wheel"])
        else:
            from ..sql import Journal
            require(backend == "SQL", "unsupported backend")
            journal = Journal(db, cache_size=0)
        with journal:
            if record:
                require(journal.apply(record) == {"rev": step, "repeated": False}, "bad receipt")
            else:
                selected = select(journal, request["policy"], request["query"], details)
            require(journal.query({"op": "audit"}) == {"ok": True, "rev": min(2, step)},
                    "journal audit failed")
            rows = journal.query({"op": "changes"})["events"]
            if record:
                details["wal_bytes"] = backup(db, path / f"{step + 1}.sqlite")
        if backend == "FULL":
            details["store"] = journal.metrics()["calls"]
        else:
            details["cache"] = journal.cache_info()
    require(len(selected) <= MAX_RECORDS and len(encode(selected)) <= MAX_BYTES, "invalid packet")
    require(all(obs in rows for obs in selected), "record outside snapshot")
    return dict(prefix_sha256=digest(rows), selected=selected, **details,
                history_ns=time.perf_counter_ns() - phase)


if __name__ == "__main__":
    result = session(json.load(sys.stdin))
    sys.stdout.buffer.write(encode(dict(result, pid=os.getpid())))
