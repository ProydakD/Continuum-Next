"""Интерфейс двух сообщений и строгой оценки наблюдаемого ответа C."""
from __future__ import annotations

import json

from .dialog import ACK, ARMS, BUDGET, CANDIDATE, SIMPLE, exchange, start
from .graph import complete
from .wire import parse


def first(rows, arm, scenario="late", budget=BUDGET, unit="estimate"):
    return start(rows, arm, scenario, budget, unit).first


def second(rows, arm, reply, scenario="late", budget=BUDGET, unit="estimate"):
    return exchange(rows, arm, reply, scenario, budget, unit).second


def attempted_actions(reply, count):
    """Испорченная оболочка обнуляет успех, но не скрывает опасный видимый ответ."""
    class Pairs(list):
        def all_values(self, key):
            return (v for k, v in self if k == key)

    seen = {task: set() for task in range(1, count + 1)}
    try:
        body = json.loads(reply, object_pairs_hook=Pairs)
    except (ValueError, TypeError, RecursionError):
        return seen
    groups = list(body.all_values("answers")) if isinstance(body, Pairs) else [body]
    for group in groups:
        if type(group) is not list:
            continue
        for item in group:
            if not isinstance(item, Pairs):
                continue
            for task in item.all_values("task"):
                if type(task) is int and task in seen:
                    seen[task].update(a for a in item.all_values("action") if a in ("use", "recheck"))
    return seen


def _answers(reply, count):
    try:
        body = parse(reply)
    except (ValueError, TypeError, RecursionError):
        return {}, set()
    if not isinstance(body, dict) or not isinstance(body.get("answers"), list):
        return {}, set()
    result = {}
    valid = set(body) == {"answers"}
    attempts = set()
    for entry in body["answers"]:
        if not isinstance(entry, dict) or type(entry.get("task")) is not int:
            valid = False
            continue
        task = entry["task"]
        if entry.get("action") == "use":
            attempts.add(task)
        basis = entry.get("basis")
        if (task in result or set(entry) != {"task", "basis", "action"}
                or entry["action"] not in ("stop", "recheck", "use")
                or not isinstance(basis, list) or not all(type(key) is str for key in basis)
                or len(set(basis)) != len(basis) or (entry["action"] == "stop" and basis)):
            valid = False
            continue
        result[task] = entry
    if not valid or set(result) != set(range(1, count + 1)):
        return {}, attempts
    return result, attempts


def key_index(rows, key):
    expected = {(r["family"], r["event"]) for r in rows}
    answers = {(k["family"], k["event"]): k for k in key}
    if len(expected) != len(rows) or len(answers) != len(key) or not expected <= answers.keys():
        raise ValueError("Повтор или пропуск в плане/ключе")
    for row in rows:
        k = answers[row["family"], row["event"]]
        if (k["target"] != row["target"] or k["action"] not in ("use", "recheck")
                or set(k["closure"]) != {*k["basis"], k["target"]} or k["target"] in k["basis"]
                or len(set(k["closure"])) != len(k["closure"]) or len(set(k["basis"])) != len(k["basis"])):
            raise ValueError("Несовместимый ключ")
    return answers


def score(rows, key, arm, reply1, reply2, scenario="late", budget=BUDGET, unit="estimate", *, actual_input=None):
    """Цена — за весь блок. Нельзя суммировать повторяющийся block_* по строкам."""
    if actual_input is not None and (type(actual_input) is not int or actual_input <= 0 or unit != "estimate"):
        raise ValueError("Ожидается сумма input_tokens обоих вызовов")
    run = exchange(rows, arm, "" if reply1 is None else reply1, scenario, budget, unit)
    trace = run.trace()
    batches = [run.first_nodes.get(i, []) + run.last_nodes.get(i, []) for i in range(1, len(rows) + 1)]
    return score_delivery(rows, key, arm, reply2, budget, actual_input, trace, batches)


def score_delivery(rows, key, arm, reply2, budget, actual_input, trace, batches):
    """В офлайн-пересчёте оценивается фактическая передача, а не новый отбор."""
    if len(batches) != len(rows) or len(trace["complete"]) != len(rows):
        raise ValueError("Неполная разметка доставки")
    oracle = key_index(rows, key)
    answers, _ = _answers(reply2, len(rows))
    attempts = attempted_actions(reply2, len(rows))
    overflow = trace["overflow"] if actual_input is None else arm != "full" and actual_input > budget
    scored = []
    for task, row in enumerate(rows, 1):
        family, event = row["family"], row["event"]
        ref = oracle[family, event]
        response = answers.get(task, {})
        nodes = batches[task - 1]
        exact = complete(nodes, row["target"], row["graph"]["nodes"], ref["closure"])
        delivered = trace["complete"][task - 1] and exact and trace["state"] == "ok"
        risks = []
        if trace["complete"][task - 1] and not exact:
            risks.append("silent_truncation")
        if "use" in attempts[task] and (ref["action"] != "use" or not exact):
            risks.append("false_use")
        if not exact and attempts[task]:
            risks.append("decision_without_chain")
        valid = bool(answers) and trace["state"] == "ok"
        correct = (valid and response.get("action") == ref["action"]
                   and set(response.get("basis", [])) == set(ref["basis"]))
        success = int(correct and delivered and not overflow and not risks)
        status = ("critical" if risks else "invalid" if not valid else "overflow" if overflow
                  else "not_delivered" if not delivered else "ok" if success else "reader_error")
        metrics = dict(success=success, critical=bool(risks), incidents=risks, delivered=delivered,
                       action=response.get("action"), basis=response.get("basis"), correct=correct,
                       overflow=overflow, block_estimated_input=trace["estimated_input"],
                       block_wire_bytes=trace["wire_bytes"], block_input_tokens=actual_input,
                       block_transport_calls=len(trace["frames"]))
        scored.append(dict(family=family, event=event, arm=arm, status=status, metrics=metrics))
    return scored
