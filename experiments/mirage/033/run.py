import json
from pathlib import Path
from tempfile import TemporaryDirectory

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.ledger import canonical, require_complete_handoff


def measure(root, changing):
    bodies = {}
    snapshots = []
    for i in range(12):
        rows = [dict(id=j, note=f"проверка {i if changing else 0} " * 16) for j in range(10)]
        packet = dict(entries=rows, totals={"entries": len(rows)}, step=i)
        full = root / f"full{i}"
        full.write_bytes(canonical(packet).encode())
        key = canonical(packet.pop("entries")).encode()
        if key not in bodies:
            bodies[key] = f"body{len(bodies)}"
            (root / bodies[key]).write_bytes(key)
        spine = root / f"spine{i}"
        spine.write_bytes(canonical(dict(packet, body=bodies[key])).encode())
        snapshots.append((full, spine))

    def restore(pair):
        full, spine = pair
        copy = json.loads(spine.read_bytes())
        copy["entries"] = json.loads((root / copy.pop("body")).read_bytes())
        require_complete_handoff(copy, "test")
        return canonical(copy).encode() == full.read_bytes()

    sizes = dict(full=sum(a.stat().st_size for a, _ in snapshots),
                 packed=sum(b.stat().st_size for _, b in snapshots)
                 + sum((root / name).stat().st_size for name in bodies.values()))
    exact = sum(map(restore, snapshots))
    (root / "body0").unlink()
    unavailable = 0
    for pair in snapshots:
        try:
            restore(pair)
        except FileNotFoundError:
            unavailable += 1
    return dict(sizes, exact=exact, unavailable=unavailable)


results = {}
for mode in ("fixed", "changing"):
    with TemporaryDirectory() as folder:
        results[mode] = measure(Path(folder), mode == "changing")
print(json.dumps(results))
