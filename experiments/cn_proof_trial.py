"""Вторичная проверка прямого подтверждения. Самостоятельная серия без сетевого клиента."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter
from types import SimpleNamespace

from .cn_comparison.sandbox import REPO, digest, environment, hashes, ms, packed, prepare, snapshot
from .cn_experience.history import history
from .cn_experience.series import neutral, write
from .cn_experience.trial import trial
from .cn_replay.isolation import visible_source
from .cn_scoring import PLAN, PLAN_SHA256

DESIGN = PLAN.parent / "confirmation/design.json"
SEAL = "8ab60702745185016fbc828d588939f50fce9eaa33770c6d381a7266415077ad"


@contextmanager
def worker(arm):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        source = REPO / "experiments/cn_confirm_probe.py"
        shutil.copyfile(source, root / "propose.py")
        if arm != "note":
            prepare(root, "B7", SimpleNamespace(candidate=REPO, base=None, start=None, ast=None))
        # У записки нет реализации Next. Генератор и функция trial не передаются никому.
        visible = visible_source("B2" if arm == "note" else "B7")
        (root / "visible.py").write_bytes(visible.encode())
        with subprocess.Popen([sys.executable, "-B", "-I", "-X", "utf8", "propose.py"], cwd=root,
                              env=environment(root), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                yield proc
            finally:
                proc.stdin.close()
                if proc.wait(timeout=10):
                    raise RuntimeError(f"reader failed: {arm}")


def plans():
    if digest(DESIGN.read_bytes()) != SEAL or digest(PLAN.read_bytes()) != PLAN_SHA256:
        raise ValueError("unrecognized design")
    design = json.loads(DESIGN.read_bytes())
    if snapshot(REPO) != design["core"]:
        raise ValueError("candidate mismatch")
    sources = hashes(REPO, [Path(__file__), REPO / "experiments/cn_confirm_probe.py",
                            REPO / "experiments/cn_comparison/sandbox.py", REPO / "experiments/cn_replay/isolation.py",
                            *sorted((REPO / "experiments/cn_experience").glob("*.py"))])
    arms = {arm: digest(packed([sources, arm, design["core"]])) for arm in design["arms"]}
    for kind, prefix, n, steps in [("pilot", "dev-proof", 2, 20), ("long", "proof", 24, 100)]:
        projects = [f"{prefix}-{i + 1:02}" for i in range(n)]
        inputs = digest(packed([[asdict(item) for item in history(p, steps // 20)] for p in projects]))
        for mode in ("common", "own"):
            yield dict(schema="cn.series/1", series=f"cn-confirm-{kind}-{mode}", level=1, mode=mode,
                       plan_sha256=PLAN_SHA256, design_sha256=SEAL, seed=design["seed"], limits=design["limits"],
                       model=None, effort=None, arms=arms, unavailable={}, candidate=design["candidate"],
                       projects=projects, steps=steps, repeats=1, inputs_sha256=inputs, sources=sources,
                       core=design["core"], python=sys.version, generator="cn.history/1", cohort=kind)


def run_project(p, m, sha, end):
    histories = {name: () for name in m["arms"]}
    rng = Random(f"{m['seed']}:{p}:order")
    with ExitStack() as stack:
        processes = {}
        for step, item in enumerate(history(p, m["steps"] // 20), 1):
            order = list(histories)
            rng.shuffle(order)
            for position, arm in enumerate(order):
                start = perf_counter()
                if start >= end:
                    raise TimeoutError("study cap; preserve incomplete output")
                row = dict(series=m["series"], manifest_sha256=sha, project=p, step=step, position=position,
                           repeat=1, arm=arm, status="ok", repeats_unjustified=0, usd=0, tokens_in=None,
                           tokens_out=None, wait_ms=None, human_minutes=0, manual_edits=0,
                           first=None, filtered=None, final=None, added=False)
                prior = histories[arm]

                def read(task, reports, policy):
                    proc = processes[policy]
                    payload = packed([asdict(task), reports, policy])
                    proc.stdin.write(payload + b"\n")
                    proc.stdin.flush()
                    response = json.loads(proc.stdout.readline())
                    if "error" in response:
                        raise ValueError(response["error"])
                    row.update(prefix=digest(payload), added=response["added"], to_action_ms=ms(start))
                    return response["choice"]

                try:
                    if step == 1:
                        processes[arm] = stack.enter_context(worker(arm))
                    result, observed = trial(item, prior, arm, step, prior, reader=read)
                    result.pop("observed_ns")
                    row.update(result)
                    updated = perf_counter()
                    common = neutral(item, step) if m["mode"] == "common" else ()
                    feedback = common if m["mode"] == "common" else tuple(observed)
                    log = packed(prior + feedback + item.releases)
                    histories[arm] = tuple(json.loads(log))
                    preparation = sum(r["cost"] for r in common + item.releases if r["status"] != "withdrawn")
                    row.update(preparation_cost=preparation, storage_bytes=len(log), update_ms=ms(updated))
                except Exception as exc:
                    row.update(status="error", reason=f"{type(exc).__name__}: {exc}")
                row["elapsed_ms"] = ms(start)
                yield row


def run(root, execute):
    cohort = list(plans())
    bounds = cohort[0]["limits"]
    total = sum(len(m["arms"]) * m["steps"] * len(m["projects"]) for m in cohort)
    if total != bounds["assignments"] or total * 4096 > bounds["disk_mib"] << 20:
        raise ValueError("assignment or storage limit")
    print(total, "assignments;", bounds, flush=True)
    if not execute:
        return
    root.mkdir(exist_ok=False, parents=True)
    for m in cohort:
        folder = root / m["cohort"] / m["mode"]
        folder.mkdir(parents=True)
        write(folder / "manifest.json", dict(m, created_utc=datetime.now(timezone.utc).isoformat()))
    end = perf_counter() + bounds["seconds"]
    for m in cohort:
        folder = root / m["cohort"] / m["mode"]
        sha = digest((folder / "manifest.json").read_bytes())
        begin = perf_counter()
        assigned = errors = added = 0
        target = folder / "trials.jsonl.gz"
        with gzip.GzipFile(target, "xb", mtime=0) as stream:
            for project in m["projects"]:
                for row in run_project(project, m, sha, end):
                    stream.write(packed(row) + b"\n")
                    assigned += 1
                    errors += row["status"] != "ok"
                    added += row["added"]
        truth = folder / "truth.jsonl.gz"
        with gzip.GzipFile(truth, "xb", mtime=0) as stream:
            for project in m["projects"]:
                for i, item in enumerate(history(project, m["steps"] // 20), 1):
                    stream.write(packed(dict(project=project, step=i, **item.truth())) + b"\n")
        receipt = dict(manifest_sha256=sha, trials_sha256=digest(target.read_bytes()), assigned=assigned,
                       truth_sha256=digest(truth.read_bytes()), errors=errors, added=added,
                       wall_seconds=round(perf_counter() - begin, 6), ended_utc=datetime.now(timezone.utc).isoformat())
        write(folder / "run.json", receipt)
        print(m["series"], receipt, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    run(args.out, args.execute)
