"""Подготовка фиксированного снимка и раздельный прогон без доступа к ответам оценщика."""
from __future__ import annotations

import gzip
import json
import platform
import subprocess
import sys
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from random import Random
from time import perf_counter_ns

from .history import METHODS, SEED, Task, history
from .trial import PRIMARY, read, trial, wire

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "artifacts/cn-next-01"
DESIGN = ARTIFACTS / "e5/design.json"
DESIGN_SHA = "2434dfef8828c7a7819ef7ca8e8cc1fd89ad491b7695f63afaa3df59ff1e006e"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, obj):
    with path.open("xb") as stream:
        stream.write((json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode())


def manifest(mode, *, pilot):
    design = json.loads(DESIGN.read_bytes())
    if (digest(DESIGN) != DESIGN_SHA or digest(ARTIFACTS / "plan.json") != design["plan_sha256"]
            or mode not in ("common", "own")):
        raise ValueError("unrecognized mode or design drift")
    projects = [f"dev-{i:02}" for i in range(1, 3)] if pilot else [f"r3-{i:02}" for i in range(1, 25)]
    steps = 20 if pilot else 100
    inputs = sha256()
    for project in projects:
        for fixture in history(project, steps // 20):
            inputs.update(wire(asdict(fixture)) + b"\n")
    files = sorted((ROOT / "continuum_next").glob("*.py")) + sorted(Path(__file__).parent.glob("*.py"))
    files += [ROOT / "experiments/__init__.py", *sorted((ROOT / "experiments").glob("cn_scoring*.py"))]
    hashes = {p.relative_to(ROOT).as_posix(): digest(p) for p in files}
    revision = sha256(wire(hashes)).hexdigest()
    prefix = "pilot" if pilot else "r3"
    return dict(schema="cn.series/1", series=f"e5-{prefix}-{mode}", mode=mode, seed=SEED, level=1,
                plan_sha256=design["plan_sha256"], design_sha256=DESIGN_SHA,
                model=None, effort=None, limits=design["limits"], projects=projects, steps=steps,
                repeats=1, candidate="experience", arms={a: revision for a in design["arms"]},
                unavailable={}, generator=design["generator"], inputs_sha256=inputs.hexdigest(),
                python=platform.python_version(), platform=platform.platform(), sources=hashes)


def preflight(root, *, pilot):
    manifests = [manifest(mode, pilot=pilot) for mode in ("common", "own")]
    size = sum(len(m["projects"]) * len(m["arms"]) * m["steps"] for m in manifests)
    limit = manifests[0]["limits"]
    if size > limit["assignments"] or size * 4096 > limit["disk_mib"] * 1024**2:
        raise ValueError("preflight limit exceeded")
    root.mkdir(parents=True, exist_ok=False)
    for m in manifests:
        directory = root / m["mode"]
        directory.mkdir()
        write(directory / "manifest.json", dict(m, created_utc=datetime.now(timezone.utc).isoformat()))
    print(f"{root}: {size} assignments, {2 * size} active probe cap, 0 API calls; {limit}")


def pinned(directory):
    m = json.loads((directory / "manifest.json").read_bytes())
    expected = manifest(m["mode"], pilot=m["steps"] == 20)
    if {k: v for k, v in m.items() if k != "created_utc"} != expected:
        raise ValueError("source, manifest, input or environment drift")
    return m


def write_truth(directory, target):
    """Отдельный путь и вызов только для оценки. Процесс рекомендаций этот путь не получает."""
    m = pinned(directory)
    with gzip.GzipFile(target, "xb", mtime=0) as stream:
        for project in m["projects"]:
            for index, item in enumerate(history(project, m["steps"] // 20), 1):
                stream.write(wire(dict(project=project, step=index, **item.truth())) + b"\n")


def reader_process():
    """Вход — один текущий Task и одна история. Нет сессии, общей памяти или эталона."""
    print("ready", flush=True)
    for line in sys.stdin.buffer:
        task, reports, arm = json.loads(line)
        sys.stdout.buffer.write(wire(read(Task(**task), reports, arm)) + b"\n")
        sys.stdout.buffer.flush()


@contextmanager
def restart():
    cmd = [sys.executable, "-B", "-X", "utf8", "-m", "experiments.cn_experience", "reader"]
    with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        if process.stdout.readline().strip() != b"ready":
            raise RuntimeError("fresh reader failed to initialize")

        def forward(task, reports, arm):
            process.stdin.write(wire([asdict(task), reports, arm]) + b"\n")
            process.stdin.flush()
            return json.loads(process.stdout.readline())

        try:
            yield forward
        finally:
            process.stdin.close()
            if process.wait(timeout=10):
                raise RuntimeError("fresh reader failed")


def control(arm, prior, frozen):
    if arm == "reset":
        return ()
    if arm == "frozen20" and frozen is not None:
        return frozen
    if arm == "irrelevant":
        return tuple(dict(r, scope="unrelated", task="other/" + r["task"]) for r in prior)
    if arm == "wrong":
        # Свежие, но ошибочные советы о других задачах той же области. Не подделка текущего факта.
        return tuple(dict(r, task="other/" + r["task"], status={"hit": "miss", "miss": "hit"}.get(
            r["status"], r["status"])) for r in prior)
    return prior


def neutral(item, step):
    if item.before or item.late:
        return ()
    method = METHODS[(step - 1) % len(METHODS)]
    status = "hit" if item.fault == method else "miss"
    return (item.task.report(f"common-{step}", method, status, issuer="technician"),)


def run_project(m, project, manifest_sha):
    profiles = {a: () for a in PRIMARY}
    frozen = None
    order_rng = Random(f"{SEED}:{project}:order")
    for step, item in enumerate(history(project, m["steps"] // 20), 1):
        order = list(m["arms"])
        order_rng.shuffle(order)
        snapshots = profiles.copy()
        startup = perf_counter_ns()
        with (restart() if item.case == "restart" else nullcontext(read)) as reader:
            shared_ns = (perf_counter_ns() - startup) / len(order)
            for position, arm in enumerate(order):
                start = perf_counter_ns()
                row = dict(series=m["series"], manifest_sha256=manifest_sha,
                           project=project, step=step, repeat=1, arm=arm, position=position,
                           tokens_in=None, tokens_out=None, wait_ms=None, usd=0,
                           first=None, filtered=None, final=None, repeats_unjustified=0,
                           human_minutes=0, manual_edits=0)
                try:
                    prior = snapshots.get(arm, snapshots["experience"])
                    view = control(arm, prior, frozen)
                    result, observed = trial(item, view, arm, step, prior, reader)
                    row["to_action_ms"] = round((result.pop("observed_ns") - start + shared_ns) / 1e6, 6)
                    row.update(result)
                    update = perf_counter_ns()
                    common = neutral(item, step) if m["mode"] == "common" else ()
                    feedback = common if m["mode"] == "common" else tuple(observed)
                    # Глубокая копия на границе каждой сессии; результаты контролей не публикуются.
                    profile = wire(view + feedback + item.releases)
                    row["storage_bytes"] = len(profile)
                    if len(profile) > m["limits"]["history_bytes"]:
                        raise ValueError("history budget exceeded")
                    if arm in profiles:
                        profiles[arm] = tuple(json.loads(profile))
                    row["preparation_cost"] = sum(r["cost"] for r in common + item.releases
                                                    if r["status"] != "withdrawn")
                    row["update_ms"] = round((perf_counter_ns() - update) / 1e6, 6)
                    row["status"] = "ok"
                except Exception as exc:  # Назначение остаётся в журнале; не пробуем заново.
                    row.update(status="error", reason=f"{type(exc).__name__}: {exc}")
                row["elapsed_ms"] = round((perf_counter_ns() - start + shared_ns) / 1e6, 6)
                yield row
        if step == 20:
            frozen = profiles["experience"]


def run(directory):
    m = pinned(directory)
    manifest_sha = digest(directory / "manifest.json")
    started = perf_counter_ns()
    rows = errors = 0
    target = directory / "trials.jsonl.gz"
    with gzip.GzipFile(target, "xb", compresslevel=5, mtime=0) as stream:
        for project in m["projects"]:
            for row in run_project(m, project, manifest_sha):
                stream.write(wire(row) + b"\n")
                rows += 1
                errors += row["status"] != "ok"
                if (perf_counter_ns() - started > m["limits"]["seconds"] * 1e9
                        or stream.tell() > m["limits"]["disk_mib"] * 1024**2):
                    raise RuntimeError("run cap; incomplete series")
    duration = (perf_counter_ns() - started) / 1e9
    write(directory / "run.json", dict(manifest_sha256=manifest_sha, trials_sha256=digest(target),
                                       assigned=rows, errors=errors, wall_seconds=duration,
                                       ended_utc=datetime.now(timezone.utc).isoformat()))
    print(f'{m["series"]}: {rows} rows, {errors} errors, {duration:.3f}s')
