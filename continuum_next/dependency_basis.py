"""Контрфактическая проверка положительных оснований одной полной передачи."""
from __future__ import annotations

from .applicability import evaluate, handoff_signals
from .ledger import identifier, require_complete_handoff, require_text


def counterfactual(packet: dict, claim: str, *, without: str, version: str, conditions: str) -> dict:
    """Снять все подтверждения одного источника. Опровержения и прежние запреты не отзываются."""
    require_complete_handoff(packet, "counterfactual")
    scope = {"version": require_text(version, "version", 128), "conditions": require_text(conditions, "conditions", 500)}
    without = require_text(without, "source", 500)
    known, edges = set(), []
    for row in packet["claims"]:
        key = identifier(row["id"])
        if key in known or set(row["requires"]) - known:
            raise ValueError("duplicate or forward reference")
        known.add(key)
        for parent in row["requires"]:
            edges.append({"from": key, "to": parent, "relation": "requires", "scope": scope,
                          "method": "ledger/1", "reason": "declared_prerequisite",
                          "site": {"symbol": key, "revision": row["revision"]}})
    if claim not in known:
        raise ValueError("unknown claim")
    options = dict(strict=True, signals=handoff_signals(packet), **scope)
    before = evaluate(packet, **options)
    evidence, removed = [], []
    for obs in packet["evidence"]:
        key = obs["claim"]
        if obs["id"] in before[key]["active"]:
            edges.append({"from": key, "to": {"source": obs["source"], "id": obs["id"]},
                          "relation": "support", "scope": scope, "method": "ledger/1",
                          "reason": "eligible_observation", "site": {"symbol": obs["id"], "revision": obs["revision"]}})
        if obs["source"] == without and obs["stance"] == "supports" and not obs["withdrawal"]:
            removed.append(obs["id"])
            obs = {**obs, "withdrawal": {"reason": "counterfactual"}}
        evidence.append(obs)
    if not removed:
        raise ValueError("no supporting observations from this source")
    after = evaluate({**packet, "evidence": evidence}, **options)
    return {"schema": "cn.counterfactual/1", "claim": claim, "scope": scope, "without": without,
            "before": before[claim]["usable"], "after": after[claim]["usable"],
            "removed": removed, "path": after[claim]["example_path"], "reasons": after[claim]["reasons"],
            "lost": [key for key, row in before.items() if row["usable"] and not after[key]["usable"]],
            "edges": edges, "recorded": False}
