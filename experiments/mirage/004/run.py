import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from itertools import permutations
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


def measure(table, mode):
    changes = visible = 0
    for order in permutations(table):
        last = [None] * 6
        seats = []
        for env in order:
            active = table[env]
            if mode == "reserved":
                seats.extend(c for c in active if c not in seats)
                screen = [c if c in active else None for c in seats[:6]]
            elif mode == "reuse":
                screen = [c if c in active else None for c in last]
                for c in active:
                    if c not in screen and None in screen:
                        screen[screen.index(None)] = c
            else:
                screen = active[:6]
            screen += [None] * (6 - len(screen))
            visible += sum(c is not None for c in screen)
            changes += sum(a != b and None not in (a, b) for a, b in zip(last, screen))
            last = screen
    return dict(visible=visible, swaps=changes)


def trial(profiles):
    with TemporaryDirectory() as root:
        store = Store(Path(root) / "journal.db")
        key = create(store, profiles)
        table = {env: [row["claim"] for row in store.brief(
            key, version="app", conditions=env, strict=True)["decisions"]] for env in profiles}
    return {mode: measure(table, mode) for mode in ("dense", "reuse", "reserved")}


print(json.dumps(dict(small=trial(dict(dev="abce", qa="bcdf", prod="acdf")),
                      churn=trial(dict(dev="abcde", qa="cefgh", prod="achij")))))
