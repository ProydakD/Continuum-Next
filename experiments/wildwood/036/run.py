"""Наблюдаем изменения права на применение вывода, а не самого свидетельства."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store


def publish(store, sources, parent=False):
    key = store.create_task("Проверка", "Совместимость", "Сверить", version="r1")["id"]
    store.claim_task(key, expected_revision=1)
    entries = [dict(kind="claim", id="base", text="Контракт")]
    for name in sources:
        entries.append(dict(kind="evidence", claim="base", id=name, source=name, conditions="ci",
                            stance="supports", sha256=sha256(b"old").hexdigest(), text="Измерено"))
    if parent:
        entries += [dict(kind="claim", id="client", text="Совместим", requires=["base"]),
                    dict(kind="evidence", claim="client", id="test", source="suite", conditions="ci",
                         stance="supports", version="r1", text="Успех")]
    store.finish_task(key, "Сдано", expected_revision=2, entries=entries,
                      conclusions=["client" if parent else "base"])
    return key


with TemporaryDirectory() as work:
    root = Path(work)
    watch = root / "watch.json"
    files = ("schema", "mirror", "other")
    sources = [dict(kind="file", source=n, path=n, conditions="ci") for n in files]
    watch.write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
    for n in files:
        (root / n).write_bytes(b"old")
    writer = Store(root / "journal.db", watch=watch, actor="writer")
    a = publish(writer, files[:2], parent=True)
    b = publish(writer, files[2:])
    before = writer.audit()
    reader = Store(root / "journal.db", watch=watch, actor="reader")

    def allowed(key, claim):
        result = reader.context(task_id=key, version="r1", conditions="ci", for_use=True)
        return next(c["action"] for c in result["matches"][0]["claims"] if c["id"] == claim) == "use"

    states = {}
    for bits in product([False, True], repeat=3):
        for name, drift in zip(files, bits):
            (root / name).write_bytes(b"new" if drift else b"old")
        states[bits] = (allowed(a, "client"), allowed(b, "base"))
    assert writer.audit() == before

scores = {name: Counter() for name in ("silent", "file_revoke", "broadcast", "debtor", "drop_first")}
for old, new in product(states, repeat=2):
    prior, truth = states[old], states[new]
    changes = [i for i in range(2) if prior[i] != truth[i]]
    affected = [i for i, group in enumerate(((0, 1), (2,))) if any(old[j] != new[j] for j in group)]
    for mode, notice in dict(silent=[], file_revoke=affected, broadcast=[0, 1],
                             debtor=changes, drop_first=changes[1:]).items():
        local = list(prior)
        for i in notice:
            local[i] = False if mode == "file_revoke" else truth[i]
        scores[mode].update(notices=len(notice), transitions=1,
                            stale=sum(x and not y for x, y in zip(local, truth)),
                            denied=sum(y and not x for x, y in zip(local, truth)))
print(json.dumps(dict(metrics=scores, allowed={"".join(map(str, map(int, k))): v for k, v in states.items()})))
