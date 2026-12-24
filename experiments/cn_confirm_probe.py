"""Дополнительный совет: проверить оставшуюся гипотезу, если нужен прямой замер.

Не расширяет продуктовый планировщик. Не подменяет пробу её прогнозом и не
разрешает внешних действий. Перед вызовом нужны полный снимок и сопоставление
методов с теми исходами, которые оператор признаёт прямым подтверждением.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys


def advise_with_proof(packet, *, version, conditions, certificates, history=(), scope="",
                      error_cost=10, recheck_plan=None):
    """certificates: {(experiment_id, outcome_id): hypothesis_id}. Без них обычный совет E5."""
    from continuum_next import planning
    from experiments.cn_experience import advise, batch

    if not isinstance(packet, dict) or packet.get("truncated") or packet.get("next_page") is not None:
        raise ValueError("confirmation requires the complete handoff, not a compact page")
    history = list(history)
    original = advise(packet, version=version, conditions=conditions, history=history, scope=scope,
                      error_cost=error_cost, recheck_plan=recheck_plan)
    if (original["action"] != "abstain" or original["reason"] != "no_eligible_probe"
            or original["warnings"] or not certificates or packet.get("profile_issue")):
        return original
    plan = planning.recommend(packet, version=version, conditions=conditions, strict=True)
    remaining = plan["remaining_hypotheses"]
    if len(remaining) != 1 or plan["hypothesis_states"][remaining[0]] != "open":
        return original
    target = remaining[0]
    snapshot = batch(history)
    # Отсутствие различения — единственная допустимая причина пропуска.
    # Цена и риск не дают права повторить неудачу, снять запрет или обойти пересмотр.
    skipped = {row["id"] for row in plan["skipped"] if row["reasons"] == ["no_distinction"]}
    blocked = {row["method"] for row in snapshot["rules"] + snapshot["conflicts"]
               if row.get("state") != "accepted" and
               (row["scope"], row["version"], row["conditions"]) == (scope, version, conditions)}
    choices = []
    for exp in packet["experiments"]:
        if exp["id"] not in skipped or exp["text"] in blocked or exp.get("withdrawal"):
            continue
        hypotheses = set(exp["hypotheses"])
        if hypotheses != set(plan["hypothesis_states"]) or target not in hypotheses:
            continue
        compatible = [o for o in exp["outcomes"] if target not in o["excludes"]]
        if len(compatible) != 1 or set(compatible[0]["excludes"]) != hypotheses - {target}:
            continue
        positive = compatible[0]["id"]
        if certificates.get((exp["id"], positive)) != target:
            continue
        choices.append((exp["risk"], exp["seconds"], exp["cost"], exp["id"], positive))
    if not choices:
        return original
    risk, seconds, cost, name, outcome = min(choices)
    return dict(original, action="probe", reason="direct_observation_required", recommended=name,
                confirmation=dict(hypothesis=target, outcome=outcome, verified=False),
                ranking=[dict(id=name, seconds=seconds, risk=risk, cost=cost, gain=0)])


def choose(task, history, arm, reader):
    """Обёртка только для открытого прибора hit/miss; эталон и результаты будущих проб неизвестны."""
    current = "experience" if arm == "confirm" else arm
    result = reader.read(task, history, current)
    if arm != "confirm" or result[0] != "probe" or result[2]:
        return result, False
    reports = [r for r in history if r["status"] != "withdrawn" and
               (r["task"] == task.subject or (r["scope"], r["version"], r["conditions"]) ==
                (task.scope, task.version, task.conditions))]
    prior = [r for r in reports if reader.current(task, r)]
    handoff = reader.packet(task, prior)
    answer = advise_with_proof(handoff, version=task.version, conditions=task.conditions, scope=task.scope,
                               history=reports, error_cost=task.error_cost,
                               certificates={(m, "hit"): m for m in task.order})
    if answer["reason"] != "direct_observation_required":
        return result, False
    return ("probe", None, [answer["recommended"]], [], result[4]), True


def main():
    if not sys.flags.isolated or Path.cwd().resolve() != Path.home().resolve():
        raise SystemExit("use the isolated driver")
    sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "lib")]
    import visible

    for line in sys.stdin.buffer:
        task, reports, arm = json.loads(line)
        try:
            choice, added = choose(visible.Task(**task), reports, arm, visible)
            response = dict(choice=choice, added=added)
        except Exception as exc:
            response = dict(error=f"{type(exc).__name__}: {exc}")
        print(json.dumps(response, allow_nan=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
