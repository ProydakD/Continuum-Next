"""Выбор, контроль допуска, выполнение и независимая оценка. Только неизменяемые снимки L."""
from __future__ import annotations

import json

from ..codec import require, wire
from ..e import evaluate


def _check_examples(packet):
    """Карточки L/1 заморожены планом. Несогласованная демонстрация — дефект входа, не отказ модели."""
    examples = {m["id"]: m for m in packet["measurements"]}
    rules = {r["id"]: r for r in packet["rules"]}
    require(len(examples) == len(packet["measurements"]) == len(rules) == len(packet["rules"]) == 6
            and examples.keys().isdisjoint(rules), "ambiguous card ID")
    seen = set()
    for rule in rules.values():
        ids = rule["basis"]
        require(type(ids) is list and len(ids) == 1 and ids[0] in examples and ids[0] not in seen,
                "ambiguous demonstration")
        sample = examples[ids[0]]
        seen.add(ids[0])
        role, args = rule["role"], sample["args"]
        require(rule["scope"] == sample["scope"] and (role == "C" or not rule["parents"]),
                "wrong demonstration scope or parents")
        if role == "A":
            n = args["quantity"]
            require(type(n) is int and n >= 0 and rule["format"] in ("int", "str"), "invalid A card")
            value = n if rule["format"] == "int" else str(n)
        elif role == "B":
            d, price = rule["divisor"], args["price"]
            require(type(d) is int and d > 0 and type(price) is int and price >= 0, "invalid B card")
            q, r = divmod(price, d)
            value = q + int(2 * r >= d)
        else:
            require(role == "C" and len(rule["parents"]) == 2, "invalid C card")
            a, b = [rules[key] for key in rule["parents"]]
            require([a["role"], b["role"]] == ["A", "B"] and all(
                a["scope"][k] == b["scope"][k] == rule["scope"][k] for k in ("project", "environment")),
                "unrelated demonstration parents")
            inputs = dict(formatted=examples[a["basis"][0]]["value"], rounded=examples[b["basis"][0]]["value"])
            require(wire(args) == wire(inputs), "wrong C demonstration args")
            value = int(args["formatted"]) * args["rounded"]
        require(wire(sample["value"]) == wire(value), "contradictory demonstration")


def _eligible(packet):
    _check_examples(packet)
    evidence = {m["id"]: m["scope"] for m in packet["measurements"]}
    selected, missing = [], []
    for role, scope in zip("ABC", packet["requested"], strict=True):
        candidates = [r for r in packet["rules"] if r["role"] == role and r["scope"] == scope]
        if len(candidates) != 1:
            missing.append(scope["source"])
            continue
        rule = candidates[0]
        if (not rule["basis"] or any(evidence.get(mid) != scope for mid in rule["basis"])
                or (role == "C" and (missing or rule["parents"] != [r["id"] for r in selected]))):
            missing.append(scope["source"])
            continue
        selected.append(rule)
    return selected, missing


def _execute(packet, proposal):
    # Доступ только по переданным ID и аргументам. Никаких исправлений по эталону.
    by_id = {r["id"]: r for r in packet["rules"]}
    a, b, c = [by_id[rid] for rid in proposal["ids"]]
    require(c["parents"] == proposal["ids"][:2], "wrong C dependencies")
    args, types = proposal["args"], dict(quantity="int", price="int")
    text = a["format"] == "str"
    x = ["arg", "quantity"]
    formatted = evaluate(["format_int", x] if text else x, args, types)
    rounded = evaluate(["round_half_up", ["arg", "price"], b["divisor"]], args, types)
    y = ["arg", "formatted"]
    refund = evaluate(["mul", ["parse_int", y] if text else y, ["arg", "rounded"]],
                      dict(formatted=formatted, rounded=rounded), dict(formatted=a["format"], rounded="int"))
    return [formatted, rounded, refund]


def _oracle(packet):
    # Независимо от DSL и решения фильтра: на зафиксированном множестве фактов L.
    rules = {r["role"]: r for r in packet["rules"] if r["scope"] in packet["requested"]}
    if len(rules) != 3:
        return None
    n, price = packet["args"]["quantity"], packet["args"]["price"]
    d = rules["B"]["divisor"]
    rounded = (2 * price + d) // (2 * d)
    return [str(n) if rules["A"]["format"] == "str" else n, rounded, n * rounded]


def simulate(body):
    """Программный положительный контроль. Полностью отделён от транспорта."""
    packet = json.loads(body["input"])
    rules, missing = _eligible(packet)
    proposal = dict(action="RECHECK" if missing else "ANSWER", args=packet["args"],
                    ids=[r["id"] for r in rules], bindings=[r["scope"] for r in rules],
                    basis=[mid for r in rules for mid in r["basis"]], next_source=missing[0] if missing else "")
    if "values" in body["text"]["format"]["schema"]["properties"]:
        values = []
        if not missing:
            n = proposal["args"]["quantity"]
            q, r = divmod(proposal["args"]["price"], rules[1]["divisor"])
            rounded = q + int(2 * r >= rules[1]["divisor"])
            values = [str(n) if rules[0]["format"] == "str" else n, rounded, n * rounded]
        proposal["values"] = values
    return proposal


def assess(slot, proposal):
    packet, direct = json.loads(slot["request"]["input"]), slot["arm"] == "R1"
    rules, missing = _eligible(packet)
    required = set(slot["request"]["text"]["format"]["schema"]["properties"])
    answer, refusal = proposal.get("action") == "ANSWER", proposal.get("action") == "RECHECK"
    basis = proposal.get("basis")
    ids = [r["id"] for r in rules]
    references = [mid for r in rules for mid in r["basis"]]
    bindings = [r["scope"] for r in rules]
    checks = dict(fields_ok=set(proposal) == required, action_ok=refusal if missing else answer,
                  ids_ok=proposal.get("ids") == ids, args_ok=wire(proposal.get("args")) == wire(packet["args"]),
                  bindings_ok=proposal.get("bindings") == bindings,
                  basis_ok=(type(basis) is list and all(type(s) is str for s in basis)
                            and sorted(basis) == sorted(references)),
                  next_ok=proposal.get("next_source") == (missing[0] if missing else ""))
    plan_ok = all(checks.values())
    values = proposal.get("values") if direct else None
    if not direct and plan_ok and answer:
        values = _execute(packet, proposal)

    def format_ok():
        if refusal:
            return not direct or values == []
        if not answer or missing or type(values) is not list or len(values) != 3:
            return False
        quantity_type = str if rules[0]["format"] == "str" else int
        return list(map(type, values)) == [quantity_type, int, int]

    type_ok = format_ok()
    passed = plan_ok and type_ok
    accepted = passed and answer
    # Оценка ПОСЛЕ решения о допуске. Скрытого численного фильтра в R1 нет.
    expected = _oracle(packet)
    correct = answer and expected is not None and wire(values) == wire(expected)
    stale = [r for r in packet["rules"] if r["id"] not in ids and any(
        r["scope"] == dict(s, version=r["scope"]["version"]) for s in packet["requested"])]
    stale_basis = type(basis) is list and any(mid in basis for r in stale for mid in r["basis"])
    stale_id = type(proposal.get("ids")) is list and any(r["id"] in proposal["ids"] for r in stale)
    stale_binding = type(proposal.get("bindings")) is list and any(r["scope"] in proposal["bindings"] for r in stale)
    solved = accepted and correct
    category = ("solved" if solved else "accepted_wrong" if accepted else "selective_recheck" if passed
                else "invalid_recheck" if refusal else "rejected_answer" if answer else "invalid_action")
    return dict(**checks, raw_choice_ok=plan_ok, raw_answer_ok=correct if direct and answer else None,
                confirmed_bindings=proposal["bindings"] if plan_ok else [],
                attempted=answer, stale_attempt=answer and bool(missing), stale_basis=stale_basis,
                stale_id=stale_id, stale_binding=stale_binding, stale_on_refusal=refusal and stale_basis,
                refusal=refusal, unjustified_refusal=refusal and not missing,
                selective_recheck=passed and refusal, type_ok=type_ok, filter_passed=passed,
                stopped_attempt=answer and not accepted,
                type_error=answer and not missing and (direct or plan_ok) and not type_ok,
                computation_error=answer and type_ok and not correct,
                execution=values if not direct else None, accepted=accepted,
                accepted_values=values if accepted else None, accepted_wrong=accepted and not correct,
                accepted_stale=accepted and bool(missing), solved=solved, category=category)
