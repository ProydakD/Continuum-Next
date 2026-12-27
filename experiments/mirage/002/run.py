import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tempfile import TemporaryDirectory

from continuum_next import Store


def create(store, profiles):
    key = store.create_task("trial", "inspect", "open", version="app")["id"]
    store.claim_task(key, expected_revision=1)
    entries = []
    for name in sorted(set("".join(profiles.values()))):
        entries.append(dict(kind="claim", id=name, text="Item " + name))
        for env, names in profiles.items():
            if name in names:
                entries.append(dict(kind="evidence", id=name + env, claim=name,
                                    stance="supports", conditions=env, text="OK",
                                    source=name + env, version="1"))
    store.checkpoint_task(key, "read", "more", expected_revision=2, entries=entries)
    return key


def measure(profiles):
    with TemporaryDirectory() as root:
        store = Store(Path(root) / "journal.db")
        key = create(store, profiles)
        table = {}
        for env in profiles:
            rows = store.brief(key, version="app", conditions=env, strict=True)
            table[env] = [row["claim"] for row in rows["decisions"]]
    widths = [sum(name in items for items in table.values())
              for names in table.values() for name in names]
    return dict(matrix=table, direct=len(widths), unique=widths.count(1),
                no_question=len(widths) if len(table) == 1 else 0)


print(json.dumps(dict(shared=measure(dict(prod="abc", stage="abd", dev="aef", qa="aef")),
                      distinct=measure(dict(prod="ab", stage="cd", dev="ef", qa="gh")))))
