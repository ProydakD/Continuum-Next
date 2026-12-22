"""Контрасты целых проектов. Неполные серии до этого шага не допускаются."""
from __future__ import annotations

from collections import Counter
from math import log, sqrt

from ..codec import require
from .cases import PROJECTS
from .plan import costs


def _contrast(deltas):
    n = len(deltas)
    require(n == PROJECTS, "incomplete paired analysis")
    mean = sum(deltas) / n
    radius = sqrt(2 * log(40) / n)
    return dict(n=n, deltas=deltas, mean=mean, positive=sum(d > 0 for d in deltas),
                negative=sum(d < 0 for d in deltas), tied=deltas.count(0),
                hoeffding95=[max(-1, mean - radius), min(1, mean + radius)])


def summarize(rows):
    groups, pairs = {}, {}
    for row in rows:
        groups.setdefault((row["arm"], row["state"]), []).append(row)
        pairs.setdefault(row["project"], {})[row["state"], row["arm"]] = row["assessment"]
    table, transitions, contrasts = {}, {}, {}
    for (arm, state), group in groups.items():
        scores = [row["assessment"] for row in group]
        counts = {field: sum(s[field] is True for s in scores)
                  for field in scores[0] if field != "raw_answer_ok" and type(scores[0][field]) is bool}
        inputs, outputs = [sum(row["result"][key] for row in group) for key in ("input_tokens", "output_tokens")]
        n = len(group)
        price = costs(inputs, outputs)
        table.setdefault(arm, {})[state] = dict(
            n=n, counts=counts, rates={k: v / n for k, v in counts.items()},
            raw_exact_answers=sum(s["raw_answer_ok"] is True for s in scores) if arm == "R1" else None,
            input_tokens=inputs, output_tokens=outputs, duration_ns=sum(row["duration_ns"] for row in group),
            request_bytes=sum(row["bytes"] for row in group), **price,
            usd_per_slot=price["standard_usd"] / n,
            usd_per_solved=price["standard_usd"] / counts["solved"] if counts["solved"] else None)
    for state in ("valid", "changed"):
        transitions[state] = dict(Counter(
            p[state, "R1"]["category"] + " -> " + p[state, "R2"]["category"] for p in pairs.values()))
        contrasts[state] = {field: _contrast([int(p[state, "R2"][field]) - int(p[state, "R1"][field])
                                              for p in pairs.values()])
                            for field in ("raw_choice_ok", "accepted_wrong", "solved", "selective_recheck",
                                          "stale_attempt", "accepted_stale", "unjustified_refusal")}
    wrong = _contrast([sum(int(p[s, "R2"]["accepted_wrong"]) - int(p[s, "R1"]["accepted_wrong"])
                           for s in ("valid", "changed")) / 2 for p in pairs.values()])
    return dict(primary_wrong_accepted_R2_minus_R1=wrong, by_arm=table, paired_R2_minus_R1=contrasts,
                transitions=transitions, zero_events_upper95_if_independent=1 - 0.05 ** (1 / PROJECTS))
