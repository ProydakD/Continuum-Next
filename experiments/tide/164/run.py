from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show
from continuum_next.compact import expand_context

preview = import_module("experiments.tide.163.run")


def chains(obj):
    results = {}
    offset = 0
    for card in obj["matches"]:
        local = {row["id"]: offset + i for i, row in enumerate(card["claims"])}
        for row in card["claims"]:
            todo = [row["id"]]
            ids = set()
            while todo:
                key = todo.pop()
                if key not in ids:
                    ids.add(key)
                    todo.extend(card["claims"][local[key] - offset]["requires"])
            results[local[row["id"]]] = sorted(local[k] for k in ids)
        offset += len(local)
    return results


def mapping(obj):
    return {(card["task_id"], row["id"]): row for card in obj["matches"] for row in card["claims"]}


if __name__ == "__main__":
    large, fit = map(expand_context, preview.pair())
    first, tail = preview.split(large)
    original, control = mapping(large), mapping(fit)
    keys = list(original)
    runs = []
    for index, ids in chains(large).items():
        packet = {str(i): tail[i] for i in ids}
        rows = lab.groups(lab.decode(wire(first)[1]))[1]
        for k, extra in wire(packet).items():
            rows[int(k)].update(extra)
        runs.append(dict(total=size(first) + size(["why", index]) + size(packet),
                         loss=sum(rows[i] != original[keys[i]] for i in ids),
                         fit=all(control.get(keys[i]) == original[keys[i]] for i in ids)))
    show(dict(probes=runs, within=sum(r["total"] <= 2048 for r in runs)))
