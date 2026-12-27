from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show
from itertools import groupby


def plans():
    with lab.TemporaryDirectory() as root:
        path = lab.Path(root) / "demo.db"
        first = lab.export_scenario(path)["task"]["id"]
        author = lab.Store(path, actor="Dana")
        task = author.create_task("Дублирование", "Проверка", "Первый шаг", version="v1", related=[first])["id"]
        author.claim_task(task, expected_revision=1)
        entries = [item for name in ("plan", "plan-observation")
                   for item in lab.json.loads(lab.Path(f"examples/{name}.json").read_bytes())]
        author.checkpoint_task(task, "Далее", "Результат", expected_revision=2, entries=entries, release=False)
        reader = lab.Store(path, actor="Eve")
        before = reader.context(task_id=task, for_use=True)
        author.checkpoint_task(task, "Повторить", "Отзыв", expected_revision=3,
                               entries=[dict(kind="withdraw", target="writer", reason="Другой файл")])
        return before, reader.context(task_id=task, for_use=True)


def profile(row):
    body = dict(row)
    own = body.get("example_path") == [body.pop("id")]
    if own:
        del body["example_path"]
    return own, body


def encode(obj):
    out = wire(obj)
    for card in out["matches"]:
        card["claims"] = [[[row["id"] for row in rows], own, body]
                          for (own, body), rows in groupby(card["claims"], profile)]
    return out


def decode(obj):
    for card in obj["matches"]:
        rows = []
        for ids, own, body in card["claims"]:
            for key in ids:
                row = dict(wire(body), id=key)
                if own:
                    row["example_path"] = [key]
                rows.append(row)
        card["claims"] = rows
    return obj


if __name__ == "__main__":
    results = []
    for case in plans():
        encoded = encode(case)
        results.append(dict(compact=size(lab.compact_context(case)), template=size(lab.encode(case)),
                            twins=size(encoded), loss=int(lab.canonical(case) != lab.canonical(decode(wire(encoded)))),
                            counts=[[len(group[0]) for group in card["claims"]] for card in encoded["matches"]]))
    show(dict(results=results))
