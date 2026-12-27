from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show
from continuum_next.compact import expand_context


def pair():
    with lab.TemporaryDirectory() as root:
        path = lab.Path(root) / "demo.db"
        lab.scenario(path)
        lab.export_scenario(path)
        reader = lab.Store(path, actor="Dana")
        return [reader.context("сверка задержка", for_use=True, max_bytes=b, fit_compact=True)
                for b in (24576, 2048)]


def split(obj):
    body = wire(obj)
    tail = []
    for row in lab.groups(body)[1]:
        tail.append({key: row.pop(key) for key in list(row)
                     if key not in {"id", "action", "reasons", "requires"}})
        row["evidence"] = []
    return ["preview_only", lab.encode(body)], tail


def restore(first, tail):
    obj = lab.decode(first[1])
    for row, supplement in zip(lab.groups(obj)[1], tail, strict=True):
        row.update(supplement)
    return obj


def facts(obj):
    return {(card["task_id"], row["id"], lab.canonical([row[k] for k in ("action", "reasons", "requires")]))
            for card in obj["matches"] for row in card["claims"]}


if __name__ == "__main__":
    large, fit = pair()
    obj = expand_context(large)
    preview, tail = split(obj)
    show(dict(complete=size(large), limit_fit=size(fit), first=size(preview), tail=size(tail),
              fit_rows=len(facts(obj) & facts(expand_context(fit))),
              preview_rows=len(facts(obj) & facts(lab.decode(wire(preview)[1]))),
              loss=int(restore(wire(preview), wire(tail)) != obj)))
