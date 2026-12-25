"""III: объединение неперекрывающихся полных блоков одной финальной серии."""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

from .branches import BRANCHES
from .forms import MODELS, compact
from .plans import file_hash, read_lines, save, validate_blocks
from .receipts import require
from .tables import aggregate


def final_parts(parts, expected):
    rows, seals = [], []
    seen_blocks, seen_origins = set(), set()
    identity = None
    for folder in parts:
        summary = json.loads((folder / "summary.json").read_bytes())
        require(summary["phase"] == "final", "not a final series")
        for name, signature in summary["files"].items():
            require(Path(name).name == name and file_hash(folder / name) == signature, f"changed {name}")
        version = {k: summary[k] for k in ("builder", "selection_sha256", "scoring")}
        require(identity is None or identity == version, "different builders, selection or scoring")
        identity = version
        for name, signature in version["scoring"].items():
            require(file_hash(Path(__file__).with_name(name)) == signature, f"scoring drift: {name}")
        part = list(read_lines(folder / "roster.jsonl"))
        count = validate_blocks(part)
        require(count == summary["blocks"] and summary["observations"] == 36 * len(part),
                "incomplete part")
        blocks = {r["private"]["block"] for r in part}
        origins = {r["private"]["origin"] for r in part}
        require(not (blocks & seen_blocks or origins & seen_origins), "overlapping block or origin")
        seen_blocks.update(blocks)
        seen_origins.update(origins)
        rows.extend(part)
        seals.append(file_hash(folder / "summary.json"))
    require(len(seen_blocks) == expected and validate_blocks(rows) == expected, "wrong final block count")
    return rows, identity, seals


def observations(parts, roster, db):
    projects = {row["project"]: row for row in roster}
    db.execute("CREATE TABLE confirmations (id TEXT PRIMARY KEY)")
    for folder in parts:
        for project, group in groupby(read_lines(folder / "observations.jsonl"), key=lambda m: m["project"]):
            require(project in projects, "duplicate or unknown project")
            row = projects.pop(project)
            by_arm = defaultdict(list)
            for record in group:
                require(record["case"] == row["case"] and record["domain"] == row["domain"]
                        and all(record[k] == v for k, v in row["private"].items()), "roster drift")
                key = record["role"], record.pop("analysis_branch")
                require(key[0] in MODELS and key[1] in BRANCHES and record["branch"] == key[1]
                        and record["series"] == "III-final-v1", "invalid final observation")
                for name in ("case", "domain", *row["private"]):
                    record.pop(name)
                if record["transport"] == "received":
                    try:
                        db.execute("INSERT INTO confirmations VALUES(?)", (record["response_id"],))
                    except sqlite3.IntegrityError as exc:
                        raise ValueError("reused response across shards") from exc
                by_arm[key].append(record)
            require(len(by_arm) == len(MODELS) * len(BRANCHES), "missing arm")
            yield project, by_arm
    require(not projects, "missing final project")


def combine(out, parts, expected):
    rows, version, seals = final_parts(parts, expected)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp, closing(sqlite3.connect(Path(tmp) / "index")) as db:
        result = aggregate(out, rows, observations(parts, rows, db))
    result.update(**version, phase="combined-final", part_summary_sha256=seals,
                  combine_sha256=file_hash(Path(__file__)))
    save(out / "summary.json", [result])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("parts", nargs="+", type=Path)
    parser.add_argument("--expected", type=int, required=True)
    args = parser.parse_args()
    print(compact(combine(args.out, args.parts, args.expected)))
