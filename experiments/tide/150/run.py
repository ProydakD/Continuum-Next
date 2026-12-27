import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


from importlib import import_module

scenario = import_module("experiments.tide.149.run").scenario


def prefix(parts):
    ordered = sorted(sum(parts, []), key=lambda row: row["seq"])
    active = set()
    cut = 0
    for i, row in enumerate(ordered, 1):
        if row["seq"] != i:
            break
        if row["action"] == "claimed":
            active.add(row["task_id"])
        elif row["action"] == "checkpointed" and row["payload"]["release"]:
            active.remove(row["task_id"])
        if not active:
            cut = i
    return ordered[:cut]


def rebuild(dest, rows):
    ids = {}
    for row in rows:
        key, body = row["task_id"], row["payload"]
        revision = row["revision"] - 1
        if row["action"] == "created":
            ids[key] = dest.create_task(**body)["id"]
        elif row["action"] == "claimed":
            dest.claim_task(ids[key], expected_revision=revision)
        elif row["action"] == "checkpointed":
            dest.checkpoint_task(ids[key], body["next_step"], body["result"], expected_revision=revision)
        else:
            raise ValueError(row["action"])
    return list(ids.values())


def trial(root):
    results = {}
    for order in ["AB", "BA"]:
        parts, full, observed = scenario(root / order, order)
        rows = prefix(parts)
        dest = Store(root / order / "copy")
        tasks = [dest.get_task(k) for k in rebuild(dest, rows)]
        ideal = max((rev for rev in observed if all(r % 2 and r <= len(p)
                                                     for r, p in zip(rev, parts))), key=sum)
        expected = [history[r-1]["payload"] for r, history in zip(ideal, full)]
        results[order] = dict(retained=len(rows), optimal=sum(ideal),
                              revisions=[t["revision"] for t in tasks] == ideal,
                              matching=sum((t["result"], t["next_step"]) ==
                                           (e.get("result", ""), e["next_step"])
                                           for t, e in zip(tasks, expected)))
    return results


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
