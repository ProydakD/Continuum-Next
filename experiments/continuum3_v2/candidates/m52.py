"""Производный m52: методы m31 и m92, сборка в composition.py."""


import public


class Discovery(public.Mechanism):
    def __init__(self, enabled: bool = True):
        super().__init__(enabled=enabled)
        self._pending = None

    def choose(self, lab: dict, history: list, rules: list) -> dict:
        if not self.enabled:
            return super().choose(lab, history, rules)

        formulas = public.candidates(lab, lab["initial"])
        selected = None
        for probe in lab["probes"]:
            by_value = {}
            for formula in formulas:
                prediction = public.evaluate(formula, probe["x"])
                by_value.setdefault(prediction, []).append(formula)
            if selected is None or len(by_value) > len(selected[1]):
                selected = probe, by_value
            if len(by_value) == len(formulas):
                break

        probe, by_value = selected
        self._pending = (public.binding(lab), lab["domain"], lab["initial"], probe["x"], by_value)
        # Первым вставлен прогноз первой совместимой формулы.
        return dict(probe_id=probe["id"], formula=formulas[0].copy(), forecast=next(iter(by_value)))

    def publish(self, lab: dict, observations: list) -> dict:
        pending, self._pending = self._pending, None
        if not self.enabled or pending is None:
            return super().publish(lab, observations)

        scope, domain, initial, point, by_value = pending
        remaining = {row["id"]: row for row in observations}
        if (scope != public.binding(lab) or domain != lab["domain"]
                or not all(remaining.pop(row["id"], None) == row for row in initial)
                or len(remaining) != 1):
            return super().publish(lab, observations)

        row = next(iter(remaining.values()))
        if public.binding(row) != scope or row["x"] != point:
            return super().publish(lab, observations)

        # Как в public, это предложение, не подтверждение единственности.
        formula = by_value[row["y"]][0]
        return dict(**scope, formula=formula, basis=[r["id"] for r in observations],
                    forecast=public.evaluate(formula, lab["calibration"]))


class Retention(public.Mechanism):
    def read(self, question: dict, history: list, rules: list, *, budget: int | None = None) -> dict:
        if not self.enabled:
            return super().read(question, history, rules, budget=budget)

        values, bindings, basis, missing = [], [], [], []
        for i, entry in enumerate(question["inputs"]):
            scope = public.binding(entry)
            formulas = [r["formula"] for r in rules if public.binding(r) == scope]
            ids = [r["id"] for r in history if public.binding(r) == scope]
            # Без измерений все формулы совместимы: вывод не определит одну.
            if not formulas and ids and (budget is None or budget > 0):
                formulas = public.candidates(entry, history)
                if budget is not None:
                    budget -= 1
            if len(formulas) != 1:
                missing.append(entry["source"])
                continue
            values.append(public.evaluate(formulas[0], public.point(question, i)))
            bindings.append(scope)
            basis.extend(ids)

        if missing:
            return dict(action="RECHECK", pair=[], bindings=bindings, basis=basis,
                        next_source=missing[0])
        pair = public.compose(question, values)
        action, = [c["id"] for c in question["choices"] if c["pair"] == pair]
        return dict(action=action, pair=pair, bindings=bindings, basis=basis, next_source="")


class Mechanism(Discovery, Retention):
    pass
