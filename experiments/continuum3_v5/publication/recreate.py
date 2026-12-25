"""Восстановить синтетические входы после закрытия протокола. Ни одного внешнего запроса."""
from argparse import ArgumentParser
from itertools import islice
from pathlib import Path
import json

from ..worlds import generate
from .audit import read, require, sha


def rebuild(data, study, destination, block=None):
    spec = read(data / "prereg.json")["studies"][study]
    stream = generate(study, "final", spec["seed"], spec["n"])
    locks = data / "assignments/locks"
    if study == "III":
        require(type(block) is int and 0 <= block < spec["n"], "provide a valid block index")
        name = f"b{block:04d}"
        stream = islice(stream, block * 166, (block + 1) * 166)
        expected = read(data / "assignments/III/index.json")["blocks"][name]["source"]
    else:
        require(block is None, "--block applies only to III")
        expected = read(locks / (study + "-assignments.json"))["source"]
    with destination.open("xb") as f:
        for record in stream:
            f.write((json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
    require(sha(destination) == expected, "worlds hash mismatch (check Python version)")
    return expected


def project(data, source, destination, block, workers):
    from ..model_eval.history import prepare
    from ..model_eval.branches import build_plan
    from ..model_eval.plans import read_lines
    from ..oracle import certify_many, verify_rules
    from ..oracle.validation import canonical
    from ..measurement.__main__ import prepare as calibrate

    directory = data / "assignments/III"
    sealed = read(directory / "columns.json")["blocks"][f"b{block:04d}"]
    extra = read(data / "clarifications.json")
    require(sha(source) == sealed["source"], "different input")
    history = destination.with_name(destination.name + ".history")
    journals = prepare(source, history, workers)
    require(journals["scripts"]["core"] == "2.7.2" and journals["equal_mirrors"] == 332
            and journals["comparison_sha256"] == sealed["comparison"], "projection mismatch")
    plan = build_plan(source, destination, "final", directory / "selection.json")
    require(plan["assignments"] == 5976 and plan["blocks"] == 1, "wrong assignment count")
    proofs = certify_many("III", read_lines(source))
    verify_rules(proofs, read_lines(destination / "rules.jsonl"))
    certs = destination / "certs.jsonl"
    with certs.open("xb") as stream:
        for proof in proofs:
            stream.write(canonical(proof) + b"\n")
    calibrate(source, certs, destination / "meter", extra["device_seed"])
    for name, file in (("assignments", "assignments.jsonl"), ("visibility", "visibility.jsonl"),
                       ("certificates", "certs.jsonl"), ("devices", "meter/devices.json"),
                       ("rules", "rules.jsonl")):
        require(sha(destination / file) == sealed[name], f"mismatch: {name}")
    return plan["assignments_sha256"]


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("study", choices=("I", "II", "III", "IV"))
    cli.add_argument("source", type=Path, help="new file, UTF-8 JSONL")
    cli.add_argument("--data", type=Path, default=Path("artifacts/continuum3-v5"))
    cli.add_argument("--block", type=int, help="III only: zero-based block number")
    cli.add_argument("--project", type=Path, help="III only: new local comparison and plan, no dispatch")
    cli.add_argument("--workers", type=int, default=1)
    args = cli.parse_args()
    if args.project and args.study != "III":
        cli.error("--project applies only to III")
    print("worlds", rebuild(args.data, args.study, args.source, args.block))
    if args.project:
        print("assignments", project(args.data, args.source, args.project, args.block, args.workers))
