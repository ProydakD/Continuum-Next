"""Запуск из корня через стандартный ввод; только открытые/методические проекты."""

import json
import platform
from hashlib import sha256
from pathlib import Path

from experiments.continuum3_v4 import judge
from experiments.continuum3_v4.worlds import generate


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def verify():
    root = Path("experiments/continuum3_v4")
    sources = [*root.glob("worlds*.py"), root / "WORLDS.md", root / "test_worlds.py", *root.glob("judge*.py")]
    results = {
        "python": platform.python_version(),
        "sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(sources)},
        "checks": [],
    }
    ids = set()
    for phase, seed in (("open", 41224), ("check", 53224)):
        for direction in ("I", "II", "III", "IV", "V"):
            audit = getattr(judge, "audit_" + direction.lower())
            shown, hidden = sha256(), sha256()
            families = set()
            for index in range(26):
                public, private = generate(direction, phase, seed, index)
                project = public["project"]
                if project in ids or not audit(public, private)["valid"]:
                    raise ValueError(f"{direction} {phase} {index}")
                ids.add(project)
                families.add(public["family"])
                shown.update(canonical(public) + b"\n")
                hidden.update(canonical(private) + b"\n")
            results["checks"].append({
                "direction": direction, "phase": phase, "seed": seed, "families": sorted(families),
                "valid": 26, "public_jsonl_sha256": shown.hexdigest(), "private_jsonl_sha256": hidden.hexdigest(),
            })
    results["unique_projects"] = len(ids)
    return results


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2, sort_keys=True))
