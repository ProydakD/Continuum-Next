"""Отдельные журналы Store; на границе читателя остаются только проверенные пары."""
import base64
import json
from pathlib import Path
from time import perf_counter_ns

from continuum_next import Store

from ..codec import digest, load, require, save, wire
from ..m.adapter import append_pair, check_receipt, read_pairs, receipt


def new_pairs(row):
    pairs = []
    for n in row["nodes"]:
        if n["fresh"]:
            pairs.append(n["fresh"]["pair"])
        if n["acquired"]:
            pairs.append(n["acquired"])
    return pairs


def _payloads(pair):
    # Независимый белый список. Не пропускаем скрытые резюме в claim, title и result.
    entries = []
    for i, row in enumerate(pair["rows"]):
        key = f"reading.{i}"
        scope = pair["scope"]
        entries.extend([dict(kind="claim", id=key, text=wire(scope)),
                        dict(kind="evidence", id=f"row.{i}", claim=key, stance="supports",
                             source=scope["source"], version=scope["version"],
                             conditions=scope["environment"], text=wire(row))])
    return [
        ("created", dict(title="pair", objective="Проверка измерений", next_step="Измерить", version="p1")),
        ("claimed", dict(seconds=600)),
        ("checkpointed", dict(entries=entries, next_step="Сверить", result="Измерено", release=False)),
        ("completed", dict(conclusions=["reading.0", "reading.1"], entries=[], result="Сверено")),
    ]


def verify_delta(delta, pairs, prefix=(), *, renewed=()):
    changes = delta["receipt"]
    events = check_receipt(changes, prefix)
    require(len(changes["events"]) == 4 * len(pairs) and len(delta["refs"]) == len(pairs)
            and changes["audit"]["tasks"] * 4 == len(events), "H history length")
    for i, (pair, ref) in enumerate(zip(pairs, delta["refs"], strict=True)):
        chain = changes["events"][4 * i:4 * i + 4]
        actor = "h-recovery" if pair["rows"][0]["id"] in renewed else "h"
        for event, (action, payload) in zip(chain, _payloads(pair), strict=True):
            require(set(event) == {"action", "actor", "at", "digest", "payload", "previous",
                                   "request_key", "revision", "seq", "task_id", "workspace"}
                    and event["actor"] == actor and event["task_id"] == ref["task_id"]
                    and event["seq"] == len(prefix) + 4 * i + event["revision"]
                    and event["request_key"] is None and event["action"] == action
                    and wire(event["payload"]) == wire(payload), "H unexpected journal event")
        tail = chain[-1]
        require(wire(ref) == wire(dict(task_id=tail["task_id"], revision=4, head=tail["digest"],
                                       seq=tail["seq"])), "H pair reference")
    require(type(delta["bytes"]) is int and delta["bytes"] > 0
            and type(delta["write_ns"]) is int and delta["write_ns"] >= 0, "H storage accounting")
    return events


def create(path):
    return Store(path, actor="h", strict=True)


def append(store, pairs, prefix=(), *, renewed=()):
    start = perf_counter_ns()
    recovery = Store(store.path, actor="h-recovery", strict=True, create=False) if renewed else None
    refs = [append_pair(recovery if pair["rows"][0]["id"] in renewed else store, pair) for pair in pairs]
    verified = read_pairs(store, refs, through_seq=refs[-1]["seq"] if refs else 0)
    require(wire(verified) == wire(pairs), "H context verification")
    stamp = receipt(store, prefix)
    return dict(refs=refs, receipt=stamp, bytes=store.path.stat().st_size,
                write_ns=perf_counter_ns() - start)


def read(store, refs, anchor, *, active_only=False):
    # Вся область неизменяема: только 4 события M на пару, никаких review, watch
    # и сторонних записей. Каждая пара уже прошла context(for_use=True) при записи.
    # Заново читаем все страницы, восстанавливаем из них вход и сверяем цепочки.
    stamp = receipt(store)
    require(stamp["audit"]["anchor"] == anchor or (anchor is None and not refs), "stale H history")
    pairs = []
    renewed = set()
    for event in stamp["events"][2::4]:
        entries = event["payload"]["entries"]
        pairs.append(dict(scope=json.loads(entries[0]["text"]),
                          rows=[json.loads(entries[i]["text"]) for i in (1, 3)]))
        if event["actor"] == "h-recovery":
            renewed.add(pairs[-1]["rows"][0]["id"])
    verify_delta(dict(receipt=stamp, refs=refs, bytes=store.path.stat().st_size, write_ns=0),
                 pairs, renewed=renewed)
    return active(pairs, renewed) if active_only else pairs


def active(pairs, reopened):
    """Отсекаем только старые ветви явно восстановленных источников, а не конфликты."""
    starts = {}
    for i, pair in enumerate(pairs):
        if pair["rows"][0]["id"] in reopened:
            starts[pair["scope"]["source"]] = i
    return [h for i, h in enumerate(pairs) if i >= starts.get(h["scope"]["source"], 0)]


def resets(row):
    return {n["fresh"]["pair"]["rows"][0]["id"] for n in row["nodes"] if n["fresh"]}


def fork(store, path, anchor):
    child = Store(store.backup(path), actor="reader", strict=True, create=False)
    child.audit(anchor=anchor)
    return child


class Checkpoints:
    """Полный commit вопроса одним immutable-файлом. Базы открываются только в tempfile."""

    def __init__(self, path, manifest):
        self.path = Path(path) if path is not None else None
        self.manifest = digest(manifest)

    def get(self, name):
        if self.path is None:
            return None
        path = self.path / (name + ".json.gz")
        if not path.exists():
            return None
        saved = load(path)
        checksum = saved.pop("sha256")
        require(saved["manifest"] == self.manifest and saved["name"] == name
                and digest(saved) == checksum, "foreign or damaged H checkpoint")
        return saved

    def put(self, name, record, store=None):
        if self.path is None:
            return
        archive = None
        if store is not None:
            path = store.path.with_suffix(".backup")
            store.backup(path)
            try:
                archive = base64.b64encode(path.read_bytes()).decode("ascii")
            finally:
                path.unlink()
        item = dict(manifest=self.manifest, name=name, record=record, archive=archive)
        save(self.path / (name + ".json.gz"), dict(item, sha256=digest(item)))

    @staticmethod
    def restore(saved, path, anchor):
        with path.open("xb") as file:
            file.write(base64.b64decode(saved["archive"], validate=True))
        store = Store(path, actor="h", strict=True, create=False)
        store.audit(anchor=anchor)
        return store
