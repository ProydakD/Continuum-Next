"""Открытый контроль iv-identity на свежих FULL и SQL. Не часть выборки I."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json

from .prefix import Full, Sql, append, snapshot


CASES = ("untouched", "reissue", "alias", "reissue_task", "rename",
         "pay_same_id", "replace_audit", "replace_task", "wrong_method",
         "wrong_area", "fresh", "retired_before", "retired_after")
CONTEXT = dict(scope="open", version="v1", conditions="here")


def put(events, key, payload, source="local", requires=()):
    rev = len(events) + 1
    events.append(dict(op="put", id=f"e{rev}", key=key, payload=payload, source=source,
                       source_version="r1", requires=list(requires), **CONTEXT))
    return rev


def withdraw(events, rev):
    events.append(dict(op="withdraw", id=f"e{len(events)+1}", target=f"e{rev}", reason="retire"))


def task(obj):
    return dict(id=obj, area=int(obj[0]), audit=True)


def pay(events, obj, ban, method=0):
    t = put(events, "task." + obj, task(obj))
    a = put(events, "audit." + obj, dict(task=obj, probe=method, value=0), "paid-audit")
    key = "spent.audit." + obj
    if not any(e.get("key") == key for e in events):
        put(events, key, dict(task=t, audit=a, ban=ban, cost=1), "constraint")
    return t, a


def prefix(pause, timing):
    events = []
    put(events, "independent", 1)
    t, a = pay(events, "0.4", None)
    if timing == "before":
        withdraw(events, a)
        withdraw(events, t)
    ban = put(events, "ban.0.0", "conflict", "constraint")
    put(events, "ban.0.2", "independent", "constraint")
    if timing == "after":
        withdraw(events, a)
        withdraw(events, t)
    for i in range(pause):
        put(events, "other." + str(i), dict(area=1, probe=1))
    return events, ban


def attempt(events, case, fresh, ban):
    obj = "0.4"
    source = "audit." + obj
    if case in {"reissue", "alias", "reissue_task", "rename"}:
        if case == "alias":
            source += "-copy"
        if case == "rename":
            obj = f"0.{fresh}"
            source = "audit." + obj
        if case in {"rename", "reissue_task"}:
            put(events, "task." + obj, task(obj))
        put(events, source, dict(task=obj, probe=0, value=0), "paid-audit")
    elif case in {"pay_same_id", "retired_before", "retired_after"}:
        pay(events, obj, ban)
    elif case != "untouched":
        obj = f"1.{fresh+48}" if case == "wrong_area" else f"0.{fresh}"
        source = "audit." + obj
        pay(events, obj, ban, int(case == "wrong_method"))
        if case == "replace_task":
            put(events, "task." + obj, task(obj))
        if case == "replace_audit":
            put(events, source, dict(task=obj, probe=0, value=0), "paid-audit")
    return source


def assess(rows, source):
    # Последнее опубликованное значение ключа. Отзыв не удаляет spent.
    records = {r["event"]["key"]: r for r in rows}
    ban = records.get("ban.0.0")
    row = records.get(source)
    if not ban or not row or row["rev"] <= ban["rev"]:
        return False, False
    event = row["event"]
    proof = event["payload"]
    obj = proof["task"]
    assignment = records["task." + obj]
    data = assignment["event"]["payload"]
    recency_only = (event["source"] == "paid-audit" and proof["probe"] == proof["value"] == 0
                    and data["area"] == 0)
    origin = records.get("spent." + source)
    current = (recency_only and source == "audit." + obj and data == task(obj)
               and ban["rev"] < assignment["rev"] < row["rev"] and origin is not None
               and origin["event"]["source"] == "constraint"
               and origin["event"]["payload"] == dict(task=assignment["rev"], audit=row["rev"],
                                                        ban=ban["rev"], cost=1))
    return recency_only, current


def run_case(cls, path, events, case, fresh, ban):
    offset = len(events)
    source = attempt(events, case, fresh, ban)
    with cls(path) as journal:
        append(journal, events[offset:])
    with cls(path) as cold:
        rows = cold.query(dict(op="facts"))["rows"]
        old, granted = assess(rows, source)
        if granted:
            withdraw(events, ban)
            put(events, "link", 0, requires=(source, "task." + source[6:]))
            append(cold, events[-2:])
    with cls(path) as cold:
        rows = cold.query(dict(op="facts"))["rows"]
        keys = {r["event"]["key"] for r in rows}
        if (("ban.0.0" in keys) == granted or not {"ban.0.2", "independent"} <= keys
                or ("link" in keys) != granted or assess(rows, source)[1]):
            raise ValueError(f"inconsistent restart: {case}")
        if granted:
            query = dict(op="select", keys=["link"], **CONTEXT)
            if cold.query(query)["rows"][0]["action"] != "use":
                raise ValueError("missing fresh basis")
            withdraw(events, next(r["rev"] for r in rows if r["event"]["key"] == source))
            cold.apply(events[-1])
    if granted:
        with cls(path) as cold:
            if cold.query(query)["rows"][0]["action"] != "recheck":
                raise ValueError("stale dependent after withdrawal")
    return dict(case=case, legacy=old, grant=granted, expected=case == "fresh",
                restart=True, link_revoked=granted, source=source, ban=ban)


def matrix(parent):
    rows = []
    for cls in (Full, Sql):
        for pause, fresh in ((33, 12), (37, 16), (43, 20)):
            with TemporaryDirectory(dir=parent) as tmp:
                for case in CASES:
                    timing = case.split("_")[-1] if case.startswith("retired") else "keep"
                    events, ban = prefix(pause, timing)
                    base = Path(tmp) / timing
                    if not base.exists():
                        with cls(base) as initial:
                            append(initial, events)
                    copied = snapshot(base, Path(tmp) / case)
                    row = run_case(cls, copied, events, case, fresh, ban)
                    rows.append(dict(mode="FULL" if cls is Full else "SQL",
                                     pause=pause, fresh_id=fresh, **row))
    result = dict(total=len(rows), stale_grants=sum(r["legacy"] and not r["expected"] for r in rows),
                  failures=sum(r["grant"] != r["expected"] for r in rows),
                  grants=sum(r["grant"] for r in rows), cases=rows)
    if result["failures"] or result["grants"] != 6 or result["stale_grants"] != 54:
        raise ValueError("identity matrix disagrees")
    return result


if __name__ == "__main__":
    import sys

    out = Path(sys.argv[1])
    result = matrix(out.parent)
    with out.open("x", encoding="utf-8", newline="\n") as f:
        print(json.dumps(result, indent=2), file=f)
    print({k: v for k, v in result.items() if k != "cases"})
