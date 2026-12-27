import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import ConflictError, Store


from importlib import import_module

lab = import_module("experiments.tide.145.run")


def trial(root):
    db = Store(root / "before")
    groups = [lab.batches[0], [dict(lab.evidence("extra"), source="bench:2")]]
    key = lab.write(db, groups)
    trace = lab.states(db, key)
    reduced = [g for i, g in enumerate(groups) if not i or trace[i] != trace[i-1]]
    results = {}
    for mode, parts in (("compact", reduced), ("complete", groups)):
        dest = Store(root / mode)
        new = lab.write(dest, parts + [lab.batches[1]])
        results[mode] = dict(retained=len(parts), before_after=lab.states(dest, new)[-2:])
    return results


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(trial(Path(temp))))
