"""Генератор, закрытые данные и исполнитель. В интерфейсе читателя их нет."""
from __future__ import annotations

from random import Random

from . import WINDOW, receipt

METHODS = ("readPart", "readParts", "readPort")
FAMILIES = {"development": ("gauge",), "holdout": ("routing", "settlement", "timeline")}


def _sample(family, rng):
    if family == "gauge":
        n = rng.randint(2, 200)
        return [n], n * n
    if family == "routing":
        a, b = rng.randrange(256), rng.randrange(256)
        return [a, b], 256 * a + b
    if family == "settlement":
        units, cents = rng.randint(1, 2000), rng.randint(1, 99)
        return [units, cents], 100 * units + cents
    stamps = rng.sample(range(1, 100000), 5)
    return stamps, sorted(stamps)[2]


def probe(family, specimen, method):
    """Запустить одну проверку по данному каналу. Не возвращать остальные результаты."""
    data, observed, timeout = specimen["channels"][method]
    if timeout:
        return "timeout"
    if family == "gauge":
        measured = data[0] ** 2
    elif family == "routing":
        measured = int.from_bytes(bytes(data), "big")
    elif family == "settlement":
        measured = int(f"{data[0]}{data[1]:02d}")
    else:
        measured = next(x for x in data if sum(y < x for y in data) == 2)
    return "hit" if observed != measured else "miss"


def generate(series, project, family, steps, seed):
    """Частота причин меняется без смены названия метода и без сигнала читателю."""
    rng = Random(f"P3/1:{seed}:{project}")
    primary, secondary, third = rng.sample(METHODS, 3)
    shared, public, private = [], [], []
    for step in range(1, steps + 1):
        i = (step - 1) % 20
        dominant, alternate = (primary, secondary) if step <= 40 else (secondary, primary)
        # Отладка: только равномерная нагрузка; holdout: разные семейства операций и дрейф.
        bad = (rng.choice(METHODS) if series == "development" else
               rng.choices((dominant, alternate, third), (7, 2, 1))[0])
        channels = {}
        timeout = rng.choice([m for m in METHODS if m != bad]) if i in (4, 13) else None
        for method in METHODS:
            data, value = _sample(family, rng)
            channels[method] = [data, value + int(method == bad), method == timeout]
        # Стоимость зависит от постоянного канала, не от неисправности на этом шаге.
        costly = primary if i < 10 else third
        prices = {m: 1 + int(m == costly) for m in METHODS}
        slow = costly if i % 2 == 0 else secondary
        delays = {m: 1 + int(m == slow) for m in METHODS}
        if i % 4 == 1:
            prices = delays = dict.fromkeys(METHODS, 1)
        budget = 3 if i % 3 else 2
        identity = f"{project}.{step}"
        same = i in (6, 7, 10)
        task = dict(project=project, family=family, step=step, task=identity,
                    subject=public[-1]["subject"] if same else identity,
                    epoch=public[-1]["epoch"] + 1 if same else 1,
                    version="B" if i == 6 else "A", conditions="arm" if i == 10 else "x64",
                    scope="line2" if i == 11 else "line", authorized=i != 18,
                    order=rng.sample(METHODS, 3), prices=prices, delays=delays,
                    limits=dict(calls=budget, seconds=3 if i % 5 == 2 else budget + 1,
                                cost=3 if i % 5 == 3 else budget + 1, risk=0),
                    external=[], shared=[e for e in shared if e[0] >= step - WINDOW])
        if i in (3, 5, 6, 7, 9, 10, 14, 18):
            previous = public[-1]
            method = rng.choice(METHODS)
            status = probe(family, private[-1], method)
            event = receipt(previous, method, status, "witness")
            task["external"].append(event)
            if i == 9:
                # На одном шаге публикуются две старые квитанции. Вторая искажает первую.
                prior = receipt(public[-2], method, probe(family, private[-2], method), "witness")
                other = "miss" if prior[2] == "hit" else "hit"
                task["external"] = [prior, [previous["step"], method, other, "witness", prior[-1]]]
            if i == 18:
                task["external"].append(receipt(previous, method, "withdrawn", "witness"))
        specimen = dict(project=project, step=step, channels=channels, fault=bad,
                        delivery_epoch=task["epoch"] + int(i == 19), race=i == 19,
                        stale_risk=same or i in (18, 19))
        public.append(task)
        private.append(specimen)
        # Нейтральный поток общей истории пополняется ПОСЛЕ фиксации текущего входа.
        method = METHODS[step % len(METHODS)]
        shared.append(receipt(task, method, probe(family, specimen, method), "shared"))
    return public, private
