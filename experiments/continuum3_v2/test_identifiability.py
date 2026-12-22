"""Открытый контрпример к двум альтернативным объяснениям V2, вне конкурсных миров."""
from collections import Counter
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import contest, cycle, public, worlds
from .executor import Participant
from .journal import Journal
from .protocol import encode, require

# У двух опытов совпадает всё до выбора за исключением начальных y.
# Смена y меняет необходимую пробу. Калибровка различает обе оставшиеся формулы.
CASES = {
    "rounding": ([(108, 135, False, False), (175, 175, True, False),
                  (108, 135, True, False), (108, 135, False, True), (302, 402, True, True)],
                 [("voucher", "floor"), ("exact", "floor")]),
    "picking": ([(5, 5, False, True), (5, 5, True, True),
                 (3, 4, False, False), (21, 19, False, True), (5, 25, False, True)],
                [("fragile", "three"), ("fragile", "five")]),
}


def fixture(domain, field, variant):
    points, conditions = CASES[domain]
    fields, flags, _ = public.DOMAINS[domain]
    scope = dict(source="field", version="v1", environment="open")
    x = [dict(zip(fields + flags, values, strict=True)) for values in points]
    flag, op = conditions[variant]
    truth = dict(domain=domain, field=field, exception=flag, op=op)

    def observation(i):
        return dict(**scope, x=x[i], id=f"o{i}", y=worlds._signal(truth, x[i]))

    lab = dict(**scope, domain=domain, initial=[observation(0), observation(1)],
               probes=[dict(id=f"p{i}", x=x[i]) for i in (2, 3)], calibration=x[4])
    readings = {"p2": observation(2), "p3": observation(3), "calibration": observation(4)}
    world = {"_sensors": {"v1": dict(scope=scope, readings=readings, spec=truth)}}
    return lab, world


def contrast():
    records = []
    for domain in CASES:
        inputs, required = set(), Counter()
        for field, variant in product(public.DOMAINS[domain][0], (0, 1)):
            lab, world = fixture(domain, field, variant)
            inputs.add(encode(dict(lab, initial=[dict(r, y=None) for r in lab["initial"]])))
            hypotheses = public.candidates(lab, lab["initial"])
            require(len(hypotheses) == 2, "wrong initial ambiguity")

            def separates(x):
                return len({public.evaluate(h, x) for h in hypotheses}) == 2

            target, = [p["id"] for p in lab["probes"] if separates(p["x"])]
            require(separates(lab["calibration"]), "non-informative independent check")
            required[target] += 1
            for name in ("base", "m31", "m91"):
                with TemporaryDirectory() as work, Participant(contest.source(name)) as actor:
                    db = Journal(Path(work) / "experiment.sqlite3")
                    attempt = cycle.acquire(world, lab, db, actor.session(), [], [])
                    history, rules = db.read([lab])
                chosen = attempt["commit"]["plan"]["probe_id"]
                require(history == attempt["rows"] and bool(rules) == (chosen == target), "wrong admission")
                records.append(dict(name=name, lab=lab, target=target, choice=chosen, observations=history[2:],
                                    proposal=attempt["forecast"], outcome=attempt["outcome"], rules=rules))
        require(len(inputs) == 1 and sorted(required.values()) == [2, 2], "shortcut in fixture")
    return records


class Identifiability(unittest.TestCase):
    def test_same_x_opposite_decision_and_distinguishing_calibration(self):
        rows = contrast()
        accepted = Counter(r["name"] for r in rows if r["outcome"] == "verified")
        self.assertEqual(len(rows), 24)
        self.assertEqual(accepted, {"base": 4, "m31": 8, "m91": 8})
