"""Перенос предпочтений между версиями только для прогноза пробы."""
import public


def _previous_version(lab, record):
    return (record["source"] == lab["source"]
            and record["environment"] == lab["environment"]
            and record["version"] != lab["version"])


def _preferences(lab, history, rules):
    fields, flags, _ = public.DOMAINS[lab["domain"]]
    confirmed = [r for r in rules if _previous_version(lab, r)
                 and r["formula"]["field"] in fields]
    formulas = [r["formula"] for r in confirmed]
    known = {r["version"] for r in confirmed}

    # Если прежнее правило отозвано, восстанавливаем только однозначную
    # гипотезу по измерениям одной версии. В basis она никогда не попадает.
    by_version = {}
    for row in history:
        if (_previous_version(lab, row) and row["version"] not in known
                and all(k in row["x"] for k in fields + flags)):
            by_version.setdefault(row["version"], []).append(row)
    for rows in by_version.values():
        scope = dict(public.binding(rows[0]), domain=lab["domain"])
        previous = public.candidates(scope, rows)
        if len(previous) == 1:
            formulas.append(previous[0])

    preferred = {}
    for key in ("field", "exception", "op"):
        values = {f[key] for f in formulas}
        if len(values) == 1:
            preferred[key] = values.pop()
    return preferred


class Mechanism(public.Mechanism):
    """Публикация и чтение наследуются без переноса старых оснований."""

    def choose(self, lab: dict, history: list, rules: list) -> dict:
        if not self.enabled:
            return super().choose(lab, history, rules)

        candidates = public.candidates(lab, lab["initial"])
        preferred = _preferences(lab, history, rules)

        def score(formula):
            return sum(formula[key] == value for key, value in preferred.items())

        hypothesis = max(candidates, key=score)
        probe = lab["probes"][0]
        return dict(probe_id=probe["id"], formula=hypothesis,
                    forecast=public.evaluate(hypothesis, probe["x"]))
