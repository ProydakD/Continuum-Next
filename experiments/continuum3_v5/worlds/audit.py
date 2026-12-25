"""Проверка воспроизведения открытых входов и разделения происхождений."""

import argparse
import hashlib
import json
from collections import Counter
from itertools import zip_longest
from pathlib import Path

from . import generate


def structure(study: str, visible: dict) -> tuple:
    """Инвариант при произвольной замене ID, даже с перестановкой записей."""
    if study == "I":
        groups = Counter(event["group"] for event in visible["history"])
        return tuple(sorted(groups.values()))
    if study == "II":
        return (len(visible["parts"]),)
    if study == "III":
        view = visible["mirrors"][0]
        return len(view["inputs"]), len(view["probes"]), len(view["history"])
    if study == "IV":
        return len(visible["path"]), len(set(visible["path"]))
    raise ValueError(study)


def audit(directory: Path) -> list[dict]:
    """Проверить открытые dev и check. Не генерирует и не открывает финал."""
    results = []
    identities = set()
    for study_index, study in enumerate(("I", "II", "III", "IV"), 1):
        size = 4 if study == "III" else 32
        dev_shapes, dev_origins = set(), set()
        plans = [
            ("dev", 51225, 1, "dev"),
            ("check", 51225, 1, "check"),
            ("check", 2725000 + study_index, size, f"check{size}"),
        ]
        for split, seed, n, prefix in plans:
            path = directory / f"{prefix}-{study}.jsonl"
            sha = hashlib.sha256()
            origins, shapes = set(), set()
            expected = generate(study, split, seed, n)
            with path.open("rb") as stream:
                for line, (raw, row) in enumerate(zip_longest(stream, expected), 1):
                    if row is None or raw is None:
                        raise ValueError(f"{path.name}:{line}: length mismatch")
                    payload = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                    if raw != (payload + "\n").encode():
                        raise ValueError(f"{path.name}:{line}: content mismatch")
                    sha.update(raw)
                    identity = (row["project"], row["case"])
                    if identity in identities:
                        raise ValueError(f"{path.name}:{line}: duplicate assignment")
                    identities.add(identity)
                    origins.add(row["private"]["origin"])
                    shapes.add(structure(study, row["visible"]))
            if len(origins) != n or shapes & dev_shapes or origins & dev_origins:
                raise ValueError(f"{path.name}: split overlap or wrong unit count")
            if split == "dev":
                dev_shapes, dev_origins = shapes, origins
            results.append(dict(file=path.name, seed=seed, n=n, rows=line, sha256=sha.hexdigest(),
                                structures=sorted(shapes)))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(audit(parser.parse_args().directory), indent=2))
