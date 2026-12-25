"""Автономная сверка открытой выборки JSONL без импорта генератора."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from . import certify_many
from .validation import canonical, require


def summary(study, rows, certificates):
    if study == "I":
        return Counter(step["stop"] or "fresh" for p in certificates for step in p["steps"])
    if study == "II":
        counts = Counter()
        for row, proof in zip(rows, certificates):
            p = row["private"]
            if p["variant"] == "main":
                counts["main_solvable" if proof["solvable"] else "main_unresolved"] += 1
            counts["outside_visible_model"] += not proof["member"]
            counts["empty_model"] += not proof["worlds"]
            counts["budget_only"] += proof["budget_only"]
            counts["indistinguishable_pair"] += proof["indistinguishable_pair"] is not None
        return counts
    if study == "III":
        counts = Counter(p["variant"] for p in certificates)
        counts["support_checks_B"] = sum(len(m["supports"]) for p in certificates
                                         if p["variant"] in ("grid", "extra") for m in p["mirrors"])
        counts["refused_mirrors"] = sum(m["probe"] is None for p in certificates for m in p["mirrors"])
        return counts
    counts = Counter()
    for row, proof in zip(rows, certificates):
        counts["guaranteed"] += proof["guaranteed"] is not None
        counts["reliable"] += row["private"]["signal_kind"] == "reliable"
        counts["forbidden"] += proof["probe"] is None
        counts["absent"] += row["private"]["signal_kind"] == "absent"
    return counts


def check(source, entry):
    raw = source.read_bytes()
    require(sha256(raw).hexdigest() == entry["sha256"], "изменён файл выборки")
    study = source.stem.split("-")[-1]
    rows = [json.loads(line) for line in raw.splitlines()]
    require(len(rows) == entry["rows"], "неверное число строк")
    certificates = certify_many(study, rows)
    digest = sha256()
    for proof in certificates:
        digest.update(canonical(proof) + b"\n")
    return {"file": source.name, "source_sha256": entry["sha256"], "seed": entry["seed"],
            "n": entry["n"], "rows": len(rows), "certificates_sha256": digest.hexdigest(),
            "counts": summary(study, rows, certificates)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    entries = json.loads((args.directory / "manifest.json").read_text(encoding="utf-8"))
    manifest = {entry["file"]: entry for entry in entries}
    results = []
    for study in ("I", "II", "III", "IV"):
        for split in ("dev", "check", "check4" if study == "III" else "check32"):
            name = f"{split}-{study}.jsonl"
            results.append(check(args.directory / name, manifest[name]))
    with args.report.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(results, output, indent=2, sort_keys=True)
        output.write("\n")
    print("certified", sum(r["rows"] for r in results))


if __name__ == "__main__":
    main()
