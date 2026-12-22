"""P1: после переноса поля разделяем оставшиеся формулы одним измерением."""

import public


def choose(packet, history, observations, enabled=True):
    if not enabled or not history or len(observations) >= packet["budget"]:
        return public.choose(packet, history, observations, enabled)

    live = public.hypotheses(packet, history, observations)
    if len(live) <= 1:
        return public.plan(packet, live)

    current = public.candidates(packet, [packet["initial"], *observations])
    if len(live) < len(current):
        separating = [
            probe for probe in public.remaining(packet, observations)
            if len({public.evaluate(packet, h, probe["x"]) for h in live}) == len(live)
        ]
        if len(separating) == 1:
            return public.plan(packet, live, separating[0])

    return public.choose(packet, history, observations, enabled)


def publish(packet, history, observations, enabled=True):
    return public.publish(packet, history, observations, enabled)
