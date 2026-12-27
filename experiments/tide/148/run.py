import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


from importlib import import_module

lab = import_module("experiments.tide.145.run")


folding = import_module("experiments.tide.147.run")


def trial(root):
    db, dest = Store(root / "before"), Store(root / "after")
    key = lab.write(db, folding.groups)
    packed, _ = folding.fold(lab.states(db, key))
    new = lab.write(dest, packed)
    offsets = []
    for group in folding.groups:
        offsets.append((offsets[-1] if offsets else 0) + len(group))
    rows = lab.history(dest, new, root / "packed.jsonl")
    stream = [entry for row in rows if row["action"] == "checkpointed"
              for entry in row["payload"]["entries"]]
    hits = events = 0
    for i, stop in enumerate(offsets):
        scratch = Store(root / f"scratch{i}")
        restored = lab.write(scratch, [stream[:stop]])
        hits += folding.view(scratch, restored, 3) == folding.view(db, key, 3+2*i)
        events += scratch.status()["events"]
    return dict(checkpoints=len(packed), offsets=offsets, hits=hits, scratch_events=events)


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
