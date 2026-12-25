"""Автономный протокол II. Платный транспорт подключает только координатор."""

from pathlib import Path

from .pilot_plan import read_plan, verify, write_plan
from .pilot_queue import Rejected, _resume, dispatch, initialize, status
from .pilot_score import score, sensitivity

__all__ = [
    "Rejected", "audit", "dispatch", "estimate", "prepare", "score", "sensitivity", "status",
]


def prepare(work: Path, worlds, config: dict, *, phase="open"):
    plan = write_plan(work, worlds, config, phase)
    initialize(work, plan)
    return read_plan(work, plan["plan_sha256"])


def estimate(work: Path):
    return read_plan(work)["estimate"]


def audit(work: Path, worlds, plan_sha256=None):
    plan, _, _ = verify(work, worlds, plan_sha256)
    queue, _ = _resume(work, plan)
    return {
        "valid": True, "plan_sha256": plan["plan_sha256"], "status": queue,
        "assignments": len(plan["assignments"]), "slots": len(plan["slots"]),
        "local_assignments": len(plan["local_assignments"]), "balance": plan["balance"],
        "estimate": plan["estimate"], "tokenizer": plan["tokenizer"],
        "sensitivity": sensitivity(len(worlds)),
    }
