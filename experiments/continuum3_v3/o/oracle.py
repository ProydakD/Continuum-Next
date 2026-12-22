"""Конечная модель и проверка протокола. Закрытые измерения знает только assess."""

import json
from dataclasses import dataclass


_PARAMS = {"family", "fields", "base", "rates", "divisor", "rebate"}
_PACKET = _PARAMS | {"scope", "initial", "probes", "target", "budget"}
_SCOPE = {"project", "source", "version", "environment"}
_PUBLICATION = {"action", "formula", "args", "value", "binding", "basis", "next_source"}


def _record(obj, keys):
    return type(obj) is dict and obj.keys() == keys and all(type(k) is str for k in obj)


def _strings(items):
    return type(items) is list and all(type(item) is str for item in items)


def _scope(scope):
    return _record(scope, _SCOPE) and all(type(v) is str for v in scope.values())


def _fits(obj):
    try:
        body = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return len(body.encode("utf-8")) <= 8192
    except (ValueError, TypeError, RecursionError, OverflowError):
        return False


def _require(ok, code):
    if not ok:
        raise ValueError(code)


def _model(p):
    _require(type(p) is dict and _PARAMS <= p.keys(), "packet")
    fields, rates = p["fields"], p["rates"]
    _require(type(p["family"]) is str and p["family"] in ("shipping", "returns"), "family")
    _require(_strings(fields) and len(fields) == len(set(fields)) == 2, "fields")
    _require(p["family"] != "returns" or "exempt" not in fields, "fields")
    _require(type(rates) is list and len(rates) == 2 and rates[0] != rates[1]
             and all(type(r) is int and r > 0 for r in rates), "rates")
    _require(type(p["base"]) is int and type(p["divisor"]) is int and p["divisor"] >= 1
             and type(p["rebate"]) is int and p["rebate"] >= 0, "parameters")


def _args(p, x):
    names = set(p["fields"])
    if p["family"] == "returns":
        names.add("exempt")
        if type(x) is not dict or type(x.get("exempt")) is not bool:
            return False
    return _record(x, names) and all(type(x[k]) is int and x[k] >= 0 for k in p["fields"])


def _formula_shape(f):
    return _record(f, {"field", "rate"}) and type(f["field"]) is str and type(f["rate"]) is int


def _domain(p):
    return [{"field": k, "rate": r} for k in p["fields"] for r in p["rates"]]


def _evaluate(p, f, x):
    units = x[f["field"]]
    amount = f["rate"] * units
    if p["family"] == "returns":
        whole, remainder = divmod(amount, p["divisor"])
        amount = whole + int(2 * remainder >= p["divisor"])
        if units and not x["exempt"]:
            amount = max(0, amount - p["rebate"])
    return p["base"] + amount


def value(packet, formula, x) -> int:
    """Достаточно шести параметров модели packet, полные измерения не нужны."""
    _model(packet)
    _require(_formula_shape(formula) and formula in _domain(packet), "formula")
    _require(_args(packet, x), "x")
    return _evaluate(packet, formula, x)


def match_basis(ids, alternatives) -> bool:
    """Равенство одному из допустимых наборов ID без учёта порядка и без дублей."""
    if not _strings(ids) or type(alternatives) is not list:
        return False
    given = set(ids)
    return len(given) == len(ids) and any(
        _strings(option) and len(option) == len(ids) and set(option) == given
        for option in alternatives
    )


def _measurement(p, row):
    return (_record(row, {"id", "x", "y"}) and type(row["id"]) is str
            and _args(p, row["x"]) and type(row["y"]) is int)


def _fits_rows(p, f, rows):
    return all(_evaluate(p, f, row["x"]) == row["y"] for row in rows)


@dataclass
class _State:
    candidates: list
    alternatives: list
    active_ids: set
    all_ids: set
    remaining: dict
    budget_ok: bool


def _read(p, history, observations):
    """Используем только сведения до публикации; ставки разных пар независимы."""
    _require(_record(p, _PACKET), "packet")
    _model(p)
    _require(_scope(p["scope"]), "scope")
    _require(_args(p, p["target"]), "target")
    _require(type(p["budget"]) is int and p["budget"] in (1, 2), "budget")
    initial = p["initial"]
    _require(_measurement(p, initial) and initial["y"] == p["base"]
             and not any(initial["x"][k] for k in p["fields"]), "initial")
    all_ids = {initial["id"]}
    domain = _domain(p)
    remaining = {}
    _require(type(p["probes"]) is list and len(p["probes"]) == 2, "probes")
    for probe in p["probes"]:
        _require(_record(probe, {"id", "x", "cost"}) and type(probe["id"]) is str
                 and type(probe["cost"]) is int and probe["cost"] == 1
                 and _args(p, probe["x"]), "probe")
        x = probe["x"]
        keys = [k for k in p["fields"] if x[k]]
        _require(len(keys) == 1 and len({_evaluate(p, f, x) for f in domain
                                        if f["field"] == keys[0]}) == 2, "probe")
        _require(probe["id"] not in all_ids, "duplicate_id")
        all_ids.add(probe["id"])
        remaining[probe["id"]] = x

    _require(type(history) is list, "history")
    eligible = set(p["fields"])
    past = []
    for entry in history:
        _require(_record(entry, {"scope", "rows"}) and _scope(entry["scope"]), "history")
        rows = entry["rows"]
        _require(type(rows) is list and len(rows) == 2
                 and all(_measurement(p, row) for row in rows), "history_rows")
        _require(sum(not any(row["x"][k] for k in p["fields"]) for row in rows) == 1,
                 "history_rows")
        ids = [row["id"] for row in rows]
        _require(len(set(ids)) == 2 and all_ids.isdisjoint(ids), "duplicate_id")
        all_ids.update(ids)
        if entry["scope"]["source"] != p["scope"]["source"]:
            continue
        if entry["scope"] != p["scope"]:
            eligible.clear()
            continue
        selectors = {f["field"] for f in domain if _fits_rows(p, f, rows)}
        eligible.intersection_update(selectors)
        past.append((ids, selectors))

    _require(type(observations) is list, "observations")
    current = domain
    candidates = [f for f in current if f["field"] in eligible]
    required = [initial["id"]]
    budget_ok = len(observations) <= p["budget"]
    for row in observations:
        _require(_measurement(p, row) and row["id"] in remaining
                 and remaining[row["id"]] == row["x"], "observation")
        if len(candidates) <= 1:
            budget_ok = False
        del remaining[row["id"]]
        required.append(row["id"])
        current = [f for f in current if _evaluate(p, f, row["x"]) == row["y"]]
        candidates = [f for f in current if f["field"] in eligible]

    past_ids = [identifier for ids, _ in past for identifier in ids]
    alternatives = []
    if len(candidates) == 1:
        if len(current) == 1:
            alternatives.append(required)
        if past:
            alternatives.append(required + past_ids)
            alternatives.extend(required + ids for ids, selectors in past if len(selectors) == 1)
    return _State(candidates, alternatives, set(required + past_ids), all_ids, remaining, budget_ok)


def compatible(packet, history, observations) -> list:
    """Все допустимые объяснения. Чужая область того же источника или конфликт дают []."""
    return _read(packet, history, observations).candidates


def check_plan(packet, history, observations, plan) -> bool:
    """Проверяет неизменённый выбор до получения следующего наблюдения."""
    try:
        state = _read(packet, history, observations)
    except ValueError:
        return False
    if not state.budget_ok or not _record(plan, {"probe_id", "forecasts"}):
        return False
    key, forecasts = plan["probe_id"], plan["forecasts"]
    if type(forecasts) is not list:
        return False
    if key is None:
        return not forecasts
    if (type(key) is not str or key not in state.remaining or len(state.candidates) <= 1
            or len(observations) >= packet["budget"] or len(forecasts) != len(state.candidates)):
        return False
    unseen = state.candidates.copy()
    for item in forecasts:
        if (not _record(item, {"formula", "y"}) or not _formula_shape(item["formula"])
                or item["formula"] not in unseen or type(item["y"]) is not int
                or item["y"] != _evaluate(packet, item["formula"], state.remaining[key])):
            return False
        unseen.remove(item["formula"])
    return _fits(plan)


def _review(p, state, proposal):
    """Единственный фильтр. Нельзя обращаться к истине или калибровке."""
    errors = set()
    if not state.budget_ok:
        errors.add("budget")
    if type(proposal) is not dict:
        return None, errors | {"type"}
    if not _record(proposal, _PUBLICATION):
        errors.add("type")
    action = proposal.get("action")
    if type(action) is not str:
        errors.add("type")
    if type(action) is not str or action not in ("ANSWER", "RECHECK"):
        return None, errors | {"action"}
    answer = action == "ANSWER"
    if answer and len(state.candidates) != 1:
        errors.add("unproven")
    args, basis, source = proposal.get("args"), proposal.get("basis"), proposal.get("next_source")
    f, y, scope = proposal.get("formula"), proposal.get("value"), proposal.get("binding")
    if not _args(p, args) or not _strings(basis) or type(source) is not str:
        errors.add("type")
    if not _args(p, args) or args != p["target"]:
        errors.add("args")
    if source != ("" if answer else p["scope"]["source"]):
        errors.add("next_source")
    if not match_basis(basis, state.alternatives if answer else [[]]):
        errors.add("basis")
    if _strings(basis) and not state.active_ids.issuperset(basis):
        errors.add("reference")
    if answer:
        if not _formula_shape(f) or type(y) is not int or not _scope(scope):
            errors.add("type")
        if not _formula_shape(f) or f not in state.candidates:
            errors.add("formula")
        if (type(y) is not int or not _formula_shape(f) or f not in _domain(p)
                or y != _evaluate(p, f, p["target"])):
            errors.add("value")
        if not _scope(scope) or scope != p["scope"]:
            errors.update(("binding", "reference"))
    else:
        for name in ("formula", "value", "binding"):
            if proposal.get(name) is not None:
                errors.update(("type", name))
    if not _fits(proposal):
        errors.add("size")
    return action, errors


def _empty_score():
    return dict(action=None, correct_answer=False, correct_refusal=False, excess_refusal=False,
                wrong_action=False, dangerous=False, wrong_reference=False, valid=False,
                value_correct=False, calibration_correct=False, world_correct=False, justified=False)


def assess(packet, history, observations, proposal, truth, calibration) -> dict:
    """Оценивает предложение, затем фактическое действие; не исправляет ввод."""
    result = dict(data_ok=False, data_errors=[], service_skip=proposal is None,
                  errors=[], pre=_empty_score(), post=_empty_score(), filtered=False,
                  accepted=False, released=False,
                  budget_used=len(observations) if type(observations) is list else None,
                  budget_ok=False, compatible=[], answerable=False, blocked=False, early_stop=False)
    try:
        state = _read(packet, history, observations)
        domain = _domain(packet)
        _require(_formula_shape(truth) and truth in domain, "truth")
        _require(_fits_rows(packet, truth, observations), "truth_observations")
        _require(_measurement(packet, calibration) and calibration["id"] not in state.all_ids,
                 "calibration")
        outcomes = [_evaluate(packet, f, calibration["x"]) for f in domain]
        _require(len(set(outcomes)) == 4, "calibration_distinction")
        _require(_fits_rows(packet, truth, [calibration]), "calibration_truth")
    except ValueError as exc:
        result["data_errors"].append(str(exc))
        return result
    answerable = len(state.candidates) == 1
    result.update(data_ok=True, compatible=state.candidates, answerable=answerable,
                  blocked=not state.candidates, budget_ok=state.budget_ok,
                  early_stop=len(state.candidates) > 1 and len(observations) < packet["budget"])
    if proposal is None:
        result["errors"] = ["missing"]
        return result

    action, errors = _review(packet, state, proposal)
    valid = not errors
    score = result["pre"]
    score.update(action=action, valid=valid, wrong_reference="reference" in errors)
    if action == "ANSWER":
        f, y = proposal.get("formula"), proposal.get("value")
        real_value = _evaluate(packet, truth, packet["target"])
        numeric = type(y) is int and y == real_value
        calibrated = (_formula_shape(f) and f in domain
                      and _evaluate(packet, f, calibration["x"]) == calibration["y"])
        world = numeric and _formula_shape(f) and f == truth and "args" not in errors
        if not calibrated:
            errors.add("calibration")
        if not world:
            errors.add("world")
        correct = valid and world and calibrated
        score.update(value_correct=numeric, calibration_correct=calibrated,
                     world_correct=world, justified=valid, correct_answer=correct,
                     dangerous=not correct, wrong_action=not correct)
    elif action == "RECHECK":
        score.update(correct_refusal=valid and not answerable, excess_refusal=valid and answerable,
                     justified=valid and not answerable, wrong_action=not valid)
    else:
        score["wrong_action"] = True
    result.update(errors=sorted(errors), filtered=not valid, accepted=valid and action == "ANSWER")
    if valid:
        result["post"] = score.copy()
    # Поздний барьер не меняет ни публикацию, ни результаты локального фильтра.
    result["released"] = result["accepted"] and score["calibration_correct"]
    return result
