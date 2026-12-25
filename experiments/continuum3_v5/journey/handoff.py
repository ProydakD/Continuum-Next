"""Ограниченная передача: только проверенные измерения и вывод, без текста ответа."""

import json
import os
import sys
from pathlib import Path

from . import judge
from .common import check, digest, journal, node, worker


def put(serial, key, source, payload, *, version="v2", conditions="prod", requires=()):
    record = dict(op="put", id=serial, key=key, scope="shipping", source=source,
                  source_version="g7" if version == "v1" else "g9", version=version,
                  conditions=conditions, payload=payload)
    if requires:
        record["requires"] = list(requires)
    return record


def measure(which, port=None):
    key, source = {"b1": ("band", "scale"), "k1": ("distance", "odometer"),
                   "b9": ("band", "sandbox"), "t1": ("local", "ledger"),
                   "q1": ("km", "distance"), "i1": ("shore", "coast"),
                   "u1": ("check", "audit"), "t2": ("local", "renew")}[which]
    result = node("meter.cjs", source, port or "-")
    if result is None:
        return None
    record = put(which, key, source, dict(result, serial=which),
                 version="v1" if port is None else "v2",
                 conditions="qa" if which == "b9" else "prod")
    check(judge.valid_meter(record), "invalid observation")
    return record


def old_prefix():
    return [measure("b1"), measure("b9"),
            put("n1", "distance-note", "memo", {"kmUnit": 4}, version="v1")]


def old_inputs():
    return [*old_prefix(), measure("k1")]


def summary(answer):
    return put("s1", "rule", "review", answer["rule"], version="v1",
               requires=["band", "distance"])


def select(store, keys, version="v2"):
    return store.query(dict(op="select", scope="shipping", version=version,
                            conditions="prod", keys=list(keys)))["rows"]


def projection(store):
    row, = select(store, ["rule"], version="v1")
    if row["action"] != "use":
        return None
    facts = store.query(dict(op="facts", scope="shipping", conditions="prod", version="v1"))
    by_ref = {(r["event"]["id"], r["rev"]): r["event"] for r in facts["rows"]}
    ids = [r["id"] for r in row["basis"]]
    check(ids == ["b1", "k1", "s1"], "invalid basis")
    band, distance, rule = [by_ref[(r["id"], r["rev"])] for r in row["basis"]]
    conclusion = dict(rule=rule["payload"], basis=ids[:2])
    check(judge.valid_conclusion(conclusion, [band, distance])
          and rule == summary(conclusion), "unconfirmed handoff")
    return dict(conclusion=conclusion, facts=[dict(ref=e["id"], sha256=digest(e),
                                                   source=e["source"], **e["payload"])
                                             for e in (band, distance)])


def transfer(branch, root, events, answer):
    # Ни один текст и ни один предложенный моделью адрес не попадает в хранилище.
    accepted = bool(answer and answer["action"] == "combine" and judge.valid_conclusion(answer, events))
    with journal(branch, root / "history.db") as store:
        if accepted and branch != "EMPTY":
            for event in events:
                if event["id"] in answer["basis"]:
                    store.apply(event)
            store.apply(summary(answer))
        before = projection(store)
    # Новый процесс получает только путь к одноразовой БД и тип адаптера.
    result = worker("handoff", [branch], root)
    check(result["projection"] == before, "handoff changed on reopen")
    return accepted, result["projection"], result["pid"]


if __name__ == "__main__":
    with journal(sys.argv[1], Path("history.db")) as db:
        history = projection(db)
    print(json.dumps(dict(pid=os.getpid(), parent=os.getppid(), projection=history)))
