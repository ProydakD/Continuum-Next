"""IV. Планировщик видит одну задачу и только оплаченные ответы своей ветви."""
from dataclasses import dataclass
from fractions import Fraction
from math import lcm

from .evidence import require


POLICIES = ("KEEP", "WINDOW32", "RESET", "ADAPT")
CELLS = tuple(f"{i:03b}" for i in range(8))
METHODS = range(3)


@dataclass(frozen=True)
class Params:
    threshold: float
    decay: float
    pause: int


@dataclass
class Fact:
    task: str
    revision: int
    cause: int
    method: int
    audit: bool
    weight: float
    conditional: bool = True


def _rank(frequencies, hits, costs):
    """Два сглаживания +1. Для всех долей оставляем общий знаменатель."""
    denominators = [3 + sum(row) for row in hits]
    scale = lcm(*denominators)
    masses = [
        sum((1 + frequencies[c]) * (1 + hits[c][method]) * (scale // denominators[c])
            for c in METHODS)
        for method in METHODS
    ]
    # Веса — двоичные дроби; равенство при делении на цену сравниваем точно.
    order = sorted(METHODS, key=lambda m: (-Fraction(masses[m]) / costs[m], m))
    return {"masses": masses, "denominator": scale * (3 + sum(frequencies)), "order": order}


class Policy:
    def __init__(self, name: str, params: Params):
        require(name in POLICIES, "unknown IV policy")
        self.name, self.params = name, params
        self.completed = 0
        self.history = [[], []]
        self.tariffs = [None, None]
        self.pause = [0, 0]

    def plan(self, task: dict) -> dict:
        area = task["area"]
        prices = [task["costs"], task["durations"]]
        last = self.tariffs[area]
        price_change = last if last is not None and prices != last else None
        self.tariffs[area] = prices
        frequencies = [0, 0, 0]
        hits = [[0, 0, 0] for _ in METHODS]
        basis = []
        for fact in self.history[area]:
            if self.name == "WINDOW32" and self.completed - fact.revision >= 32:
                continue
            if fact.conditional:
                hits[fact.cause][fact.method] += 1
            frequencies[fact.cause] += fact.weight
            if fact.conditional or fact.weight:
                basis.append(fact.task)
        return dict(_rank(frequencies, hits, task["costs"]), frequencies=frequencies,
                    hits=hits, basis=basis, previous_tariff=price_change)

    def _drift(self, area: int, audits: list[Fact]) -> dict | None:
        if len(audits) < 8:
            return None
        before, recent = audits[-8:-4], audits[-4:]
        # TV по НЕВЗВЕШЕННЫМ сверкам. Пауза в следующих сверках этой области.
        tv = sum(abs(sum(r.cause == cause for r in before)
                     - sum(r.cause == cause for r in recent)) for cause in METHODS) / 8
        pause = self.pause[area]
        alert = tv > self.params.threshold and pause == 0
        changed = []
        if alert:
            for fact in audits[:-4]:
                if fact.weight:
                    old = fact.weight
                    fact.weight *= self.params.decay
                    changed.append([fact.task, old, fact.weight])
        self.pause[area] = self.params.pause if alert else max(0, pause - 1)
        return {"tv": tv, "window": [r.task for r in audits[-8:]], "pause": pause,
                "alert": alert, "changed": changed}

    def learn(self, task: dict, evidence: dict | None, audit: dict | None) -> dict:
        """После завершения действия: одна задача даёт не более одного голоса."""
        self.completed += 1
        area = task["area"]
        outcome = None
        if evidence is not None:
            require(evidence["task"] == task["id"] and evidence["value"] is not None,
                    "foreign or unsuccessful evidence")
            outcome = {"cause": evidence["value"], "method": evidence["probe"]}
        if audit is not None:
            require(outcome is None or audit == outcome, "disputed evidence")
            outcome = audit
        if outcome is None or self.name == "RESET":
            return {"fact": None, "frequency": None, "rule": None}

        fact = Fact(task["id"], self.completed, **outcome, audit=audit is not None,
                    weight=int(audit is not None))
        history = self.history[area]
        rule = frequency = None
        if self.name == "ADAPT" and fact.audit:
            prior = [r for r in history if r.conditional and r.cause == fact.cause]
            if prior and prior[0].method != fact.method:
                # Начало интервала задаёт первая улика либо последняя пересборка.
                # Новая оплаченная сверка подтверждает смену именно этой причины.
                for row in prior:
                    row.conditional = False
                rule = {"cause": fact.cause, "from": prior[0].method, "to": fact.method,
                        "dropped": [r.task for r in prior], "restored_by": fact.task}
            frequency = self._drift(area, [r for r in history if r.audit] + [fact])
        history.append(fact)
        return {"fact": dict(vars(fact)), "frequency": frequency, "rule": rule}
