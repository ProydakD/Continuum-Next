"""Не расходовать повторный вывод на привязку без измерений."""

import public


class Mechanism(public.Mechanism):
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
