"""Неизменяемый публичный снимок. Входы и квитанции разных решателей не смешиваются."""
from hashlib import sha256
import json
from time import perf_counter_ns

from .. import memory, sql


def raw(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(raw(value)).hexdigest()


def emit(stream, row):
    stream.write(raw(row) + b"\n")
    stream.flush()


def put(event_id, key, payload, version, env, source="snapshot"):
    return dict(op="put", id=event_id, key=key, payload=payload, version=version,
                scope="episode", source=source, source_version="r1", conditions=env)


def snapshot_events(images):
    for index, image in enumerate(images):
        v = json.loads(image)
        # 800 ASCII-символов, включая конец строки; размер payload с экранированием проверяется.
        text = image.decode("utf-8")
        for offset in range(0, len(text), 800):
            fragment = text[offset:offset+800]
            if len(raw(fragment)) > 1024:
                raise ValueError("projection requires smaller frames")
            yield put(f"p{index}.{offset}", f"p{index}", fragment, v["version"], v["env"])


def reopen(engine, db, wheel, events, *, retry_id=False):
    def open_journal():
        return memory.Journal(db, wheel=wheel) if engine == "FULL" else sql.Journal(db)

    t = perf_counter_ns()
    with open_journal() as writer:
        if engine == "FULL":
            acks = writer.apply_history(events)
        else:
            acks = [writer.apply(e) for e in events]
        if acks != [dict(rev=i, repeated=False) for i in range(1, len(events) + 1)]:
            raise RuntimeError("unconfirmed write")
    written = perf_counter_ns()
    with open_journal() as reader:
        if retry_id:
            ack = reader.apply(events[0])
            if ack != dict(rev=1, repeated=True):
                raise RuntimeError("stale id accepted as fresh")
            try:
                reader.apply({**events[0], "payload": {"bit": 0}})
            except ValueError:
                pass
            else:
                raise RuntimeError("reused id with another value")
        result = reader.query(dict(op="history"))
        if result["rev"] != len(events):
            raise RuntimeError("lost revision")
    read = perf_counter_ns()
    info = dict(engine=engine, write_ns=written-t, reopen_read_ns=read-written,
                rev=len(events), event_sha=digest(events), history_sha=digest(result))
    return result["rows"], info


def handoff(engine, db, wheel, images):
    events = list(snapshot_events(images))
    rows, info = reopen(engine, db, wheel, events)
    if [r["event"] for r in rows] != events or any(r["withdrawn"] for r in rows):
        raise RuntimeError("incorrect projection")
    recovered = {f"p{i}": bytearray() for i in range(len(images))}
    for row in rows:
        event = row["event"]
        recovered[event["key"]].extend(event["payload"].encode())
    result = list(map(bytes, recovered.values()))
    if images != result:
        raise RuntimeError("changed public input")
    return result, info
