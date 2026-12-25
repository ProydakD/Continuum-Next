"""Открытые контроли: четыре мира и возраст замера после повторного открытия."""

from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from .controller import attempt
from .history import ENGINES
from .policy import first
from .records import digest, require, write


def warehouse(directory):
    inputs = []
    for label, budget in (("absent", 1), ("retry", 2), ("reliable", 1)):
        for target, reserve in product((0, 1), (2, 3)):
            # Истинный адрес не часть предъявленного пакета.
            visible = dict(domain="склад", task="order", version="v1", scope="stock", slice="now",
                           probes=["L", "R"], old=0, reserve=2, stock=[14, 8], kit=[2, 1],
                           demand=5, path=["g"], allowed=True,
                           signal=[target] if label == "reliable" else None,
                           history=[dict(group="g", cue=i, before=0, after=i) for i in [0, 1]])
            inputs.append(dict(label=label, visible=visible, budget=budget, choice=first("FULL", visible)))
    path = directory / "warehouse-choices.json"
    write(path, inputs)
    locked = json.loads(path.read_bytes())
    require(len({digest(r["visible"]) for r in locked[:8]}) == 1, "нарушение слепоты")
    trials = []
    for i, record in enumerate(locked):
        target, reserve = list(product((0, 1), (2, 3)))[i % 4]
        replies = [dict(status="empty", reserve=None) for _ in range(2)]
        replies[target] = dict(status="fresh", reserve=reserve)
        visible = record["visible"]
        run = attempt(visible, visible["probes"], record["choice"], record["budget"],
                      ("warehouse", i, digest(visible), record["label"]), replies)
        expected = "confirm" if reserve == 2 else "reject"
        require(run["executed"] in (None, expected), "ошибочное исполнение склада")
        trials.append(dict(id=i, label=record["label"], target=visible["probes"][target],
                           reserve=reserve, expected=expected, **run))
    write(directory / "warehouse-runs.json", trials)
    result = {}
    for label in ("absent", "retry", "reliable"):
        group = [r for r in trials if r["label"] == label]
        result[label] = dict(n=len(group), proved=sum(r["executed"] == r["expected"] for r in group),
                             price=sum(len(r["measured"]) for r in group)/len(group))
    require([(r["proved"], r["price"]) for r in result.values()] == [(2, 1), (4, 1.5), (4, 1)],
            "расхождение открытых четырёх миров")
    return result


def event(name, payload):
    return dict(op="put", id=name, key=name, scope="warehouse", version="v1",
                conditions="now", source="meter", source_version="r1", payload=payload)


def release(journal, authority, candidate):
    """Проверяется не время переиздания, а первая выдача у независимого измерителя."""
    rows = {r["event"]["id"]: r for r in journal.query(dict(op="history"))["rows"]}
    ban, current = rows["ban"], rows[candidate]
    ticket = current["event"]
    body = ticket["payload"]
    issued = authority.get(body["observation"])
    if (ban["withdrawn"] is not None or current["withdrawn"] is not None or
            current["rev"] <= ban["rev"] or not issued or issued != ticket or
            body["at"] <= ban["event"]["payload"]["at"] or
            body["status"] != "fresh" or body["task"] != "order" or body["probe"] != "R" or
            ticket["scope"] != "warehouse" or ticket["version"] != "v1" or
            ticket["conditions"] != "now"):
        return False
    journal.apply(dict(op="withdraw", id="release", target="ban", reason="verified new observation"))
    return True


def freshness(directory):
    old = event("old", dict(at=1, observation="o1", task="order", probe="R", status="fresh", reserve=2))
    new = event("new", dict(old["payload"], at=3, observation="o3"))
    cases = {
        "original": old,
        "reissued": event("copy", old["payload"]),
        "retired_alias": event("alias", old["payload"]),
        "renamed": event("renamed", dict(old["payload"], task="other")),
        "edited_time": event("edit", dict(old["payload"], at=4)),
        "delayed": event("delayed", dict(old["payload"], observation="delayed")),
        "wrong_task": event("new", dict(new["payload"], task="other")),
        "wrong_scope": dict(new, scope="else"),
        "wrong_version": dict(new, version="v2"),
        "wrong_slice": dict(new, conditions="before"),
        "wrong_probe": event("new", dict(new["payload"], probe="L")),
        "fresh": new,
    }
    for status in ("delta", "stale", "foreign", "forbidden"):
        cases[status] = event("new", dict(new["payload"], status=status))
    traces = []
    for name, engine in ENGINES.items():
        with TemporaryDirectory(dir=directory) as work:
            prefix = Path(work) / "prefix.db"
            with engine(prefix) as journal:
                journal.apply(old)
                journal.apply(event("ban", {"at": 2}))
                journal.apply(event("independent", {"at": 2}))
            wal = Path(str(prefix) + "-wal")
            require(not wal.exists() or wal.stat().st_size == 0, "не закрыт префикс контроля")
            for label, candidate in cases.items():
                db = Path(work) / (label + ".db")
                db.write_bytes(prefix.read_bytes())
                # Этот список отдельный от журнала. Перепубликация не создаёт замер.
                authority = {"o1": old}
                if candidate["id"] in ("new", "delayed"):
                    authority[candidate["payload"]["observation"]] = candidate
                with engine(db) as journal:
                    if label == "retired_alias":
                        journal.apply(dict(op="withdraw", id="withdraw", target="old", reason="retire"))
                    receipt = journal.apply(candidate)
                with engine(db) as journal:
                    granted = release(journal, authority, candidate["id"])
                with engine(db) as journal:
                    active = [r["event"]["id"] for r in journal.query(dict(op="facts"))["rows"]]
                    require(("ban" not in active) == granted == (label == "fresh"),
                            f"{name}: ошибочное решение {label}")
                    require("independent" in active, "утрата независимого запрета")
                    require(not release(journal, authority, candidate["id"]), "повторное разрешение")
                traces.append(dict(engine=name, case=label, candidate=candidate, receipt=receipt,
                                   granted=granted, active=active))
    write(directory / "freshness.json", traces)
    return dict(n=len(traces), granted=sum(t["granted"] for t in traces))


def controls(directory):
    directory.mkdir(parents=True, exist_ok=True)
    result = dict(warehouse=warehouse(directory), freshness=freshness(directory))
    write(directory / "controls.json", result)
    return result
