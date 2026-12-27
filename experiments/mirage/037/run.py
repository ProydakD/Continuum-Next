import json
from pathlib import Path
from tempfile import TemporaryDirectory


def prefix_coverage(path, order, heavy):
    with path.open("wb") as stream:
        for task, age in order:
            length = 200 if heavy and task == 1 and age == 0 else 4
            stream.write(f"{task}:{age}:".encode() + b"x" * length + b"\n")
    raw = path.read_bytes()
    tasks = set()
    counts = []
    ends = []
    for pos, byte in enumerate(raw):
        if byte == 10:
            tasks.add(raw[ends[-1] if ends else 0])
            ends.append(pos + 1)
        counts.append(len(tasks))
    return counts, ends


def compare(path, heavy):
    order = [(i, age) for i in range(6) for age in range(5)]
    grouped, ends = prefix_coverage(path, order, heavy)
    braid, _ = prefix_coverage(path, sorted(order, key=lambda pair: pair[1]), heavy)
    assert len(grouped) == len(braid)
    cuts = range(1, len(grouped) + 1) if heavy else ends
    delta = [braid[c - 1] - grouped[c - 1] for c in cuts]
    return dict(size=len(grouped), cuts=len(cuts), wins=sum(d > 0 for d in delta),
                losses=sum(d < 0 for d in delta), max_gain=max(delta), min_gain=min(delta))


with TemporaryDirectory() as folder:
    file = Path(folder) / "bundle"
    print(json.dumps(dict(equal=compare(file, False), skewed=compare(file, True))))
