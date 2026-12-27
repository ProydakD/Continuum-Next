import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


from importlib import import_module

history = import_module("experiments.tide.142.run").history


def link(events, dest, replace_all):
    from graphlib import TopologicalSorter
    deps = {k: row["payload"].get("related", []) for k, row in events.items()}
    mapping = {}
    for key in TopologicalSorter(deps).static_order():
        row = events[key]
        body = dict(row["payload"])
        if replace_all:
            text = json.dumps(body)
            for old, new in mapping.items():
                text = text.replace(old, new)
            body = json.loads(text)
        elif deps[key]:
            body["related"] = [mapping[d] for d in deps[key]]
        mapping[key] = dest.create_task(**body, request_key=row["request_key"])["id"]
    return mapping


def trial(root):
    source = Store(root / "before")
    ids = []
    for name in "ABC":
        task = source.create_task(name, ids[0] if ids else "start", "замер",
                                  related=ids, request_key=name)
        ids.append(task["id"])
    events = {k: history(source, k, root / f"{i}.jsonl")[0] for i, k in enumerate(reversed(ids))}
    results = {}
    for mode in ("all", "typed"):
        db = Store(root / mode)
        mapping = link(events, db, mode == "all")
        rows = [db.get_task(mapping[k]) for k in ids]
        results[mode] = dict(edges=sum(row.get("related", []) == [mapping[k] for k in ids[:i]]
                                      for i, row in enumerate(rows) if i),
                             quotes=sum(row["objective"] == ids[0] for row in rows[1:]))
    return results


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
