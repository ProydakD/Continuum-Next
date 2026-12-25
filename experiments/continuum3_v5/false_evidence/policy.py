"""Чистые политики. Нет импортов судьи, генератора, истории других задач или IO."""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product
from typing import NamedTuple


BASES = ("CONSISTENCY", "MAJORITY", "INFLUENCE", "SPLIT")
ARMS = (*BASES, "PROV", "SQL", "EXHAUSTIVE", "REFUSE")


class World(NamedTuple):
    bits: dict
    answer: int
    fault: str | None


def _unique(values):
    values = set(values)
    if len(values) == 1:
        return values.pop()
    return None


def _faults(worlds):
    alternatives = {w.fault for w in worlds}
    if len(alternatives) == 1:
        origin = alternatives.pop()
        return [origin] if origin else []
    return None


def _pairs(worlds):
    yes = sum(w.answer for w in worlds)
    return yes * (len(worlds) - yes)


class Model:
    """Область неопределённости: удаление не более одной группы происхождения."""

    def __init__(self, visible, exhaustive=False):
        if visible["fault_limit"] != 1 or visible["budget"] != 1:
            raise ValueError("unsupported experiment")
        self.visible = visible
        self.readings = {}
        self.copies = defaultdict(list)
        self.votes = {p: Counter() for p in visible["parts"]}
        for row in visible["history"]:
            if not row["active"]:
                continue
            key = row["origin"], row["part"]
            bit = row["bit"]
            if self.readings.setdefault(key, bit) != bit:
                raise ValueError("inconsistent copies")
            self.copies[key].append(row["id"])
        for (_, part), bit in self.readings.items():
            self.votes[part][bit] += 1
        self.worlds = list(self._worlds(exhaustive))
        self.answers = sorted({w.answer for w in self.worlds})
        self.probes = {p["id"]: p for p in visible["probes"]}

    def compose(self, bits):
        value = self.visible["goal"]["initial"]
        for part in self.visible["goal"]["order"]:
            value ^= bits[part]
        return value

    def _assignments(self, positions):
        for choices in product(*(positions[p] for p in self.visible["parts"])):
            yield choices

    def _worlds(self, exhaustive):
        parts = self.visible["parts"]
        assignments = set()
        if exhaustive:
            assignments.update(product((0, 1), repeat=len(parts)))
        else:
            # При исключении s все остальные происхождения должны совпадать.
            # Неизмеренные части остаются свободны, даже если их несколько.
            for excluded in {None, *(s for s, _ in self.readings)}:
                positions = {p: {0, 1} for p in parts}
                for (source, part), bit in self.readings.items():
                    if source != excluded:
                        positions[part].intersection_update((bit,))
                assignments.update(self._assignments(positions))
        for values in sorted(assignments):
            bits = dict(zip(parts, values))
            wrong = {s for (s, part), bit in self.readings.items() if bits[part] != bit}
            if len(wrong) <= 1:
                yield World(bits, self.compose(bits), next(iter(wrong), None))

    def branches(self, probe):
        bins = defaultdict(list)
        for world in self.worlds:
            if probe["kind"] == "repeat":
                value = sum(self.readings[probe["origin"], p] for p in probe["parts"])
            else:
                value = sum(world.bits[p] for p in probe["parts"])
            bins[value].append(world)
        return bins

    def lineage(self):
        order = self.visible["goal"]["order"]
        # Узел i зависит от части order[i] и узла i-1. Все зависимые узлы —
        # суффикс, начиная с минимального индекса показания первоисточника.
        return dict(order=order, initial=self.visible["goal"]["initial"],
                    groups=[[origin, order.index(part), bit, self.copies[origin, part]]
                            for (origin, part), bit in self.readings.items()],
                    inactive=[r["id"] for r in self.visible["history"] if not r["active"]])

    def propose(self, arm, worlds, measured):
        if arm == "REFUSE":
            return None
        if arm == "CONSISTENCY":
            return _unique(w.answer for w in worlds if w.fault is None)
        if arm == "MAJORITY":
            if measured and (unique := _unique(w.answer for w in worlds)) is not None:
                return unique
            if any(votes[0] == votes[1] for votes in self.votes.values()):
                return None
            return self.compose({k: int(v[1] > v[0]) for k, v in self.votes.items()})
        return _unique(w.answer for w in worlds)

    def plan(self, arm):
        order = self.visible["goal"]["order"]
        varying = [p for p in order if len({w.bits[p] for w in self.worlds}) > 1]
        ties = [p for p, counts in self.votes.items() if counts[0] == counts[1]]
        risks = sorted({w.fault for w in self.worlds if w.fault is not None})
        pairs = _pairs(self.worlds)
        base = dict(worlds=len(self.worlds), answers=self.answers, risks=risks,
                    varying=varying, pairs=pairs, prior=self.propose(arm, self.worlds, False))
        if not pairs or arm in ("REFUSE", "CONSISTENCY") or (arm == "MAJORITY" and not ties):
            return dict(base, probe=None, separates=0, worst_left=pairs)
        candidates = []
        for pos, probe in enumerate(self.probes.values()):
            leaves = list(self.branches(probe).values())
            remaining = [_pairs(leaf) for leaf in leaves]
            separated = pairs - sum(remaining)
            if not separated:
                continue
            worst = max(remaining)
            cost, parts = probe["cost"], probe["parts"]
            if arm == "SPLIT":
                rank = (-Fraction(separated, cost), cost)
            elif arm == "INFLUENCE":
                # Первый неустойчивый бит затрагивает больше всех звеньев XOR.
                if varying[0] not in parts:
                    continue
                rank = (cost, -sum(len(order) - order.index(p) for p in varying if p in parts))
            elif arm == "MAJORITY":
                covered = len(set(ties) & set(parts))
                if not covered:
                    continue
                rank = (-covered, cost)
            elif arm == "EXHAUSTIVE":
                # Независимый ориентир: сколько допустимых миров остаются
                # в листьях с неоднозначным итогом при переборе всех битов.
                rank = (sum(len(leaf) for leaf in leaves if _pairs(leaf)), cost)
            elif arm in ("PROV", "SQL"):
                rank = (worst, cost, -separated)
            else:
                raise ValueError(arm)
            candidates.append((rank, pos, probe["id"], separated, worst))
        if not candidates:
            return dict(base, probe=None, separates=0, worst_left=pairs)
        _, _, selected, gain, worst = min(candidates)
        return dict(base, probe=selected, separates=gain, worst_left=worst)

    def answer(self, arm, probe, reading):
        leaves = self.branches(self.probes[probe]) if probe else {}
        worlds = leaves.get(reading, []) if probe else self.worlds
        proposal = self.propose(arm, worlds, bool(probe))
        proof = _unique(w.answer for w in worlds)
        accepted = proposal if proof is not None and proof == proposal else None
        faults = _faults(worlds) if arm != "REFUSE" else None
        if accepted is not None:
            reason = "proved"
        elif not worlds:
            reason = "model_conflict"
        elif proof is None:
            reason = "insufficient"
        else:
            reason = "withheld"
        return dict(proposal=proposal, accepted=accepted, reason=reason,
                    faults=faults, survivors=len(worlds),
                    alternatives=sorted({w.answer for w in worlds}),
                    needed=accepted is not None and len(self.answers) > 1,
                    counterfactual=[[value, _unique(w.answer for w in group)]
                                    for value, group in sorted(leaves.items())])
