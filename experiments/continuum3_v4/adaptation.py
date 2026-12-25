"""IV. Собственные траектории, предварительная регистрация и пересчёт."""
from dataclasses import asdict
from fractions import Fraction
import gzip
from pathlib import Path
from statistics import mean

from .adaptation_policy import CELLS, POLICIES, Params, Policy
from .adaptation_records import Step, Trace, execute
from .evidence import digest, file_hash, read, require, save
from .judge import audit_iv


# Сетка и все 30 строк отбора: roles/A/selection.json, только два открытых мира.
BASELINE = "WINDOW32"
ADAPT = Params(0.5, 0.25, 0)
LOG = "adaptation.jsonl.gz"
MANIFEST = "adaptation.json"


def _config():
    return {"protocol": "continuum.transfer/4:IV.1", "baseline": BASELINE,
            "policies": list(POLICIES), "adapt": asdict(ADAPT), "smoothing": 1,
            "window": 32, "audit_windows": [4, 4], "steps": 128, "evaluation": 64,
            "probe_budget": 4, "audit_cost": 1, "tie": "method_ascending"}


def cell_score(rows: list[Step], s: int) -> dict:
    window = [r for r in rows if r.area == 0 and s <= r.step < s + 64]
    score = {k: sum(r.counts[k] for r in window) for k in ("solved", "eligible")}
    require(score["eligible"] > 0, "empty IV denominator")
    return score


def _primary(traces, s):
    branches, details = {}, {}
    for name in POLICIES:
        rows = [r for cell in CELLS for r in traces[name, cell]]
        branches[name] = {k: sum(r.counts[k] for r in rows) for k in ("solved", "eligible", "cost")}
        branches[name]["errors"] = sum(r.counts["error"] for r in rows)
        cells = {c: cell_score(traces[name, c], s) for c in CELLS}
        rates = {c: Fraction(v["solved"], v["eligible"]) for c, v in cells.items()}
        details[name] = {"changed": float(mean(rates[c] for c in CELLS[1:])),
                         "stable": float(rates["000"]), "cells": cells}
    return {"branches": branches, "details": details}


def _series(stream, project, public=None, private=None):
    """Запись и автономный пересчёт проходят те же 4096 назначений в заданном порядке."""
    traces, tasks = {}, {}
    for cell in CELLS:
        tasks[cell] = []
        known = {}
        for name in POLICIES:
            policy = Policy(name, ADAPT)
            series = traces[name, cell] = []
            for i in range(128):
                trace = Trace(stream, project, name, cell, i + 1)
                if public is not None:
                    row = execute(policy, public["scenarios"][cell][i],
                                  private["scenarios"][cell][i], trace.write)
                else:
                    # Отдельная проверка предъявленного префикса, включая тарифы.
                    row = execute(policy, None, None, trace.replay)
                if name == POLICIES[0]:
                    tasks[cell].append(trace.task)
                require(tasks[cell][i] == trace.task and row.area == tasks["000"][i]["area"],
                        "unpaired IV inputs")
                require(known.setdefault((i, "method"), row.method) == row.method,
                        "unpaired IV methods")
                if row.cause is not None:
                    require(known.setdefault((i, "cause"), row.cause) == row.cause,
                            "unpaired IV causes")
                row.counts["trace_bytes"] = trace.event_bytes
                series.append(row)
            require(len({r.task for r in series}) == 128, "duplicate IV task")
    return traces, digest(tasks)


def run_project(public: dict, private: dict, work: Path) -> dict:
    audit = audit_iv(public, private)
    project = public["project"]
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    require(not (work / MANIFEST).exists(), "IV project already exists")
    with gzip.GzipFile(work / LOG, "xb", compresslevel=2, mtime=0) as stream:
        traces, inputs = _series(stream, project, public, private)
    s = private["s"]
    metadata = dict(project=project, family=public["family"], s=s, audit=audit,
                    config=_config(), tasks_sha256=inputs, judge_sha256=digest(private),
                    log_sha256=file_hash(work / LOG))
    save(work / MANIFEST, dict(metadata, seal=digest(metadata)))
    return _primary(traces, s)


def load_project(work: Path):
    """Не требует скрытой разметки или готового result.json."""
    work = Path(work)
    meta = read(work / MANIFEST)
    seal = meta.pop("seal")
    require(meta["config"] == _config() and seal == digest(meta), "IV manifest/config mismatch")
    require(meta["log_sha256"] == file_hash(work / LOG), "IV log digest mismatch")
    with gzip.open(work / LOG, "rb") as stream:
        traces, inputs = _series(stream, meta["project"])
        require(not stream.read(1), "trailing IV event")
    require(meta["tasks_sha256"] == inputs, "IV inputs changed")
    result = _primary(traces, meta["s"])
    for name, branch in result["details"].items():
        for cell, score in branch["cells"].items():
            require(score["eligible"] == meta["audit"]["denominators"][cell]
                    and sum(r.counts["audits"] for r in traces[name, cell]) == meta["audit"]["audits"][cell],
                    "IV denominator or audit schedule mismatch")
    return meta, traces, result


def recount(work: Path) -> dict:
    return load_project(work)[2]


def aggregate(project_dirs: list[Path], out: Path) -> dict:
    from .adaptation_stats import summarize
    return summarize(project_dirs, out)
