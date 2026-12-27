import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


from importlib import import_module

history = import_module("experiments.tide.142.run").history
link = import_module("experiments.tide.143.run").link


def trial(root):
    db = Store(root / "before")
    ids = [db.create_task("Повтор", "Тест", "Замер")["id"] for _ in range(2)]
    child = db.create_task("Итог", "Свести", "Замер", related=ids)["id"]
    events = {k: history(db, k, root / f"{i}.jsonl")[0] for i, k in enumerate(ids + [child])}
    results = {}
    for mode in ("original", "derived"):
        rows = {k: dict(v, request_key="pilot:" + v["digest"]) if mode == "derived" else v
                for k, v in events.items()}
        first = link({k: rows[k] for k in ids}, Store(root / mode), False)
        reopened = Store(root / mode)
        mapping = link(rows, reopened, False)
        links = reopened.get_task(mapping[child])["related"]
        results[mode] = dict(events=reopened.status()["events"],
                             retained=links == list(first.values()) and len(set(links)) == 2)
    return results


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
