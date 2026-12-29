"""Воспроизводимые мутации только исторических правок; без checkout и без записи в материалы опыта."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit as a
import run


def construct(step, ops):
    edits = a.reference(step)
    _, state = a.bridge._card(a.cards[step-1]["key"])
    for filename, old, *args in ops:
        candidates = [p for p in state["files"] if p.endswith("/" + filename + ".py")]
        assert len(candidates) == 1, (step, filename, candidates)
        path = candidates[0]
        if old == "@parent":
            del edits[path]
            continue
        new = args[0]
        count = args[1] if len(args) > 1 else 1
        segment = args[2] if len(args) > 2 else None
        before = a.read(state["files"][path])
        text = edits.get(path, before).decode()
        split = text.index(segment) if segment else 0
        assert text[split:].count(old) == count, (step, filename, old, text[split:].count(old))
        assert new != old and count > 0
        content = (text[:split] + text[split:].replace(old, new)).encode()
        if content == before:
            edits.pop(path,None)
        else:
            edits[path] = content
    a.bridge._validate(state, edits)
    assert edits
    return edits


def data(batch):
    registry = []
    observed = {}
    seen = set()
    for path in sorted(a.PRIVATE.glob(f"{batch}-*.jsonl")):
        for record in a.table(path):
            idx, label = record["step"], record["id"]
            assert idx in a.QUEUE and label not in seen and label.startswith(f"{idx:03}-")
            seen.add(label)
            try:
                edits = construct(idx,record["ops"])
                edit = a.replacements(edits)
                assert all(edit != a.witness(idx,k)["trial"]["edit"] for k in ("parent","reference","wrong")), "duplicate witness"
                assert all(edit != p["edit"] for p in registry)
                pos = record["focus"]
                category, expected = run.REGISTRY[idx-1]["goals"][pos]
                assert category == {"negative":"guard", "positive":"goal", "retention":"keep",
                                    "sibling":"sibling", "adjunct":"aux", "alternative":"goal"}[record["family"]]
            except (AssertionError, KeyError, ValueError) as exc:
                print(label, "invalid", repr(exc))
                continue
            observed[label] = edits
            registry.append(dict(step=idx, variant=label, family=record["family"], focus=pos, expected=expected,
                                 material=a.digest(record), edit=edit, judge=a.cards[idx-1]["judge"],
                                 script=run.REGISTRY[idx-1]["script"]))
    assert len(registry) == len(seen) and registry
    if batch == "variants":
        assert list(dict.fromkeys(r["step"] for r in registry)) == a.QUEUE
    return registry, observed


def seal(batch,registry):
    file = a.HERE / f"{batch}.jsonl"
    a.fixed(file, b"".join(map(a.encode, registry)))
    proof = dict(batch=batch, seal=run.SEAL, registry=a.sha(file.read_bytes()), count=len(registry),
                 implementation={name:a.sha((a.HERE / name).read_bytes()) for name in ("run.py","variants.py")})
    lock = a.HERE / f"{batch}.sealed.json"
    if not lock.exists():
        a.fixed(lock, a.encode(proof | dict(utc=run.utc())))
    stored = json.loads(lock.read_bytes())
    del stored["utc"]
    assert stored == proof
    binding = a.sha(lock.read_bytes())
    print(batch,len(registry),binding,flush=True)
    return binding


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", default="variants", choices=["variants","supplement"])
    parser.add_argument("--op", choices=["dry", "seal", "measure", "repeat"], default="dry")
    parser.add_argument("--binding")
    parser.add_argument("--steps", nargs="+",type=int)
    args = parser.parse_args()
    registry, rows = data(args.batch)
    if args.op == "dry":
        print("ready",len(registry))
    else:
        binding = seal(args.batch,registry)
        if args.op != "seal":
            assert args.binding == binding
            for r in registry:
                i,v = r["step"],r["variant"]
                if args.steps and i not in args.steps:
                    continue
                folder = args.batch + ("-replicated" if args.op=="repeat" else "")
                for kind in (["check","judge"] if args.op == "measure" else ["check"]):
                    path = a.HERE / "receipts" / folder / f"{v}-{kind}.json"
                    run.once(i,v,rows[v],r["edit"],kind=="judge",path,binding)
