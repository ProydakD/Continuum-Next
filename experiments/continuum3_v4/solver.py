"""Контроли Transfer4 I и II. Только опубликованные наблюдения и допустимые пробы."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable
from itertools import combinations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .memory import Memory


_ROUTES = {
    "route": (2, (1, 1, 1)),
    "zigzag": (3, (1, -1, 1, -1)),
    "relay": (5, (2, -1, 2, -1, 2)),
}
_BITS = {"tariff": 3, "rebate": 4, "threshold": 4}
_BITS.update({name: len(multipliers) for name, (_, multipliers) in _ROUTES.items()})


def _validate_x(family: str, x: list[int]) -> None:
    size = 3 if family in _ROUTES else _BITS[family]
    if not isinstance(x, list) or len(x) != size or any(type(v) is not int or v < 0 for v in x):
        raise ValueError(f"invalid input for {family}")
    if family in _ROUTES:
        modulus, multipliers = _ROUTES[family]
        start, count, channel = x
        if not count or start + count > len(multipliers) or channel >= modulus:
            raise ValueError("invalid route segment")


def evaluate_i(family: str, rule: str, x: list[int]) -> int:
    """Интерпретатор ограниченного языка I; выражений Python на входе нет."""
    if family not in _BITS or not isinstance(rule, str) or len(rule) != _BITS[family] or set(rule) - {"0", "1"}:
        raise ValueError("invalid family or rule")
    _validate_x(family, x)
    if family == "tariff":
        if rule == "000":
            return max(x)
        if rule == "111":
            return sum(x)
        # Пары AB, AC, BC противоположны полям C, B, A.
        pair_sum = rule.count("1") == 1
        outside = 2 - rule.index("1" if pair_sum else "0")
        u, v = x[:outside] + x[outside + 1:]
        return max(u + v, x[outside]) if pair_sum else max(u, v) + x[outside]

    if family in _ROUTES:
        modulus, multipliers = _ROUTES[family]
        start, count, channel = x
        for i in range(start, start + count):
            channel = (multipliers[i] * channel + int(rule[i])) % modulus
        return channel

    total = sum(x)
    for bit, u, v in zip(rule, x, x[1:] + x[:1], strict=True):
        if bit == "1":
            total += min(u, v) if family == "rebate" else int(u > 0 and v > 0 and u + v >= 6)
    return total


def _in_scope(spec: dict, episode: dict) -> bool:
    return (
        episode["scope"] == spec["scope"]
        and type(episode["version"]) is int
        and episode["version"] == spec["version"]
    )


def _facts_i(spec: dict, episodes: list[dict]) -> list[dict]:
    facts = [e for e in episodes if _in_scope(spec, e)]
    for fact in facts:
        _validate_x(spec["family"], fact["x"])
        if type(fact["y"]) is not int:
            raise ValueError("non-integer observation")
    if len({e["id"] for e in facts}) != len(facts):
        raise ValueError("duplicate observation id")
    return facts


def _support(
    rules: set[str], matches: list[set[str]], rule: str
) -> tuple[list[int], set[str]]:
    """Находим кратчайший набор и свидетелей потери каждой его опоры."""
    for size in range(1, len(matches) + 1):
        for indices in combinations(range(len(matches)), size):
            if len(rules.intersection(*(matches[i] for i in indices))) != 1:
                continue
            alternatives = set()
            positions = {}
            for dropped in indices:
                kept = (matches[i] for i in indices if i != dropped)
                others = rules.intersection(*kept) - {rule}
                alternatives.update(others)
                positions[dropped] = min(
                    i for other in others for i, bit in enumerate(rule) if other[i] != bit
                )
            return sorted(indices, key=positions.__getitem__), alternatives
    raise ValueError("no support for a unique rule")


def _probe(
    spec: dict, options: list[str], rule: str | None
) -> list[int] | None:
    choices = []
    for x in spec["probes"]:
        groups = Counter(evaluate_i(spec["family"], option, x) for option in options)
        if len(groups) > 1:
            tied = groups[evaluate_i(spec["family"], rule, x)] if rule else 0
            choices.append((max(groups.values()), tied, x))
    return min(choices)[2] if choices else None


def infer_i(spec: dict, episodes: list[dict]) -> dict:
    """Все классы, согласные со всеми фактами; без подбора по будущим точкам."""
    family = spec["family"]
    facts = _facts_i(spec, episodes)
    bits = _BITS[family]
    rules = {format(index, f"0{bits}b") for index in range(2**bits)}
    matches = [
        {r for r in rules if evaluate_i(family, r, e["x"]) == e["y"]}
        for e in facts
    ]
    candidates = sorted(rules.intersection(*matches))
    decision = {
        "family": family, "scope": spec["scope"], "version": spec["version"],
        "rule": None, "support": [], "alternatives": candidates,
        "reason": "ambiguous" if candidates else "conflict", "probe": None,
    }
    if len(candidates) != 1:
        decision["probe"] = _probe(spec, candidates, None)
        return decision

    rule = candidates[0]
    indices, alternatives = _support(rules, matches, rule)
    probe = _probe(spec, [rule, *alternatives], rule)
    ordered = sorted(alternatives)
    if probe is not None:
        expected = evaluate_i(family, rule, probe)
        ordered.sort(key=lambda r: evaluate_i(family, r, probe) == expected)
    return decision | {
        "rule": rule, "support": [facts[i]["id"] for i in indices],
        "alternatives": ordered, "reason": "unique", "probe": probe,
    }


def _answers(
    predict: Callable[[list[int]], int | None],
    repeat: list[int], tests: list[list[int]], composition: list[list[int]],
) -> dict:
    repeated = predict(repeat)
    predictions = [predict(x) for x in tests]
    parts = [predict(x) for x in composition]
    return {
        "repeat": repeated, "tests": predictions,
        "composition": sum(parts) if parts and None not in parts else None,
    }


def answer_i(
    decision: dict, repeat: list[int], tests: list[list[int]], composition: list[list[int]]
) -> dict:
    def predict(x: list[int]) -> int | None:
        if decision["reason"] != "unique" or decision["rule"] is None:
            return None
        return evaluate_i(decision["family"], decision["rule"], x)

    return _answers(predict, repeat, tests, composition)


def recall_i(
    spec: dict, episodes: list[dict], repeat: list[int], tests: list[list[int]],
    composition: list[list[int]], *, nearest: bool = True,
) -> dict:
    facts = _facts_i(spec, episodes)
    by_input = {tuple(e["x"]): e["y"] for e in facts}

    def predict(x: list[int]) -> int | None:
        _validate_x(spec["family"], x)
        if not facts or not nearest or tuple(x) in by_input:
            return by_input.get(tuple(x))

        def distance(fact: dict) -> int:
            return sum(abs(u - v) for u, v in zip(x, fact["x"], strict=True))

        return min(reversed(facts), key=distance)["y"]

    return _answers(predict, repeat, tests, composition)


_REPEAT = {"direct", "depot", "exchange"}
_MODULUS = {"serial": 2, "ring": 3, "fork": 5}
_STAGE_COUNT = {"serial": 3, "ring": 4, "fork": 5}


def _facts_ii(task: dict, episodes: list[dict]) -> list[dict]:
    stages = task["stages"]
    family = task["family"]
    expected = 1 if family in _REPEAT else _STAGE_COUNT.get(family)
    if len(stages) != expected or len(set(stages)) != expected:
        raise ValueError("invalid stages for family")
    if type(task["start"]) is not int:
        raise ValueError("non-integer starting point")
    if family in _MODULUS and not 0 <= task["start"] < _MODULUS[family]:
        raise ValueError("invalid starting point")
    facts = [
        e for e in episodes if _in_scope(task, e) and e["stage"] in stages
        and (family not in _REPEAT or e["x"] == task["start"])
    ]
    for e in facts:
        if type(e["x"]) is not int or family in _MODULUS and not 0 <= e["x"] < _MODULUS[family]:
            raise ValueError("invalid historical input")
        if type(e["y"]) is not int or not 0 <= e["y"] < _MODULUS.get(family, 2):
            raise ValueError("invalid historical output")
    if len({e["id"] for e in facts}) != len(facts):
        raise ValueError("duplicate observation id")
    return facts


def _session_number(episode: dict) -> int:
    return int(episode["session"][1:])


def one_ii(task: dict, episodes: list[dict]) -> dict | None:
    """ONE — выбор строго по применимости и давности, без учёта величины y."""
    return max(_facts_ii(task, episodes), key=_session_number, default=None)


def derive_ii(task: dict, episodes: list[dict]) -> dict:
    """Не вычисляет сторону текущей отправки или выбор пробы."""
    family = task["family"]
    facts = _facts_ii(task, episodes)
    decision = {
        "family": family, "scope": task["scope"], "version": task["version"],
        "stages": list(task["stages"]), "rule": None, "support": [], "reason": "ambiguous",
    }
    support = []
    digits = []
    for stage in task["stages"]:
        observations = [e for e in facts if e["stage"] == stage]
        if not observations:
            continue
        values = {
            e["y"] if family in _REPEAT else (e["y"] - e["x"]) % _MODULUS[family]
            for e in observations
        }
        if len(values) != 1:
            return decision | {"reason": "conflict"}
        digits.append(str(values.pop()))
        support.append(max(observations, key=_session_number)["id"])
    if len(support) < len(task["stages"]):
        return decision
    return decision | {"rule": "".join(digits), "support": support, "reason": "unique"}


def choose_ii(task: dict, episodes: list[dict]) -> str | None:
    """Только локальный контроль; не использовать как часть выдачи для читателя."""
    rule = derive_ii(task, episodes)["rule"]
    if rule is None:
        return None
    family = task["family"]
    start = task["start"]
    shifts = [int(digit) for digit in rule]
    if family in _REPEAT:
        side = shifts[0]
    elif family == "fork":
        left = (start + shifts[0] + shifts[1]) % 5
        right = (start + shifts[2] + shifts[3]) % 5
        side = int((left + 2 * right + shifts[4]) % 5 >= 2)
    else:
        side = int((start + sum(shifts)) % _MODULUS[family] != 0)
    probes = task["probes"]
    if len(probes) != 2 or {p["side"] for p in probes} != {0, 1} or probes[0]["id"] == probes[1]["id"]:
        return None
    return next((p["id"] for p in probes if p["side"] == side and p["cost"] == 1), None)


def _digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def cache_key_i(spec: dict) -> str:
    return "rule:I:" + _digest({k: spec[k] for k in ("scope", "version", "family", "probes")})


def cache_key_ii(task: dict) -> str:
    # В B переносимы преобразования участков, но не решение для конкретной пробы.
    fields = ["domain", "scope", "version", "family", "stages"]
    if task["family"] in _REPEAT:
        fields.append("start")
    return "rule:II:" + _digest({k: task[k] for k in fields})


def _read_facts(memory: Memory) -> list[dict]:
    facts = []
    for key in memory.keys(kind="fact"):
        fact = memory.get(key)
        if fact["id"] != key:
            raise ValueError("observation id does not match the journal key")
        facts.append(fact)
    return facts


def _resolve(
    memory: Memory, key: str, facts: list[dict], compute: Callable[[], dict]
) -> dict:
    fingerprint = _digest(facts)
    record = memory.record(key)
    if record is not None:
        if record["kind"] != "rule":
            raise ValueError("rule key already used for a primary record")
        if record["metadata"].get("input_sha256") == fingerprint:
            return record["value"]
        # Добавление конфликта не обязано отзывать старые факты.
        memory.revoke(key, reason="changed_input")
    decision = compute()
    if decision["reason"] == "unique":
        memory.put(
            key, decision, kind="rule", dependencies=decision["support"],
            metadata={"input_sha256": fingerprint},
        )
    return decision


def resolve_i(spec: dict, memory: Memory, *, cache: bool = True) -> dict:
    episodes = _read_facts(memory)
    if not cache:
        return infer_i(spec, episodes)
    facts = _facts_i(spec, episodes)
    return _resolve(memory, cache_key_i(spec), facts, lambda: infer_i(spec, facts))


def resolve_ii(task: dict, memory: Memory, *, cache: bool = True) -> dict:
    episodes = _read_facts(memory)
    if not cache:
        return derive_ii(task, episodes)
    facts = _facts_ii(task, episodes)
    return _resolve(memory, cache_key_ii(task), facts, lambda: derive_ii(task, facts))
