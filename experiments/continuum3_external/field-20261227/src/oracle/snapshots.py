"""Исполняемые проекции B и независимый полный обход C. Нет импорта методов."""
from __future__ import annotations

import json
from hashlib import sha256
from copy import deepcopy
from graphlib import TopologicalSorter


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(wire(value).encode()).hexdigest()


def values(report):
    rows = report["items"]
    if wire([row["slot"] for row in rows]) != "[0,1,2,3]":
        raise ValueError("ожидались 4 упорядоченных слота")
    return [row["value"] for row in rows]


def clients(report):
    first, second, third, fourth = values(report)
    return {
        "cell0": first, "cell1": second, "cell2": third, "cell3": fourth,
        "heading": str(first).strip().upper(), "length": len(str(first)), "linked": [first, second],
        "route": fourth if len(str(second)) % 2 == 0 else third,
        "walk": list(map(str, (first, second, third, fourth))),
        "copy": deepcopy(report)["items"][0]["value"], "wire": wire(report), "alias": fourth,
    }


def key_b(before, after):
    left, right = clients(before), clients(after)
    return dict(before=before, after=after, clients={
        name: dict(before=value, after=right[name], changed=wire(value) != wire(right[name]))
        for name, value in left.items()
    })


def graph_c(record, before, after):
    stamp = digest([record["old_sha"], record["new_sha"], record["inputs"]])[:16]
    scope = "lab-" + digest(record["kind"])[:5]
    graph = dict(snapshot=stamp, scope=scope, roots=[], nodes=[])

    def push(name, kind, requires, text, **fields):
        graph["nodes"].append(dict(id=name, kind=kind, requires=requires, text=text,
                                   version=stamp, scope=scope, revoked=False, **fields))

    push("s", "scope", [], record["summary"])
    push("m1", "manifest", ["s"], "Входы: " + digest(record["inputs"])[:16])
    push("m2", "manifest", ["s"], "Источник: " + digest(record["new_sha"])[:16])
    probes = []
    for i, (old, new) in enumerate(zip(values(before), values(after), strict=True)):
        key = f"p{i+1}"
        probes.append(key)
        check = record["inputs"][i]
        requires = ["m1", "m2"] if i % 2 else ["m1", "s"]
        push(key, "probe", requires, wire(check), saved=digest(old)[:16], current=digest(new)[:16])
        if (wire(old) == wire(new)) != (digest(old)[:16] == digest(new)[:16]):
            raise ValueError("неоднозначное сокращение результата")

    # Четыре отдельные проверки и четыре составные, не зависят от исходов.
    order = sorted(probes, key=lambda node: digest([stamp, "group", node]))
    groups = [[p] for p in probes] + [order[:2], order[1:3], order[2:4], order[:3]]
    for i, requires in enumerate(sorted(groups, key=lambda group: digest([stamp, "choice", group]))):
        key = f"r{i+1}"
        graph["roots"].append(key)
        push(key, "decision", requires, "Перенести проверку " + ", ".join(requires) + "?")
    return dict(graph=graph, target=graph["roots"][record["target_index"]])


def key_c(graph, target):
    """Топологическая динамика от листьев вычисляет ответ и замыкание каждого узла."""
    nodes = {row["id"]: row for row in graph["nodes"]}
    if len(nodes) != len(graph["nodes"]) or target not in graph["roots"] or target not in nodes:
        raise ValueError("неоднозначная цель или узел")
    deps = {key: row["requires"] for key, row in nodes.items()}
    for required in deps.values():
        if len(required) != len(set(required)) or set(required) - nodes.keys():
            raise ValueError("оборванная или повторная ссылка")
    closure, usable = {}, {}
    for key in TopologicalSorter(deps).static_order():
        row = nodes[key]
        closure[key] = {key}.union(*(closure[p] for p in deps[key]))
        valid = (row["scope"] == graph["scope"] and row["version"] == graph["snapshot"]
                 and row["revoked"] is False and all(usable[p] for p in deps[key]))
        if row["kind"] == "probe":
            valid = valid and row["saved"] == row["current"]
        usable[key] = valid
    return dict(target=target, closure=sorted(closure[target]), basis=sorted(closure[target] - {target}),
                action="use" if usable[target] else "recheck")
