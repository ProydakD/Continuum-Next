"""Память сегмента для любого начального состояния."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store


def segment(flags):
    out = list(range(3))
    for bad in flags:
        out = [2 if state == 2 else state + 1 if bad else 0 for state in out]
    return out


def observe(root):
    store = Store(root / "watch.db", actor="auditor")
    key = store.create_task("Count", "Export", "Inspect")["id"]
    store.claim_task(key, expected_revision=1)
    digest = lambda n: sha256(f"items\n{n}\n".encode()).hexdigest()
    entries = []
    for name in ("count", "match", "format"):
        entries += [
            dict(kind="claim", id=name, text=name, requires=["count"] if name == "match" else []),
            dict(kind="evidence", id="obs." + name, text=name, claim=name, stance="supports",
                 source=name, sha256=digest(16)),
        ]
    store.checkpoint_task(key, "Compare", "Counted", expected_revision=2, release=False, entries=entries)
    # Циклическое слово де Брёйна для всех 16 четырёхбитных окон.
    stream = "0000100110101111000"
    assert sorted(stream[i:i+4] for i in range(16)) == sorted(map("".join, product("01", repeat=4)))
    events = []
    for revision, digit in enumerate(stream, 3):
        store.verify_source(key, "obs.count", expected_revision=revision, conditions="local",
                            sha256=digest(16 - int(digit)), reason="audit")
        packet = store.handoff(key)
        events.append({c["id"]: c["state"] != "supported" for c in packet["claims"]})
    results = {}
    for name in ("match", "format"):
        counts = Counter()
        for start in range(16):
            expected = name == "match" and "11" in stream[start:start+4]
            flags = [e[name] for e in events[start:start+4]]
            for cut in (1, 2, 3):
                left, right = segment(flags[:cut]), segment(flags[cut:])
                decisions = dict(composed=right[left[0]] == 2, reversed=left[right[0]] == 2,
                                 last=flags[-1], unordered=sum(flags) >= 2)
                counts["cases"] += 1
                counts["alarms_expected"] += expected
                for rule, value in decisions.items():
                    counts["errors_" + rule] += value != expected
        results[name] = counts
    return results


with TemporaryDirectory() as work:
    print(json.dumps(observe(Path(work))))
