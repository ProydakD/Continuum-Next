"""Пересчитать III check по опубликованным пробам и воспроизвести вторичный прибор."""
from collections import defaultdict
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
import gzip
import json
import shutil

from ..measurement.__main__ import score
from ..model_eval.tables import aggregate
from ..worlds import generate
from .audit import read, require, sha, stream, unique
from .roster import digest


def decisions(directory, spec):
    roster = list(stream(directory / "roster.jsonl"))
    metadata = {r["project"]: r for r in roster}
    tasks = generate("III", "check", spec["pilot_seed"], spec["n_check"])
    worlds = unique(tasks, "project")
    proofs = unique(stream(directory / "certs.jsonl"), "project")
    require(worlds.keys() == proofs.keys() == metadata.keys(), "unaligned open worlds")
    for p, world in worlds.items():
        require(proofs[p]["row_sha256"] == digest(world), "wrong certificate")
    by_project = defaultdict(lambda: defaultdict(list))
    for row in stream(directory / "observations.jsonl.gz"):
        p, index = row["project"], ("m0", "m1").index(row["world"])
        cert = proofs[p]["mirrors"][index]
        view = worlds[p]["visible"]["mirrors"][index]
        probe = (row["choice"] or {}).get("probe")
        approved = row["valid"] and probe == cert["probe"]
        required = cert["supports"] if cert["probe"] is not None else []
        backed = approved and row["choice"]["supports"] == required
        require(approved == row["correct"] and backed == row["supported"]
                and row["required_refusal"] == (cert["probe"] is None)
                and row["false_confidence"] == (probe is not None and not approved),
                "incorrect choice grading")
        require(metadata[p]["case"] == row.pop("case") and view["domain"] == row.pop("domain"),
                "incorrect mirror labels")
        for field, value in metadata[p]["private"].items():
            require(row.pop(field) == value, "wrong task metadata")
        branch = row.pop("analysis_branch")
        by_project[p][row["role"], branch].append(row)
    require(worlds.keys() == by_project.keys(), "missing projects")
    return roster, by_project


def recount(data):
    directory = data / "checks/III"
    spec = read(data / "prereg.json")["studies"]["III"]
    roster, by_project = decisions(directory, spec)
    meter = directory / "meter"
    with TemporaryDirectory() as work:
        root = Path(work)
        tables = root / "tables"
        outcome = aggregate(tables, roster, by_project.items())
        hashes = read(directory / "summary.json")["files"]
        for filename, expected in hashes.items():
            produced = tables / filename
            if filename == "observations.jsonl":
                with gzip.open(directory / (filename + ".gz"), "rb") as public:
                    expected = file_digest(public, "sha256").hexdigest()
            require(sha(produced) == expected, "different table: " + filename)
        with gzip.open(directory / "visibility.jsonl.gz", "rb") as src:
            with (root / "visibility").open("xb") as target:
                shutil.copyfileobj(src, target)
        probe = score(meter, root / "visibility", tables / "observations.jsonl", root / "actions")
        stored = read(meter / "summary.json")
        with gzip.open(meter / "actions.jsonl.gz", "rb") as f:
            require(probe["actions"] == stored["actions"] == file_digest(f, "sha256").hexdigest(),
                    "different first-action trace")
        require(stored["totals"] == read(root / "actions/summary.json")["totals"], "action totals")
    return dict(observations=outcome["observations"], tables=len(hashes), actions=probe["actions"])


if __name__ == "__main__":
    from argparse import ArgumentParser

    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, default=Path("artifacts/continuum3-v5"))
    print(json.dumps(recount(cli.parse_args().data)))
