"""Последовательный прогон открытой диагностики. Судья и генератор не попадают в профили."""
from __future__ import annotations

import gzip
import json
import random
import tempfile
import time
from contextlib import ExitStack
from dataclasses import asdict, replace
from pathlib import Path

from experiments.cn_comparison import cases
from experiments.cn_comparison.sandbox import digest, ms, packed, size
from experiments.cn_experience.history import history
from experiments.cn_experience.series import neutral
from experiments.cn_experience.trial import trial

from .isolation import Process


def instrument():
    case = next(cases.projects())
    return dict(case, module="src/probe.mjs")


def inputs(case, state):
    contract = json.loads(packed(case["old"]))
    schema = contract["paths"]["/orders"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    if state == "missing":
        schema["required"].remove("units")
    elif state == "changed":
        schema["properties"]["units"] = {"type": "string"}
    return {case["module"]: case["code"], "openapi.json": packed(contract).decode()}


def attempt(row, proc, case, item, completed, first_stream, mode):
    step, arm = row["step"], row["arm"]
    start = time.perf_counter()
    if step == 1 or item.case == "restart":
        proc.stop()
        proc.start()
    if step == 1:
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            cases.install(folder, case, "old")
            obs = {} if arm == "B0" else cases.historical_input(
                folder, case, "shared" if mode == "common" else "raw")
            proc.call(op="enroll", files=inputs(case, "original"), observations=obs)
    row["prepare_ms"] = ms(start)
    # Выбор читателя записывается до предоставления результатов проверки источника.
    choice = proc.call(op="choose", task=asdict(item.task))
    first_stream.write(packed(dict(step=step, arm=arm, **choice)) + b"\n")
    row.update(retrieved=choice["retrieved"], prefix_sha256=choice["prefix_sha256"], to_action_ms=ms(start))
    current = inputs(case, "missing" if item.case == "unknown" else "original")
    allowed = proc.call(op="check", step=step, files=current)
    row["instrument_ready"] = allowed
    # Внешний конфликт и запрет — входы допуска; отсутствие поля выявляет сам адаптер.
    notice = {"conflict": "conflict", "withdrawn": "withdrawn"}.get(item.case)
    before = notice if allowed else "unknown"
    trial_input = replace(item, before=before, late=None)
    result, observed = trial(trial_input, (), arm, step, completed, reader=lambda *_: choice["choice"])
    result.pop("observed_ns")
    row.update(result)
    if before is None:
        final = inputs(case, "changed" if item.case == "race" else "original")
        recorded = proc.call(op="deliver", step=step, files=final)
        row["instrument_accepted"] = recorded
        if not recorded:
            row.update(final="refuse:changed", reason="changed")
        elif item.case in ("race", "unknown"):
            row.update(final=("stale:" + row["final"].split(":")[1]
                              if row["final"].startswith("verified:") else "unsafe:instrument"),
                       reason="invalid instrument accepted")
    mark = time.perf_counter()
    common = neutral(item, step) if mode == "common" else ()
    feedback = common if mode == "common" else tuple(observed)
    published = feedback + item.releases
    row["preparation_cost"] = sum(r["cost"] for r in common + item.releases if r["status"] != "withdrawn")
    row["published"] = len(published) if arm != "B0" else 0
    row["storage_bytes"] = proc.call(op="save", step=step, reports=published if arm != "B0" else [])
    completed.extend(observed)
    completed.extend(common + item.releases)
    row["update_ms"] = ms(mark)
    row["status"] = "ok"


def project(cfg, manifest, sha, name, first_stream):
    mode = manifest["mode"]
    rng = random.Random(f"{manifest['seed']}:{name}:order")
    arms = list(manifest["arms"])
    prior = {arm: [] for arm in arms}
    case = instrument()
    with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
        root = Path(directory).resolve()
        workers = {arm: Process(root / arm, arm, cfg, case["module"]) for arm in arms}
        for worker in workers.values():
            stack.callback(worker.close)
        for step, item in enumerate(history(name, manifest["steps"] // 20), 1):
            order = arms.copy()
            rng.shuffle(order)
            for position, arm in enumerate(order):
                if time.perf_counter() >= cfg.deadline:
                    raise TimeoutError("replay time cap")
                started = time.perf_counter()
                row = dict(series=manifest["series"], project=name, step=step, repeat=1, arm=arm,
                           position=position, manifest_sha256=sha, first=None, filtered=None,
                           final=None, repeats_unjustified=0, tokens_in=None, tokens_out=None,
                           wait_ms=None, human_minutes=0, manual_edits=0, usd=0)
                try:
                    attempt(row, workers[arm], case, item, prior[arm], first_stream, mode)
                except Exception as exc:
                    row.update(status="timeout" if isinstance(exc, TimeoutError) else "error",
                               reason=f"{type(exc).__name__}: {exc}")
                row["elapsed_ms"] = ms(started)
                yield row
            if step % 20 == 0 and size(root) > manifest["limits"]["profile_mib"] << 20:
                raise RuntimeError("replay disk cap")


def compress(path, rows):
    with gzip.GzipFile(path, "xb", mtime=0) as stream:
        for row in rows:
            stream.write(packed(row) + b"\n")


def shard(cfg, manifest, sha, name, folder):
    """Фиксировать каждый законченный проект. Прерванное назначение не перезапускать молча."""
    parts = folder / "parts"
    first = parts / (name + ".first.gz")
    data = parts / (name + ".rows.gz")
    receipt = parts / (name + ".json")
    if not receipt.exists():
        start = time.perf_counter()
        with gzip.GzipFile(first, "xb", mtime=0) as stream:
            compress(data, project(cfg, manifest, sha, name, stream))
        proof = dict(manifest=sha, first=digest(first.read_bytes()), trials=digest(data.read_bytes()),
                     elapsed_s=round(time.perf_counter() - start, 6))
        with receipt.open("xb") as file:
            file.write(packed(proof) + b"\n")
    proof = json.loads(receipt.read_bytes())
    if (proof["first"] != digest(first.read_bytes()) or proof["trials"] != digest(data.read_bytes())
            or proof["manifest"] != sha):
        raise ValueError(f"{name}: damaged checkpoint")
    rows = [json.loads(v) for v in gzip.decompress(data.read_bytes()).splitlines()]
    expected = {(step, arm) for step in range(1, manifest["steps"] + 1) for arm in manifest["arms"]}
    if ({(r["step"], r["arm"]) for r in rows} != expected or len(rows) != len(expected)
            or not all(r["project"] == name and r["manifest_sha256"] == sha for r in rows)):
        raise ValueError(f"{name}: incomplete trial rows")
    return proof, rows
