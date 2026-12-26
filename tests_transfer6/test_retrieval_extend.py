"""Исполнить только две недостающие открытые семьи и пересчитать весь check.

Все генераторы, ограничения, алгоритмы, процедуры измерения и судья — без
изменений из первой попытки. Срок и причины уточнения калибровки — в RUN.md.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from experiments.continuum3_v6.memory import provenance
from experiments.continuum3_v6.retrieval.cases import assignments, grids
from experiments.continuum3_v6.retrieval.replay import recalculate, save
from experiments.continuum3_v6.retrieval.run import append, code, lines, perform, proof_for, utc, write
from experiments.continuum3_v6.retrieval.selection import pack
from experiments.continuum3_v6.worlds import generate


PROJECTS = ["083afc5fafa93e60", "2571c97b07152859", "1d11f673c0d31bb1"]
INPUTS = ("cases.jsonl", "assignments.jsonl")
RAW = ("events.jsonl", "profiles.jsonl", "proofs.jsonl")


def file_sha(path):
    return sha256(path.read_bytes()).hexdigest()


def execute(target, index, wheel, frozen):
    target.mkdir()
    with tempfile.TemporaryDirectory(dir=target) as workspace:
        for rows, cases in grids(generate("V", "check", index), "check", index):
            if cases != [next(frozen) for _ in cases]:
                raise ValueError("input drift")
            with tempfile.TemporaryDirectory(dir=workspace) as temp:
                folder = Path(temp)
                (folder / "events.json").write_bytes(pack(rows))
                for storage in cases[0]["order"]:
                    perform(target, cases, storage, folder, wheel)
            append(target / "proofs.jsonl", *(proof_for(rows, case) for case in cases))
    if next(frozen, None) is not None:
        raise ValueError("unexecuted cases")


def extend(pilot, out, wheel):
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(out)
    out.mkdir(exist_ok=True, parents=True)
    prior = json.loads((pilot / "manifest.json").read_bytes())
    summary, _, _ = recalculate(pilot)
    if (prior["code"] != code() or prior["core"] != provenance(wheel)
            or prior["mode"] != "pilot" or summary["projects"] != PROJECTS[:1]
            or summary["n"] != 672 or summary != json.loads((pilot / "summary.json").read_bytes())):
        raise ValueError("pilot mismatch")
    prior_files = {name: file_sha(pilot / name) for name in
                   (*INPUTS, *RAW, "manifest.json", "freeze.json", "complete.json")}
    write(out / "manifest.json", dict(prior, calibration_start=utc(),
                                      controller_sha256=file_sha(Path(__file__)), prior=prior_files))
    for name in (*INPUTS, *RAW):
        (out / name).write_bytes((pilot / name).read_bytes())
    tasks = {}
    for index in (1, 2):
        assigned = []
        for _, group in grids(generate("V", "check", index), "check", index):
            if any(c["project"] != PROJECTS[index] for c in group):
                raise ValueError("family mismatch")
            append(out / "cases.jsonl", *group)
            append(out / "assignments.jsonl", *(a for c in group for a in assignments(c)))
            assigned.extend(group)
        tasks[index] = iter(assigned)
    write(out / "roster.json", {"V": PROJECTS})
    write(out / "freeze.json", dict(utc=utc(), inputs={name: file_sha(out / name) for name in INPUTS},
                                    previous=json.loads((pilot / "freeze.json").read_bytes())))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {i: pool.submit(execute, out / f"part-{i}", i, str(wheel.resolve()), tasks[i]) for i in tasks}
        for index, result in futures.items():
            result.result()
            for name in RAW:
                with (out / name).open("ab") as stream:
                    stream.write((out / f"part-{index}" / name).read_bytes())
    if code() != prior["code"] or any(file_sha(pilot / k) != v for k, v in prior_files.items()):
        raise ValueError("changed modules or previous pilot")
    write(out / "complete.json", dict(utc=utc(), projects=PROJECTS))
    return 0 if save(out, out) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Калибровка V на всех трёх открытых check")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pilot", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(extend(args.pilot, args.out, args.wheel))
