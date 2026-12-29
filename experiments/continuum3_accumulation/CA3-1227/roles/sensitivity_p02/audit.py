"""Сверка только первичной истории и технических witness. Без кода SQLFluff на хосте."""
from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
PRIVATE = LAB / "private" / HERE.name
WIT = LAB / "evidence/witness-p02-bridge1"
sys.path.insert(0, str(HERE.parent / "bridge_p02"))
import bridge
from p02_io import encode, sha, read, IMAGE, DOCKER

if not __debug__:
    raise RuntimeError("Run without -O")

PLAN = "0ca10d03d6b08b322bb6e169161e7a337e16ff9fd5561e720fb39f6f7d045b5d"
VERSION = "48b025a67478103f879e0b818de437aa31210334dce258fd8368dfc11e16cfb4"
assert sha((HERE / "PLAN.md").read_bytes()) == PLAN
assert (HERE.parent / "bridge_p02/CURRENT").read_text().strip() == VERSION
assert sha(encode(bridge._catalog())) == VERSION
QUEUE = [i for start in range(1, 21, 4) for i in range(start, 201, 20)]
PRIMARY = LAB / "private/chronology_p02/primary.jsonl"
LOCKED = LAB / "private/locked-hist02"
EXPORT = LAB / "export/hist02/cards.jsonl"


def table(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


def base(rows):
    return [r for r in rows if r["slot"] == 0]


def fixed(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != raw:
            raise RuntimeError(f"Different artifacts at {path.name}")
    else:
        with path.open("xb") as f:
            f.write(raw)


def digest(mapping):
    return sha(encode(mapping).rstrip())


def replacements(edits):
    return digest({p: sha(b) for p, b in edits.items()})


def witness(i, name):
    return json.loads((WIT / f"{i:03}-{name}.json").read_bytes())


primary = table(PRIMARY)
cards = base(table(EXPORT))
entries = base(table(LOCKED / "entries.jsonl"))
assert len(cards) == len(primary) == len(entries) == 200
assert sha(PRIMARY.read_bytes()) == "1790b4e159902c6d15a21a7e415ddaec337c13b29c116d3a0ea5c5a28b3816fa"


def check_binding(i):
    assert i in range(1, 201)
    old, locked, card = primary[i - 1], entries[i - 1], cards[i - 1]
    key = card["key"]
    desc = bridge.describe(key)
    assert old["step"] == locked["step"] == card["step"] == i
    assert old["id"] == locked["key"] == key
    assert digest(locked) == card["entry"]
    assert desc["task"] == locked["prompt"]
    assert old["task"] == sha(desc["task"].encode()) == card["task"]
    for field in ("pre_rev", "next_rev"):
        assert desc[field] == old[field] == card[field] == locked[field]
    assert card["judge"] == desc["judge"]
    package = json.loads(read(desc["judge"]))
    assert package["oracle"] == old["judge"]
    assert package["pre"] == bridge._catalog()["cards"][key]["pre"]
    assert package["docker"] == DOCKER and package["image"] == IMAGE
    assert package["runtime"] == bridge._catalog()["runtime"]
    oracle = json.loads(read(package["oracle"]))
    code = read(oracle["code"])
    kind = old["spec_kind"]
    assert kind in ("judge.py", "projection_judge.py", "rule_judge.py")
    assert code == (HERE.parent / "field_p02" / kind).read_bytes()
    checks = oracle["checks"]
    assert checks["dialect"] == old["dialect"]
    assert len(checks["positive"]) == old["positive_count"]
    return card, checks, oracle["code"]


def reference(i):
    card, _, _ = check_binding(i)
    key = card["key"]
    _, before = bridge._card(key)
    _, after = bridge._card("after:" + key)
    paths = card["source_files"]
    assert set(paths) == set(primary[i-1]["source_paths"]) == set(entries[i-1]["source_paths"])
    edits = {p: read(after["files"][p]) for p in paths if after["files"][p] != before["files"][p]}
    assert replacements(edits) == witness(i, "reference")["trial"]["edit"]
    bridge._validate(before, edits)
    return edits


def census():
    meta = [r for r, e in zip(table(LOCKED / "metadata.jsonl"), table(LOCKED / "entries.jsonl"), strict=True)
            if e["slot"] == 0]
    scope = table(WIT / "scope.jsonl")
    assert len(scope) == len(meta) == 200
    assert json.loads((WIT / "start.json").read_bytes())["inputs"]["bridge"] == bridge._catalog()["runtime"]["bridge.py"]
    out = []
    for i, (m, s) in enumerate(zip(meta, scope), 1):
        card, spec, code = check_binding(i)
        assert s["id"] == card["key"] and s["step"] == i and s["scope_ok"]
        assert s["visible"] == digest(m["visible"]) == card["visible"]
        assert bridge._card(card["key"])[1]["files"] == m["visible"]
        assert m["entry_hash"] == card["entry"] and m["card_hash"] == card["metadata"]
        assert all(m[k] == card[k] for k in ("judge", "task", "snapshot"))
        assert reference(i)
        checks = spec["positive"]
        kinds = [t.get("state", spec.get("projection")) if isinstance(t, dict) else "parse" for t in checks]
        assert len(set(t if isinstance(t, str) else t["sql"] for t in checks)) == len(checks)
        mode = spec.get("projection", "rule" if spec.get("rule") else "parse")
        if mode == "parse":
            assert "report malformed SQL, and preserve existing behavior." in entries[i-1]["prompt"]
        if mode == "rule":
            assert sorted(kinds) in [["clean", "warning"], ["clean", "fix"]]
        passes = {}
        receipts = {}
        for variant in ("parent", "reference", "wrong"):
            w = witness(i, variant)
            assert w["ok"] and w["trial"]["step"] == i and w["trial"]["id"] == card["key"]
            assert w["trial"]["variant"] == variant and w["trial"]["judge"] == card["judge"]
            a = w["assessment"]
            assert a["success"] == int(variant == "reference")
            ev = a["evidence"]
            assert ev["attempts"] == 3 and ev["stable"] and ev["checks"] == len(checks)
            assert len(set(ev["passed"])) == 1 and len(ev["passed"]) == 3
            passes[variant] = ev["passed"][0]
            assert (passes[variant] == len(checks)) == bool(a["success"])
            receipts[variant] = digest(w)
        out.append(dict(step=i, selected=i in QUEUE, mode=mode, positive=kinds, witness=passes,
                        receipts=receipts, judge=card["judge"], task=card["task"], code=code,
                        dialect=spec["dialect"]))
    fixed(HERE / "coverage.jsonl", b"".join(map(encode, out)))
    print("verified", len(out), Counter((r["mode"], len(r["positive"])) for r in out))
    print("types", Counter(k for r in out for k in r["positive"]))
    print("dialects", len(set(r["dialect"] for r in out)))
    print("matched counts (S vs wrong)", Counter((r["witness"]["parent"], r["witness"]["wrong"]) for r in out))


if __name__ == "__main__":
    census()
