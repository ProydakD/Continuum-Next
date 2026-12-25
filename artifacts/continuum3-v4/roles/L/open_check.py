"""Локальная проверка II. Вызов из корня проекта через runpy, аргумент — метка модели."""

import hashlib
import json
import platform
import sys
import tempfile
import time
from pathlib import Path

from experiments.continuum3_v4 import pilot
from experiments.continuum3_v4.evidence import digest, wire
from experiments.continuum3_v4.test_pilot import CONFIG, first_option
from experiments.continuum3_v4.worlds import generate

BASE = Path("experiments/continuum3_v4")
FILES = [*BASE.glob("pilot*.py"), BASE / "test_pilot.py"]
FILES.extend(BASE / (name + ".py") for name in (
    "evidence", "worlds", "worlds_probes", "judge", "judge_ii", "solver", "memory", "memory_journal",
))
LABEL = sys.argv[1]


def fixture(body, slot_id, timeout):
    return first_option(body, slot_id, timeout) | {"model": LABEL}


def panel(phase, seed, indices):
    worlds = [generate("II", phase, seed, i) for i in indices]
    with tempfile.TemporaryDirectory() as root:
        work = Path(root)
        cpu, start = time.process_time_ns(), time.perf_counter_ns()
        plan = pilot.prepare(work, worlds, CONFIG | {"model": LABEL}, phase=phase)
        pin = plan["plan_sha256"]
        estimate = pilot.estimate(work)
        assert plan["config"]["transport"] == "mock"
        assert plan["tokenizer"]["encoding"] == "o200k_base"
        assert pilot.audit(work, worlds, pin)["valid"]
        before = pilot.score(work, worlds, pin)
        assert before["primary"]["difference"] is None
        assert before["status"]["attempts"] == 0
        partial = pilot.dispatch(work, pin, estimate, fixture, take=3)
        assert partial["attempts"] == 3
        done = pilot.dispatch(work, pin, estimate, fixture)
        assert done["state"] == "COMPLETE"
        assert done == pilot.dispatch(work, pin, estimate, fixture)
        score = pilot.score(work, worlds, pin)
        assert digest(score) == digest(pilot.score(work, worlds, pin))
        assert score["primary"]["ties"] == len(worlds)
        assert score["controls"]["branches"]["FULL"]["solved"] == len(worlds)
        assert score["controls"]["branches"]["STORE_RAW"]["solved"] == len(worlds)
        assert score["controls"]["branches"]["JOURNAL_RULE"]["solved"] == len(worlds)
        for mode in ("H0", "NOISE"):
            assert score["branches"][mode]["solved_worlds"] == len(worlds)
            assert score["branches"][mode]["solved"] == 0
        stats = json.loads((work / "resources.json").read_bytes())
        resources = {name: sum(row[name] for rows in stats.values() for row in rows)
                     for name in next(iter(stats.values()))[0]}
        return {
            "phase": phase, "seed": seed, "indices": list(indices), "plan_sha256": pin,
            "estimate": estimate, "tokenizer": plan["tokenizer"],
            "prompt_tokens": sum(s["prompt_tokens"] for s in plan["slots"]),
            "body_tokens": sum(s["tokens"] for s in plan["slots"]),
            "assignments": len(plan["assignments"]), "local": len(plan["local_assignments"]),
            "controls": score["controls"]["branches"], "mock_first": score["primary"],
            "sensitivity": score["sensitivity"], "resources": resources,
            "disk_bytes": sum(p.stat().st_size for p in work.rglob("*") if p.is_file()),
            "cpu_ns": time.process_time_ns() - cpu, "elapsed_ns": time.perf_counter_ns() - start,
        }


evidence = {
    "python": platform.python_version(), "transport": "mock", "live_requests": 0,
    "config": CONFIG | {"model": LABEL},
    "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in FILES},
    "runs": [],
}
for phase, seed in (("open", 41224), ("check", 53224)):
    for indices in (range(26), (0, 1, 13, 14)):
        row = panel(phase, seed, indices)
        evidence["runs"].append(row)
        print(phase, len(indices), row["plan_sha256"], row["estimate"])
Path(__file__).with_name("open-check.json").write_bytes(wire(evidence) + b"\n")
