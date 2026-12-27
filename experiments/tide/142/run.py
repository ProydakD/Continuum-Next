import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


def history(db, key, path):
    db.export_history(key, path)
    db.check_history(key, path)
    return list(map(json.loads, path.read_text("utf8").splitlines()))


def trial(root):
    source, dest = Store(root / "before"), Store(root / "after")
    body = dict(title="Порт", objective="Сверка", next_step="Замер")
    copies = {}
    for key in ("first", "second"):
        task = source.create_task(**body, request_key=key)
        event, = history(source, task["id"], root / (key + ".jsonl"))
        copies[key] = dest.create_task(**event["payload"], request_key=event.get("request_key"))["id"]
    hits = conflicts = 0
    for key, copied in copies.items():
        hits += dest.create_task(**body, request_key=key)["id"] == copied
        try:
            dest.create_task(**dict(body, next_step="Другой"), request_key=key)
        except ConflictError:
            conflicts += 1
    return dict(hits=hits, conflicts=conflicts, events=dest.status()["events"])


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
