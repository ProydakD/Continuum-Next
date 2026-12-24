"""R3/диск: preflight, pilot или long + resume. Никаких внешних моделей и API."""
from __future__ import annotations

import argparse
import gzip
import json
import platform
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from experiments.cn_comparison import protocol
from experiments.cn_comparison.sandbox import REPO, digest, hashes, packed, snapshot
from experiments.cn_experience.history import SEED, history
from experiments.cn_experience.series import write

from .isolation import HERE, visible_source
from .series import compress, inputs, instrument, shard

DESIGN = protocol.PLAN_PATH.parent / "replay/design.json"


def now():
    return datetime.now(timezone.utc).isoformat()


def preflight(cfg):
    raw = DESIGN.read_bytes()
    design = json.loads(raw)
    if (digest(protocol.PLAN_PATH.read_bytes()) != protocol.PLAN_DIGEST
            or design["plan_sha256"] != protocol.PLAN_DIGEST):
        raise ValueError("plan mismatch")
    if snapshot(cfg.base) != protocol.BASE or snapshot(cfg.start) != protocol.START:
        raise ValueError("2.5.0 or start mismatch")
    if snapshot(cfg.candidate) != design["candidate"]:
        raise ValueError("expected candidate02 package")
    deps = protocol.dependencies(cfg)
    # Сверка файла весов — только часть проверки прежней установки F. Вектор — one-hot без модели.
    deps.pop("encoder", None)
    if not deps["ast"] or "kage_kernel" not in deps or "python_packages" not in deps:
        raise ValueError("AST, Kage and MemPalace are required; do not silently shrink")
    sources = hashes(REPO, [p for name in ("cn_replay", "cn_comparison", "cn_experience")
                            for p in (REPO / "experiments" / name).iterdir() if p.suffix in (".py", ".cjs")])
    for name in ("strategy.py", "__init__.py"):
        path = "experiments/cn_experience/" + name
        if digest((cfg.candidate / path).read_bytes()) != sources[path]:
            raise ValueError("candidate strategy drift")
    versions = {arm: digest(packed([sources, visible_source(arm)])) for arm in design["arms"]}
    versions.update({"B6": protocol.BASE, "START": protocol.START,
                     "B7": design["candidate"], "B7-off": design["candidate"]})
    cfg.arms = versions
    pilot = cfg.size == "pilot"
    projects = [f"dev-{i:02}" for i in range(1, 3)] if pilot else [f"r3-{i:02}" for i in range(1, 25)]
    steps = 20 if pilot else 100
    scheduled = len(versions) * len(projects) * steps
    limit = design["limits"][cfg.size]
    if scheduled != limit["assignments"] or scheduled * 4096 > limit["log_mib"] << 20:
        raise ValueError("preflight limit exceeded")
    data = [[asdict(v) for v in history(project, steps // 20)] for project in projects]
    fixture = [inputs(instrument(), state) for state in ("original", "missing", "changed")]
    return dict(schema="cn.series/1", series=f"cn-replay-{cfg.size}-{cfg.mode}", mode=cfg.mode,
                seed=SEED, level=1, model=None, effort=None, limits=limit, arms=versions, candidate="B7",
                unavailable=design["unavailable"], projects=projects, steps=steps, repeats=1,
                plan_sha256=protocol.PLAN_DIGEST, design_sha256=digest(raw), inputs_sha256=digest(packed([data, fixture])),
                generator="cn.history/1", sources=sources, dependencies=deps, python=platform.python_version(),
                platform=platform.platform(), classification="secondary descriptive replay; no new sample")


def run(cfg):
    folder = cfg.directory
    plan = preflight(cfg)
    summary = dict(series=plan["series"], **plan["limits"])
    print(json.dumps(summary), flush=True)
    if cfg.action == "preflight":
        return
    if cfg.action == "run":
        folder.mkdir(parents=True, exist_ok=False)
        (folder / "parts").mkdir()
        write(folder / "manifest.json", dict(plan, created_utc=now()))
    raw = (folder / "manifest.json").read_bytes()
    sha = digest(raw)
    if {k: v for k, v in json.loads(raw).items() if k != "created_utc"} != plan:
        raise ValueError("refusing resume with different code or inputs")
    begin = time.perf_counter()
    cfg.deadline = begin + plan["limits"]["seconds"]
    total, errors, count = 0, 0, 0
    target = folder / "trials.jsonl.gz"
    for project in plan["projects"]:
        if cfg.action == "run" and (folder / "parts" / (project + ".json")).exists():
            raise ValueError("unexpected duplicate project")
        old = (folder / "parts" / (project + ".json")).exists()
        checkpoint, rows = shard(cfg, plan, sha, project, folder)
        total += checkpoint["elapsed_s"]
        if old:
            cfg.deadline -= checkpoint["elapsed_s"]
        if total > plan["limits"]["seconds"]:
            raise TimeoutError("cumulative time cap")
        failures = [r for r in rows if r["status"] != "ok"]
        count += len(rows)
        errors += len(failures)
        print(project, len(rows), len(failures), round(total, 2),
              failures[0]["reason"][:150] if failures else "", flush=True)
    # Хранить первичные решения отдельно, не дублировать все строки в ОЗУ.
    def all_rows():
        for name in plan["projects"]:
            yield from shard(cfg, plan, sha, name, folder)[1]

    if not target.exists():
        compress(target, all_rows())
    with gzip.open(target, "rb") as stream:
        if not all(json.loads(line) == row for line, row in zip(stream, all_rows(), strict=True)):
            raise ValueError("trial log mismatch")
    truth = folder.parent / ("truth-" + cfg.size + ".jsonl.gz")
    answers = [dict(project=name, step=i, **item.truth()) for name in plan["projects"]
               for i, item in enumerate(history(name, plan["steps"] // 20), 1)]
    if not truth.exists():
        compress(truth, answers)
    if [json.loads(v) for v in gzip.decompress(truth.read_bytes()).splitlines()] != answers:
        raise ValueError("truth mismatch")
    result = dict(manifest_sha256=sha, trials_sha256=digest(target.read_bytes()), truth_sha256=digest(truth.read_bytes()),
                  assigned=count, errors=errors, wall_seconds=round(total, 6), last=plan["projects"][-1])
    record = folder / "run.json"
    if not record.exists():
        write(record, dict(result, ended_utc=now()))
    if {k: v for k, v in json.loads(record.read_bytes()).items() if k != "ended_utc"} != result:
        raise ValueError("run receipt mismatch")
    print(result, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "run", "resume"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--size", choices=("pilot", "long"), required=True)
    parser.add_argument("--mode", choices=("common", "own"), required=True)
    for name in ("base", "start", "ast", "kage", "model-cache", "palace-python", "candidate"):
        parser.add_argument("--" + name, type=lambda s: Path(s).resolve(strict=True), required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
