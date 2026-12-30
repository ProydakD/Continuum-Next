"""Экспериментальная стартовая карточка задачи, без свободного текста истории."""
from __future__ import annotations

from .ledger import canonical, identifier
from .planning import attempt_history
from .recheck import snapshot


def brief(store, workspace, task_id, *, version=None, conditions=None, strict=None, max_bytes=8192,
          require_origin=False):
    if type(max_bytes) is not int or not 1024 <= max_bytes <= 24576:
        raise ValueError("max_bytes must be 1024..24576")
    meta, packets, signals = snapshot(store, workspace, version, conditions, strict, focus=identifier(task_id),
                                      require_origin=require_origin)
    (packet, rows), = packets
    task = packet["task"]
    ref = dict(task_id=task_id, revision=task["revision"])
    warnings, decisions, failures = [], [], []
    if policy := task.get("delivery"):
        meta["strict"] = True
        meta["required_conclusions"] = policy["required"]
        if "completion" in task:
            meta["completion"] = task["completion"]
        for key in policy["required"]:
            if key not in rows:
                warnings.append(dict(claim=key, action="recheck", reasons=["missing_required"], path=[key]))
    for claim in packet["claims"]:
        key = claim["id"]
        row = rows[key]
        if not row["usable"]:
            action = "exclude" if claim["state"] in ("withdrawn", "invalidated") else "recheck"
            warning = dict(claim=key, action=action, reasons=row["reasons"], path=row["example_path"])
            if "origin_issue" in row:
                warning["origin_issue"] = row["origin_issue"]
            warnings.append(warning)
        else:
            decisions.append(dict(claim=key, action="use", text=claim["text"],
                                  accepted_at_close=key in task["conclusions"],
                                  requires=claim["requires"], evidence=sorted(row["active"])))
    plans = {p["id"]: p for p in packet["experiments"] if not p.get("withdrawal")}
    attempts, _, alerts = attempt_history(packet, plans, meta["version"], meta["conditions"],
                                          strict=meta["strict"], signals=signals)
    for row in attempts:
        if row["status"] == "failed":
            failures.append(dict(attempt=row["id"], guidance="compare_conditions" if row["reasons"] or not (
                meta["conditions"] and meta["version"]) else "avoid_repeat"))
    # Не возвращаем тексты попыток, заголовок, цель, результат, тест или цитаты.
    # Шаг из handoff не проверен: для небезопасного контекста только адрес.
    proposal = {"handoff": ref} if task["next_step"] else None
    if require_origin and "rule" in task:
        # При тесном бюджете сначала объясняем отказ от самой публикации.
        warnings.sort(key=lambda item: item["claim"] != "rule")
    blocked = next((w for w in warnings if w["action"] == "recheck"), None)
    if blocked and (issue := blocked.get("origin_issue")):
        nearest = dict(operation="review", task_id=issue["task_id"], claim=issue["claim"])
    elif blocked:
        nearest = dict(operation="review", claim=blocked["path"][-1])
    elif task["next_step"]:
        nearest = dict(operation="inspect_proposal")
    else:
        nearest = None
    checkpoint = task.get("checkpoint_origin", {})
    comparison = {key: checkpoint[key] for key in ("checkout_changed", "head_changed") if key in checkpoint}
    warnings[:0] = [dict(reason=key) for key, changed in comparison.items() if changed]
    for alert in alerts:
        warnings.append({k: alert[k] for k in ("reason", "attempt", "experiment", "attempts") if k in alert})
    context = "context --for-use" + (" --require-origin" if require_origin else "")
    result = dict(**meta, task=dict(**ref, status=task["status"], recorded_version=task.get("version")),
                  proposed=proposal, next_check=nearest, warnings=[], decisions=[], failures=[],
                  read_more=f"{context} (same task, version and conditions); handoff at revision for history",
                  omitted=dict(warnings=len(warnings), decisions=len(decisions), failures=len(failures)))

    def fits():
        return len(canonical(result).encode()) <= max_bytes

    if comparison:
        result["task"]["checkpoint_origin"] = comparison
        if not fits():
            # Снимок привязан к полной проекции. В тесной карточке сохраняем
            # читателя, область, цель, сравнение и точную ссылку на передачу.
            result["read_more"] = context
            result["origin"].pop("branch", None)
            if task.get("version") == meta["version"]:
                result["task"].pop("recorded_version")
            if nearest == {"operation": "inspect_proposal"}:
                result["next_check"] = None
    if not fits():
        raise ValueError(f"increase max_bytes to {len(canonical(result).encode())} for task binding and continuation")
    included = set()
    for section, items in (("warnings", warnings), ("failures", failures), ("decisions", decisions)):
        for item in items:
            if section == "decisions" and not included.issuperset(item["requires"]):
                continue
            result[section].append(item)
            result["omitted"][section] -= 1
            if item.get("reason") in comparison and not fits():
                result["read_more"] = context
            if "origin_issue" in item and not fits():
                # Указатель next_check уже ведёт к месту разрыва. При тесном
                # бюджете сначала сокращаем подсказку, затем дублирующий путь.
                result["read_more"] = context
                if not fits():
                    result[section][-1] = dict(claim=item["claim"], action=item["action"],
                                               reasons=[item["origin_issue"]["reason"]])
            if not fits():
                result[section].pop()
                result["omitted"][section] += 1
            elif section == "decisions":
                included.add(item["claim"])
    result["task"]["head"] = task["head"]
    if not fits():
        # task_id и revision обязательны даже при минимальном бюджете.
        del result["task"]["head"]
    if (proposal and decisions and not warnings and not task.get("related")
            and (not checkpoint or comparison.get("head_changed") is False)
            and not result["omitted"]["decisions"]
            and all(not row["reasons"] for row in attempts)
            and all(obs["id"] in rows[obs["claim"]]["active"] for obs in packet["evidence"])):
        proposal["next_step"] = task["next_step"]
        if not fits():
            proposal.pop("next_step")
    if comparison:
        result["task"]["checkpoint_origin"] = checkpoint
        if not fits():
            result["task"]["checkpoint_origin"] = comparison
    return result
