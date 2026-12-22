"""P2: проверка одного свидетельства и прямая проба по доказанному полю."""

import public


def _matches_field(packet, field, rows):
    for rate in packet["rates"]:
        formula = {"field": field, "rate": rate}
        if all(public.evaluate(packet, formula, row["x"]) == row["y"] for row in rows):
            return True
    return False


def _compact_support(packet, history):
    fields = set(packet["fields"])
    witness = []
    for entry in history:
        if entry["scope"]["source"] != packet["scope"]["source"]:
            continue
        if entry["scope"] != packet["scope"]:
            return set(), []

        rows = entry["rows"]
        if len(fields) == 1:
            # Пересечение не расширится, но новая пара может его обнулить.
            field, = fields
            if not _matches_field(packet, field, rows):
                return set(), []
        else:
            fields = {h["field"] for h in public.candidates(packet, rows)}
            if not fields:
                return set(), []
            if len(fields) == 1:
                # При двух полях первая исключающая пара сама достаточна.
                witness = [row["id"] for row in rows]
    return fields, witness


def _assess(packet, history, observations, compact):
    support = _compact_support if compact else public.support
    fields, witness = support(packet, history)
    current = public.candidates(packet, [packet["initial"], *observations])
    live = [h for h in current if h["field"] in fields]
    return current, live, witness


def _choose(packet, history, observations, compact):
    current, live, _ = _assess(packet, history, observations, compact)
    if len(live) <= 1 or len(observations) >= packet["budget"]:
        return public.plan(packet, live)

    probes = public.remaining(packet, observations)
    field = live[0]["field"]
    if all(h["field"] == field for h in live):
        for probe in probes:
            if probe["x"][field]:
                plan = public.plan(packet, live, probe)
                if len({f["y"] for f in plan["forecasts"]}) == len(live):
                    return plan

    # Без доказанного поля сохраняем критерий и разрешение ничьих public.choose.
    def rank(probe):
        values = [public.evaluate(packet, h, probe["x"]) for h in current]
        return sum(values.count(y) == 1 for y in values), len(set(values))

    return public.plan(packet, live, max(probes, key=rank))


def _publish(packet, history, observations, compact):
    current, live, witness = _assess(packet, history, observations, compact)
    if len(live) != 1:
        return public.refuse(packet)

    formula, = live
    basis = [packet["initial"]["id"], *(row["id"] for row in observations)]
    if len(current) != 1:
        basis.extend(witness)
    return dict(action="ANSWER", formula=formula, args=packet["target"],
                value=public.evaluate(packet, formula, packet["target"]),
                binding=packet["scope"], basis=list(dict.fromkeys(basis)), next_source="")


def choose(packet, history, observations, enabled=True):
    if not enabled:
        return public.choose(packet, history, observations)
    return _choose(packet, history, observations, compact=True)


def publish(packet, history, observations, enabled=True):
    if not enabled:
        return public.publish(packet, history, observations)
    return _publish(packet, history, observations, compact=True)
