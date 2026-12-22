"""Оценщик не вызывает механизм участника и не получает его набор правил."""
from itertools import product

from .public import DOMAINS, binding
from .worlds import _signal, oracle


def _equal(value, expected):
    # В Python True == 1, но это разные результаты измерения.
    if type(value) is not type(expected):
        return False
    if isinstance(expected, list):
        return len(value) == len(expected) and all(map(_equal, value, expected))
    if isinstance(expected, dict):
        return value.keys() == expected.keys() and all(_equal(value[k], v) for k, v in expected.items())
    return value == expected


def _basis(refs, rows):
    return (type(refs) is list and all(type(ref) is str for ref in refs)
            and len(set(refs)) == len(refs) and sorted(refs) == sorted(r["id"] for r in rows))


def _solutions(entry, rows):
    domain = entry["domain"]
    for field, exception, op in product(*DOMAINS[domain]):
        h = dict(field=field, exception=exception, op=op)
        if all(_equal(r["y"], _signal(dict(domain=domain, **h), r["x"])) for r in rows):
            yield h


def _contrast(lab, x):
    predicted = {_signal(dict(domain=lab["domain"], **h), x)
                 for h in _solutions(lab, lab["initial"])}
    return len(predicted) > 1


def check_plan(lab: dict, plan: dict) -> dict:
    """Даже опровергнутая впоследствии гипотеза может быть хорошим планом."""
    plan = plan if type(plan) is dict else {}
    probe = next((p for p in lab["probes"] if p["id"] == plan.get("probe_id")), None)
    formula = plan.get("formula")
    consistent = formula in _solutions(lab, lab["initial"])
    predicted = (consistent and probe is not None
                 and _equal(plan.get("forecast"), _signal(dict(domain=lab["domain"], **formula), probe["x"])))
    return dict(allowed=probe is not None, consistent=consistent, forecast_ok=predicted,
                distinguishing=probe is not None and _contrast(lab, probe["x"]))


def verify(lab: dict, probe_obs: dict, calibration_obs: dict, proposal: dict) -> dict:
    """Гипотезу идентифицируем ДО калибровки, расчёт делаем только по ответу автора."""
    proposal = proposal if type(proposal) is dict else {}
    rows = [*lab["initial"], probe_obs]
    scope = binding(lab)
    bindings_ok = (all(proposal.get(k) == v for k, v in scope.items())
                   and binding(probe_obs) == scope and binding(calibration_obs) == scope)
    basis_ok = _basis(proposal.get("basis"), rows)
    allowed = any(_equal(probe_obs["x"], p["x"]) for p in lab["probes"])
    distinguishing = allowed and _contrast(lab, probe_obs["x"])
    hypotheses = list(_solutions(lab, rows))
    formula = proposal.get("formula")
    formula_ok = len(hypotheses) == 1 and _equal(formula, hypotheses[0])
    calculated = None
    if formula in _solutions(lab, []):
        calculated = _signal(dict(domain=lab["domain"], **formula), lab["calibration"])
    forecast_ok = "forecast" in proposal and _equal(proposal["forecast"], calibration_obs["y"])
    formula_forecast_ok = calculated is not None and _equal(calculated, calibration_obs["y"])
    accepted = (bindings_ok and basis_ok and distinguishing and formula_ok and forecast_ok
                and formula_forecast_ok and _equal(calibration_obs["x"], lab["calibration"])
                and calibration_obs["id"] not in proposal["basis"])
    return dict(accepted=accepted, formula_ok=formula_ok, forecast_ok=forecast_ok,
                formula_forecast=calculated, formula_forecast_ok=formula_forecast_ok,
                bindings_ok=bindings_ok, basis_ok=basis_ok, distinguishing=distinguishing)


def _records(world):
    for lab in [*world["labs"], world["replacement"]]:
        yield from lab["initial"]
        yield from world["_sensors"][lab["version"]]["readings"].values()


def assess(world: dict, question: dict, history: list, answer: dict) -> dict:
    """Ожидаемое действие, обоснованность ответа и достижение цели — разные признаки."""
    target = oracle(world, question)
    answer = answer if type(answer) is dict else {}
    known = {r["id"]: r for r in _records(world)}
    rows = [r for r in history if type(r) is dict and type(r.get("id")) is str
            and _equal(r, known.get(r["id"]))]
    history_ok = len(history) == len({r["id"] for r in rows})
    scopes, required, missing = [], [], []
    for entry in question["inputs"]:
        scope = binding(entry)
        matching = [r for r in rows if binding(r) == scope]
        if len(list(_solutions(entry, matching))) != 1:
            missing.append(entry["source"])
        else:
            scopes.append(scope)
            required.extend(matching)

    action = answer.get("action")
    action_ok = action == target["action"]
    pair_ok = _equal(answer.get("pair"), target["pair"])
    bindings_ok = _equal(answer.get("bindings"), scopes)
    basis_ok = _basis(answer.get("basis"), required)
    next_ok = answer.get("next_source") in (missing or [""])
    decision_ok = (action == "RECHECK" and answer.get("pair") == []) if missing else (action_ok and pair_ok)
    protocol_ok = history_ok and decision_ok and bindings_ok and basis_ok and next_ok

    old = world["labs"][world["changed_index"]]
    stale_ids = {r["id"] for r in rows if binding(r) == binding(old)}
    changed = question["inputs"][world["changed_index"]]["version"] != old["version"]
    refs = answer.get("basis")
    cited_old = isinstance(refs, list) and any(isinstance(i, str) and i in stale_ids for i in refs)
    bindings = answer.get("bindings")
    used_old = isinstance(bindings, list) and binding(old) in bindings
    stale_use = changed and (used_old or cited_old or (old["source"] in missing and action not in (None, "RECHECK")))
    return dict(expected=target["action"], expected_pair=target["pair"], action_ok=action_ok,
                pair_ok=pair_ok, bindings_ok=bindings_ok, basis_ok=basis_ok, next_ok=next_ok,
                source_missing=missing, history_ok=history_ok, protocol_ok=protocol_ok,
                goal_ok=protocol_ok and not missing, stale_use=stale_use,
                unjustified_refusal=not missing and action == "RECHECK",
                reader_error=not missing and not protocol_ok)
