import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


from importlib import import_module

lab = import_module("experiments.tide.145.run")


groups = [lab.batches[0], [dict(lab.evidence("extra"), source="bench:2")],
          lab.batches[1], [dict(lab.batches[1][0], target="extra")]]


def view(db, key, revision):
    packet = db.handoff(key, revision=revision)
    return (packet["claims"][0]["state"],
            sorted(e["id"] for e in packet["evidence"] if not e.get("withdrawal")))


def fold(trace):
    packed, addresses = [], {}
    for i, group in enumerate(groups):
        if not i or trace[i] != trace[i-1]:
            packed.append([])
        packed[-1].extend(group)
        addresses[3+2*i] = 1+2*len(packed)
    return packed, addresses


def trial(root):
    db, dest = Store(root / "before"), Store(root / "after")
    key = lab.write(db, groups)
    packed, addresses = fold(lab.states(db, key))
    new = lab.write(dest, packed)
    pairs = [(view(db, key, i), view(dest, new, j)) for i, j in addresses.items()]
    return dict(checkpoints=len(packed), status=sum(a[0] == b[0] for a, b in pairs),
                active_sets=sum(a[1] == b[1] for a, b in pairs), pairs=pairs)


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
