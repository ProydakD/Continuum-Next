"""Предрегистрация однородной серии и проверка воспроизводимости перед продолжением."""
from __future__ import annotations

import json
import math
import platform
import random
import subprocess
import tempfile
from pathlib import Path

from .cases import QUESTION, projects
from .sandbox import HERE, MODEL, REPO, digest, environment, hashes, packed, snapshot

PLAN_PATH = REPO / "artifacts/cn-next-01/plan.json"
PLAN_DIGEST = "3f9e9291e57735114f76e168e2321a1a2152018440e90a1902a2bc066856f5bd"
BASE = "a9efb1e475bd681b2f7b91721acdce6921e8d808ea5896e477d43c8e376f1e37"
START = "29321d62c8f2c6dec08764a981f10f443085b0a8d35807b0f431f50a6ea490d4"
SECONDS = 130


def dependencies(cfg):
    details = {}
    with tempfile.TemporaryDirectory() as work:
        env = environment(Path(work))
        if cfg.kage:
            pkg = json.loads((cfg.kage / "package.json").read_bytes())
            if pkg["name"] != "@kage-core/kage-graph-mcp" or pkg["version"] != "5.0.0":
                raise ValueError("Kage mismatch")
            details["kage_kernel"] = digest((cfg.kage / "dist/kernel.js").read_bytes())
            details["node"] = subprocess.check_output(["node", "--version"], env=env, cwd=work,
                                                      timeout=15, text=True).strip()
            lock = cfg.kage.parents[2] / "package-lock.json"
            if lock.is_file():
                details["npm_lock_sha256"] = digest(lock.read_bytes())
        if cfg.palace_python:
            if not cfg.model_cache or digest(cfg.model_cache.read_bytes()) != MODEL:
                raise ValueError("expected Chroma MiniLM archive")
            script = ("import importlib.metadata as m,json;print(json.dumps("
                      "{d.name:d.version for d in m.distributions()}))")
            versions = json.loads(subprocess.check_output([cfg.palace_python, "-I", "-B", "-c", script],
                                                        env=env, cwd=work, timeout=15))
            for pkg, expected in (("mempalace", "3.12.0"), ("chromadb", "1.5.9"), ("tokenizers", "0.22.2")):
                if versions.get(pkg) != expected:
                    raise ValueError(pkg + " mismatch")
            details["python_packages"] = versions
            details["encoder"] = MODEL
        if cfg.ast:
            libs = [src for package in ("tree_sitter", "tree_sitter_javascript", "tree_sitter_typescript")
                    for src in (cfg.ast / package).glob("*") if src.suffix in (".py", ".so", ".pyd")]
            details["ast"] = hashes(cfg.ast, libs)
    return details


def limits(plan, cfg, arms, metadata):
    assignments = len(arms) * cfg.tasks
    calls = assignments if cfg.reader else 0
    encoder_calls = 2 * cfg.tasks if "B3" in arms else 0
    price = float(metadata["max_usd_each"]) if cfg.reader else 0
    tokens = calls * (8192 + 2048)
    local = plan["limits"]["local"]
    ceiling = plan["limits"]["paid_pilot"] if cfg.reader else local
    # В платном режиме в 8192 уже резервируется 512 для локального encoder.
    estimate = dict(assignments=assignments, api_calls=calls, encoder_calls=encoder_calls,
                    max_tokens=tokens if cfg.reader else encoder_calls * 256, usd=calls * price,
                    seconds=assignments * SECONDS, peak_bytes=512 << 20, parallelism=1,
                    prompt_bytes=6656, model_output=2048 if cfg.reader else 0, choice_attempts=1)
    if (assignments > local["max_assignments"] or estimate["seconds"] > ceiling["max_seconds"]
            or estimate["peak_bytes"] > (ceiling["max_gib"] << 30)):
        raise ValueError("preflight local limit")
    if cfg.reader and (not math.isfinite(price) or price <= 0 or calls + encoder_calls + 1 > ceiling["calls"]
                       or assignments + 1 > ceiling["assignments"] or tokens + 10240 > ceiling["max_tokens_total"]
                       or (calls + 1) * price > ceiling["max_usd"]):
        raise ValueError("preflight paid limit, including E2 reservation")
    return estimate


def manifest(cfg):
    raw = PLAN_PATH.read_bytes()
    if digest(raw) != PLAN_DIGEST:
        raise ValueError("plan changed")
    plan = json.loads(raw)
    if snapshot(cfg.base) != BASE or snapshot(cfg.start) != START:
        raise ValueError("expected unmodified 2.5.0 and starting Python sources")
    inputs = list(projects())[:cfg.tasks]
    deps = dependencies(cfg)
    sources = hashes(HERE, [HERE / name for name in (
        "cases.py", "protocol.py", "sandbox.py", "worker.py", "kage.cjs", "__main__.py"
    )])
    for name in ("strategy.py", "__init__.py"):
        sources["cn_experience/" + name] = digest((REPO / "experiments/cn_experience" / name).read_bytes())
    candidate = snapshot(REPO)
    adapter = digest(packed(sources))
    arms = {name: adapter for name in ("B0", "B1", "B2", "B2-fragment")}
    unavailable = {"B4": "No dedicated offline Hindsight server with complete local model accounting."}
    if cfg.palace_python:
        arms["B3"] = "mempalace==3.12.0/chromadb==1.5.9:" + adapter
    else:
        unavailable["B3"] = "Provide --palace-python and --model-cache."
    if cfg.kage:
        arms["B5"] = "@kage-core/kage-graph-mcp==5.0.0:" + adapter
    else:
        unavailable["B5"] = "Provide --kage."
    arms.update({"B6": BASE, "START": START, "B7": candidate, "B7-off": candidate})
    metadata = {}
    if cfg.reader:
        from experiments import cn_reader
        metadata = cn_reader.metadata()
        sources["cn_reader.py"] = digest(Path(cn_reader.__file__).read_bytes())
    seed = plan["split"]["seed"]
    rng = random.Random(seed)
    order = [rng.sample(sorted(arms), len(arms)) for _ in inputs]
    level = 2 if cfg.reader else 1
    return dict(schema="cn.series/1", series=f"dev-r2-{cfg.mode}-L{level}-{cfg.tasks}", mode=cfg.mode,
                seed=seed, level=level, model=metadata.get("model"), effort=metadata.get("effort"),
                limits=limits(plan, cfg, arms, metadata), reader=metadata,
                projects=["dev-orders"], steps=cfg.tasks, repeats=1, arms=arms, unavailable=unavailable,
                inputs_sha256=digest(packed([inputs, QUESTION])), plan_sha256=PLAN_DIGEST, order=order,
                sources=sources, dependencies=deps, python=platform.python_version(), platform=platform.platform(),
                base=plan["inputs"]["base"], start=plan["inputs"]["start"],
                description="Open synthetic orders/1. One template, four independent resets. No inference.")
