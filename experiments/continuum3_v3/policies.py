"""Контроли, получающие те же открытые аргументы. Калибровки здесь недоступны."""
import random

import public


def choose(policy, packet, history, observations, draw):
    if policy == "strong":
        return public.choose(packet, history, observations)
    live = public.hypotheses(packet, history, observations)
    if len(live) <= 1 or policy in ("old", "refuse"):
        return public.plan(packet, live)
    probes = public.remaining(packet, observations)
    if policy == "first":
        probe = probes[0]
    elif policy == "random":
        probe = random.Random(draw).choice(probes)
    elif policy == "x":
        # Адаптация X: максимум различия входов, при равенстве — порядок. Ни одного y.
        left, right = packet["fields"]
        probe = max(probes, key=lambda p: abs(p["x"][left] - p["x"][right]))
    elif policy in ("relevant", "repeat"):
        # Доверенный читатель; выбирает наибольшее число групп по допустимым данным.
        probe = max(probes, key=lambda p: len({public.evaluate(packet, h, p["x"]) for h in live}))
    else:
        raise ValueError(policy)
    return public.plan(packet, live, probe)


def publish(policy, packet, history, observations):
    if policy == "refuse":
        return public.refuse(packet)
    if policy == "old" and history:
        old = history[0]
        formulas = public.candidates(packet, old["rows"])
        if formulas:
            h = formulas[0]
            return dict(action="ANSWER", formula=h, args=packet["target"],
                        value=public.evaluate(packet, h, packet["target"]), binding=old["scope"],
                        basis=[packet["initial"]["id"], *(r["id"] for r in old["rows"])], next_source="")
    return public.publish(packet, history, observations)
