"""Продолжение вывода в пределах одного исследования."""

import public


class Mechanism(public.Mechanism):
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
