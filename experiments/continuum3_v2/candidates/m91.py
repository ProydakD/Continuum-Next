"""Выбор пробы, которая чаще других оставляет ровно одну формулу."""
from collections import Counter

import public


class Mechanism(public.Mechanism):
    def choose(self, lab: dict, history: list, rules: list) -> dict:
        if not self.enabled:
            return super().choose(lab=lab, history=history, rules=rules)

        formulas = public.candidates(lab, lab["initial"])
        best_score = (-1, 0)
        for probe in lab["probes"]:
            predictions = [public.evaluate(h, probe["x"]) for h in formulas]
            # Число и строка с его записью — разные ключи счётчика.
            sizes = Counter(predictions).values()
            score = (sum(size == 1 for size in sizes), -max(sizes))
            if score > best_score:
                best_score = score
                plan = dict(probe_id=probe["id"], formula=formulas[0], forecast=predictions[0])
                if score[0] == len(formulas):
                    break
        return plan
