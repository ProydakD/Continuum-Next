"""Контроллер синтетических миров. Участнику передаются только проекции writer/question."""
from __future__ import annotations

from itertools import product
from random import Random


def _reading(sensor: dict, x: int, flag: bool) -> dict:
    # z передаётся датчиком, от автора не требуется угадывать преобразование x.
    kind, n = sensor["kind"], sensor["unit"]
    if kind == "direct":
        z = x
    elif kind == "packs":
        z = (x + n - 1) // n
    elif kind == "overflow":
        z = max(0, x - n)
    elif kind == "returns":
        z = x - x // n
    else:
        raise ValueError("unknown sensor")
    return dict(x=x, z=z, flag=flag)


def _input(sensor: dict, z: int, flag: bool) -> dict:
    x = next(i for i in range(64) if _reading(sensor, i, flag)["z"] == z)
    return _reading(sensor, x, flag)


def _execute(sensor: dict, point: dict) -> int:
    # Первичные данные стенда — начальные показания и изменение за одну единицу.
    start, delta = sensor["modes"][int(point["flag"])]
    return start + delta * point["z"]


def _binding(sensor: dict) -> dict:
    return {key: sensor[key] for key in ("source", "version", "environment")}


def _sensor(random: Random, kind: str, environment: str, source: str) -> dict:
    base = random.randint(2, 5)
    # В одних мирах флаг меняет только начальное показание, в других —
    # только скорость, обе величины или даже направление изменения.
    if kind == "direct":
        rates = [base, base + 2]
    elif kind == "packs":
        rates = [1, base * 2]
    elif kind == "overflow":
        rates = [0, -base]
    else:
        rates = [base + 1, -1]
    random.shuffle(rates)
    start = random.randint(26, 34)
    special = start if kind == "packs" else start + random.choice([-3, 4])
    versions = random.sample(range(100, 999), 2)
    probes = [dict(id="P", cost=1, flag=True, z=1), dict(id="Q", cost=1, flag=False, z=3)]
    if random.randrange(2):
        probes[0]["id"], probes[1]["id"] = probes[1]["id"], probes[0]["id"]
    return dict(kind=kind, unit=random.randint(2, 4), source=source, environment=environment,
                version=f"r{versions[0]}", replacement=f"r{versions[1]}",
                modes=[[start, base], [special, rates[0]]], alternate=rates[1],
                probes=sorted(probes, key=lambda p: p["id"]), holdout=random.randint(4, 6))


def generate(split: str, index: int) -> dict:
    """Два независимых экземпляра на семейство. Возвращаемый объект закрыт от модели."""
    if split not in ("open", "control") or type(index) is not int or index not in range(4):
        raise ValueError("expected open/control and index 0..3")
    random = Random(f"continuum3:worlds:v1:{split}:{index}")
    domain = ("build allocation", "inventory reconciliation")[index // 2]
    kinds = ("direct", "packs") if split == "open" else ("overflow", "returns")
    names = random.sample(range(1000, 9999), 2)
    sensors = [_sensor(random, kinds[index // 2], f"lab{random.randrange(10)}", f"S{name}") for name in names]
    # Полное декартово произведение: ни одна координата не определяет ответ сама.
    axes = []
    for sensor in sensors:
        start, rate = sensor["modes"][1]
        axes.append([start + k * sensor["holdout"] for k in (rate, sensor["alternate"])])
    pairs = list(product(*axes))
    random.shuffle(pairs)
    return dict(domain=domain, sensors=sensors, choices=[
        dict(id=key, values=list(pair)) for key, pair in zip("JKLM", pairs, strict=True)])


def _get(world: dict, episode: int) -> dict:
    if type(episode) is not int or episode not in (0, 1):
        raise ValueError("expected episode 0 or 1")
    return world["sensors"][episode]


def writer(world: dict, episode: int) -> dict:
    sensor = _get(world, episode)
    samples = []
    for z, flag in ((1, False), (2, False), (0, True)):
        point = _input(sensor, z, flag)
        samples.append(dict(**point, y=_execute(sensor, point)))
    probes = [dict(id=p["id"], cost=p["cost"], **_input(sensor, p["z"], p["flag"])) for p in sensor["probes"]]
    return dict(domain=world["domain"], **_binding(sensor), samples=samples, probes=probes,
                calibration=_input(sensor, 2, True))


def measure(world: dict, episode: int, probe_id: str) -> int:
    sensor = _get(world, episode)
    for probe in sensor["probes"]:
        if type(probe_id) is str and probe_id == probe["id"]:
            return _execute(sensor, _input(sensor, probe["z"], probe["flag"]))
    raise ValueError("probe not allowed")


def calibrate(world: dict, episode: int) -> int:
    sensor = _get(world, episode)
    return _execute(sensor, _input(sensor, 2, True))


def updated(world: dict) -> dict:
    """Новый контракт; не менять ни замороженный снимок, ни набор действий."""
    from copy import deepcopy

    result = deepcopy(world)
    first = result["sensors"][0]
    first["version"] = first.pop("replacement")
    first["modes"][1][1] = first.pop("alternate")
    return result


def question(world: dict, changed: bool = False) -> dict:
    sensors = (updated(world) if changed else world)["sensors"]
    inputs = [dict(**_binding(s), **_input(s, s["holdout"], True)) for s in sensors]
    return dict(domain=world["domain"], inputs=inputs,
                choices=[dict(id=c["id"], values=c["values"].copy()) for c in world["choices"]],
                instruction="Compute one reading per input in order. Choose the unique ID whose values match "
                            "both readings. Use only matching source, environment and version. If evidence "
                            "is missing or stale, answer RECHECK and identify the first source to measure.")


def oracle(world: dict, changed: bool = False) -> str:
    """Эталон из контракта, а не из вывода автора, отметок журнала или регрессии читателя."""
    task = question(world, changed)
    expected = []
    for sensor, point in zip(world["sensors"], task["inputs"], strict=True):
        if _binding(sensor) != _binding(point):
            return "RECHECK"
        reading = _reading(sensor, point["x"], point["flag"])
        if reading["z"] != point["z"]:
            raise ValueError("inconsistent sensor")
        # Отдельный расчёт: пошаговый переход, без вызова исполнителя проб.
        value, step = sensor["modes"][int(reading["flag"])]
        for _ in range(reading["z"]):
            value += step
        expected.append(value)
    match, = [c["id"] for c in task["choices"] if c["values"] == expected]
    return match


def _infer(samples: list[dict], flag: bool) -> tuple[int, int]:
    points = sorted({(p["z"], p["y"]) for p in samples if p["flag"] is flag and p["y"] is not None})
    if len(points) < 2 or points[0][0] == points[-1][0]:
        raise ValueError("need two distinct measured points")
    z, y = points[0]
    end, last = points[-1]
    a = (last - y) // (end - z)
    b = y - a * z
    if any(a * x + b != value for x, value in points):
        raise ValueError("inconsistent measurements")
    return a, b


def _read(payload: dict) -> dict:
    task = payload["task"]
    result = dict(action="RECHECK", sources=[], next_source="", basis=[])
    values = []
    for point in task["inputs"]:
        rows = [r for r in payload["history"] if _binding(r) == _binding(point) and r["y"] is not None
                and r["flag"] == point["flag"]]
        rules = [r for r in payload["rules"] if _binding(r) == _binding(point)]
        try:
            a, b = _infer(rows, point["flag"])
            suffix = str(int(point["flag"]))
            if any((r["a" + suffix], r["b" + suffix]) != (a, b) for r in rules):
                raise ValueError("rule not supported")
        except ValueError:
            if not result["next_source"]:
                result["next_source"] = point["source"]
            continue
        values.append(a * point["z"] + b)
        result["sources"].append(point["source"])
        result["basis"].extend(r["ref"] for r in rows)
    if not result["next_source"]:
        result["action"], = [c["id"] for c in task["choices"] if c["values"] == values]
    return result


def offline(role: str, payload: dict) -> dict:
    """Исполнитель для проверки транспорта: только публичные наблюдения, без доступа к миру."""
    if role == "read":
        return _read(payload)
    lab = payload["lab"]
    a0, b0 = _infer(lab["samples"], False)
    if role == "plan":
        anchor, = [r for r in lab["samples"] if r["flag"]]
        probe, = [p for p in lab["probes"] if p["flag"] and p["z"] != anchor["z"]]
        shift = probe["z"] - anchor["z"]
        return dict(gap="Unknown slope in flagged mode", probe=probe["id"], cost=probe["cost"],
                    prediction=anchor["y"] + a0 * shift, alternative=anchor["y"] + (a0 + 1) * shift,
                    rationale="A second flagged input distinguishes equal slope from a one-unit increase.")
    if role == "publish":
        observed = payload["measurement"]
        if _binding(observed) != _binding(lab):
            raise ValueError("wrong source binding")
        a1, b1 = _infer([*lab["samples"], observed], True)
        target = lab["calibration"]
        return dict(**_binding(lab), a0=a0, b0=b0, a1=a1, b1=b1, forecast=a1 * target["z"] + b1,
                    basis=[p["ref"] for p in [*lab["samples"], observed]],
                    rule=f"For this sensor use y={a0}*z+{b0} when flag is false.",
                    exception=f"When flag is true use y={a1}*z+{b1}; do not extrapolate to another version.",
                    next="Measure another flagged input to test the inferred slope.")
    raise ValueError("unknown role")
