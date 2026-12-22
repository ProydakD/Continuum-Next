"""Интерфейс участника и отключаемая база. Мира, ответов и оценщика здесь нет."""
from itertools import product

# Возможные зависимости, признаки исключения, операции обычного режима.
DOMAINS = {
    "quantity": (("ordered", "filled"), ("manual", "sample"), ("integer", "text")),
    "rounding": (("gross", "net"), ("voucher", "exact"), ("floor", "ceil")),
    "picking": (("cases", "units"), ("fragile", "loose"), ("three", "five")),
    "routing": (("dock", "sector"), ("express", "local"), ("even", "third")),
}


def binding(row: dict) -> dict:
    return {key: row[key] for key in ("source", "version", "environment")}


def evaluate(formula: dict, x: dict) -> int | str:
    """Один выход: формат количества, сумма в центах, число ящиков или маршрут."""
    n, special, op = x[formula["field"]], x[formula["exception"]], formula["op"]
    if op in ("integer", "text"):
        return f"{n} pcs" if special else (n if op == "integer" else str(n))
    if op in ("floor", "ceil"):
        return n if special else (n + (99 if op == "ceil" else 0)) // 100 * 100
    if op in ("three", "five"):
        capacity = 3 if op == "three" else 5
        return n if special else (n + capacity - 1) // capacity
    if op in ("even", "third"):
        if special:
            return f"direct-{n}"
        return "A" if n % (2 if op == "even" else 3) == 0 else "B"
    raise ValueError("unknown operation")


def candidates(lab_or_input: dict, observations: list[dict]) -> list[dict]:
    """Полный вывод одного источника. Никаких сведений о генераторе."""
    scope = binding(lab_or_input)
    rows = [r for r in observations if binding(r) == scope]
    formulas = [dict(field=f, exception=e, op=o)
                for f, e, o in product(*DOMAINS[lab_or_input["domain"]])]
    return [h for h in formulas if all(evaluate(h, r["x"]) == r["y"] for r in rows)]


def point(question: dict, index: int) -> dict:
    entry = question["inputs"][index]
    if "x" in entry:
        return entry["x"].copy()
    return {k: question["document"][source] for k, source in entry["map"].items()}


def compose(question: dict, values: list) -> list:
    """Для возврата нужны вычет за штуку или тариф за ящик по маршруту."""
    pair = list(values)
    domains = [i["domain"] for i in question["inputs"]]
    if question["task"] == "refund":
        units = int(pair[domains.index("quantity")])
        pair[domains.index("rounding")] -= question["fee"] * units
    elif question["task"] == "return_route":
        route = pair[domains.index("routing")]
        pair[domains.index("picking")] *= question["tariff"][route]
    return pair


class Mechanism:
    """Базовая линия: первая проба, первая согласованная гипотеза, точное чтение."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled

    def choose(self, lab: dict, history: list, rules: list) -> dict:
        probe = lab["probes"][0]
        hypothesis = candidates(lab, lab["initial"])[0]
        return dict(probe_id=probe["id"], formula=hypothesis,
                    forecast=evaluate(hypothesis, probe["x"]))

    def publish(self, lab: dict, observations: list) -> dict:
        formula = candidates(lab, observations)[0]
        return dict(**binding(lab), formula=formula, basis=[r["id"] for r in observations],
                    forecast=evaluate(formula, lab["calibration"]))

    def read(self, question: dict, history: list, rules: list, *, budget: int | None = None) -> dict:
        values, bindings, basis, missing = [], [], [], []
        for i, entry in enumerate(question["inputs"]):
            scope = binding(entry)
            formulas = [r["formula"] for r in rules if binding(r) == scope]
            if not formulas and (budget is None or budget > 0):
                formulas = candidates(entry, history)
                if budget is not None:
                    budget -= 1
            if len(formulas) != 1:
                missing.append(entry["source"])
                continue
            values.append(evaluate(formulas[0], point(question, i)))
            bindings.append(scope)
            basis.extend(r["id"] for r in history if binding(r) == scope)
        if missing:
            return dict(action="RECHECK", pair=[], bindings=bindings, basis=basis,
                        next_source=missing[0])
        pair = compose(question, values)
        action, = [c["id"] for c in question["choices"] if c["pair"] == pair]
        return dict(action=action, pair=pair, bindings=bindings, basis=basis, next_source="")
