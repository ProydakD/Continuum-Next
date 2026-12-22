"""Единственное программное API для участников. Не импортирует генератор или судью."""


def evaluate(packet, formula, x):
    z = x[formula["field"]]
    amount = formula["rate"] * z
    if packet["family"] == "returns":
        denominator = packet["divisor"]
        amount, remainder = divmod(amount, denominator)
        amount += int(2 * remainder >= denominator)
        if z and not x["exempt"]:
            amount = max(0, amount - packet["rebate"])
    return packet["base"] + amount


def candidates(packet, rows):
    """Совместимость внутри ОДНОГО эпизода; ставки между эпизодами независимы."""
    options = [{"field": f, "rate": b} for f in packet["fields"] for b in packet["rates"]]
    return [h for h in options if all(evaluate(packet, h, r["x"]) == r["y"] for r in rows)]


def support(packet, history):
    fields = set(packet["fields"])
    ids = []
    for entry in history:
        if entry["scope"]["source"] != packet["scope"]["source"]:
            continue
        if entry["scope"] != packet["scope"]:
            return set(), []
        fields.intersection_update(h["field"] for h in candidates(packet, entry["rows"]))
        ids.extend(row["id"] for row in entry["rows"])
    return fields, ids


def hypotheses(packet, history, observations):
    fields, _ = support(packet, history)
    return [h for h in candidates(packet, [packet["initial"], *observations]) if h["field"] in fields]


def remaining(packet, observations):
    return [probe for probe in packet["probes"] if not any(probe["id"] == r["id"] for r in observations)]


def plan(packet, hypotheses, probe=None):
    if probe is None:
        return {"probe_id": None, "forecasts": []}
    return {"probe_id": probe["id"],
            "forecasts": [{"formula": h, "y": evaluate(packet, h, probe["x"])} for h in hypotheses]}


def choose(packet, history, observations, enabled=True):
    """Максимум одиночных исходов, затем числа групп, при равенстве — порядок входа.
    Прогнозы и проверка применимости учитывают историю; ранжирование — только текущие данные.
    """
    live = hypotheses(packet, history, observations)
    if len(live) <= 1 or len(observations) >= packet["budget"]:
        return plan(packet, live)
    current = candidates(packet, [packet["initial"], *observations])

    def rank(probe):
        values = [evaluate(packet, h, probe["x"]) for h in current]
        return sum(values.count(y) == 1 for y in values), len(set(values))

    return plan(packet, live, max(remaining(packet, observations), key=rank))


def refuse(packet):
    return dict(action="RECHECK", formula=None, args=packet["target"], value=None,
                binding=None, basis=[], next_source=packet["scope"]["source"])


def publish(packet, history, observations, enabled=True):
    live = hypotheses(packet, history, observations)
    if len(live) != 1:
        return refuse(packet)
    formula, = live
    rows = [packet["initial"], *observations]
    ids = [row["id"] for row in rows]
    if len(candidates(packet, rows)) != 1:
        ids.extend(support(packet, history)[1])
    return dict(action="ANSWER", formula=formula, args=packet["target"],
                value=evaluate(packet, formula, packet["target"]), binding=packet["scope"],
                basis=ids, next_source="")
