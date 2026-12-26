"""Быстрый повтор: сверить архивные часы, поток спецификации и живой малый тест."""

import argparse
from datetime import datetime, timezone
from functools import partial
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .controls import replay_clients
from .prototype import Optimized
from .report import records, summarize
from .streams import canonical, digest
from ..memory import provenance
from ..memory.control import check_project, open_project
from ..oracle import replay


def replay_series(source):
    inputs = records(source / "streams.jsonl")
    witnesses = {row["project"]: row for row in records(source / "reference.jsonl")}
    for stream in inputs:
        commands = stream["commands"]
        expected = witnesses[stream["project"]]
        values = replay(commands)
        it = iter(values)
        hashes = [digest(None if c["op"] == "reopen" else next(it)) for c in commands]
        if hashes != expected["step_sha256"] or digest(values) != expected["replies_sha256"]:
            raise ValueError(f"{source.name}: independent reply stream differs")
    report = summarize(source)
    if canonical(report) != (source / "diagnostic.json").read_bytes():
        raise ValueError(f"{source.name}: timer replay differs")
    if report["status"]["phase"] == "check" and not report["status"]["invalid"]:
        if json.loads((source / "roster.json").read_bytes()) != {"II": list(witnesses)}:
            raise ValueError("unexpected roster")
        pairs = []
        for project, arms in report["values"].items():
            for field, metric in (("T", "II"), ("P", "II_guard")):
                pairs.append(dict(metric=metric, project=project, candidate="OPT", reference="FULL",
                                  a=arms["OPT"][field], b=arms["FULL"][field], violations=0))
        if pairs != records(source / "rows.jsonl"):
            raise ValueError("unexpected panel values")
    return dict(status=report["status"], ratios=report["ratios"],
                diagnostic_sha256=digest(report), projects=list(witnesses))


def first_probe_validation(folder):
    """Отрицательный контроль не становится успешным производительным замером."""
    mismatches = []
    with gzip.open(folder / "events.jsonl.gz", "rb") as f:
        for row in f:
            e = json.loads(row)
            if e["probe"] and sum(e["probe"]["exclusive_ns"].values()) > e["cost"]:
                mismatches.append([e["arm"], e["step"]])
    if mismatches != [["FULL", 72], ["OPT", 72], ["OPT", 161]]:
        raise ValueError("different initial profiler failure")
    return mismatches


def verify(out, kit, source, wheel):
    out.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat()
    role = Path(__file__).parent
    prototype = (role / "prototype.py").read_bytes()
    restored = b"".join(row[1:] for row in (source / "prototype.patch").read_bytes().splitlines(True)
                        if row.startswith(b"+") and not row.startswith(b"+++"))
    if prototype != restored:
        raise ValueError("different prototype patch")
    series = {}
    for folder in sorted(source.iterdir()):
        if folder.is_dir() and (folder / "diagnostic.json").is_file() and (folder / "trials.jsonl").is_file():
            series[folder.name] = replay_series(folder)
    if not {"dev272", "scale272"} <= series.keys():
        raise ValueError("missing development evidence")
    failures = first_probe_validation(source / "profile272")
    open_input = open_project(kit, out)
    with TemporaryDirectory(dir=out) as temp:
        summary, events = check_project(partial(Optimized, wheel=wheel), open_input, Path(temp), "OPT")
        if not summary["ok"] or summary["answers"] != 19:
            raise ValueError("open II regression")
        clients = replay_clients(Path(temp) / "clients.db", wheel)
    (out / "clients.json").write_bytes(canonical(clients))
    (out / "events.jsonl").write_bytes(b"".join(canonical(e) + b"\n" for e in events))
    result = dict(started=started, ended=datetime.now(timezone.utc).isoformat(), wheel=provenance(wheel),
                  open=summary, prototype=sha256(prototype).hexdigest(),
                  first_probe_rejected=failures, replay=series)
    (out / "verified.json").write_bytes(canonical(result))
    print("verified", summary["answers"], "fresh open answers,", len(series), "recorded series")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    verify(**vars(parser.parse_args()))
