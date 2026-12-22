"""Закрытая сторона стенда: приборы, замеры, новые задания и эталон действий."""
from copy import deepcopy
from itertools import product
from math import ceil
from random import Random

from .public import DOMAINS, binding

FAMILIES = ("orders", "dispatch")
_DOMAINS = {"orders": ["quantity", "rounding"], "dispatch": ["picking", "routing"]}
_RETURN_KEYS = {
    "quantity": ("returned", "restocked", "damaged", "exchange"),
    "rounding": ("credit", "paid", "coupon", "cash"),
    "picking": ("empties", "reusable", "glass", "opened"),
    "routing": ("hub", "station", "priority", "nearby"),
}


def _signal(spec: dict, x: dict) -> int | str:
    """Реальный выход стенда, без вызова вычислителя формул участника."""
    n = x[spec["field"]]
    special = x[spec["exception"]]
    mode = spec["op"]
    if spec["domain"] == "quantity":
        if special:
            return "{} pcs".format(n)
        return str(n) if mode == "text" else n
    if spec["domain"] == "rounding":
        hundreds, remainder = divmod(n, 100)
        if special:
            return n
        if mode == "ceil" and remainder:
            hundreds += 1
        return 100 * hundreds
    if spec["domain"] == "picking":
        return n if special else ceil(n / {"three": 3, "five": 5}[mode])
    if special:
        return "direct-" + str(n)
    return "A" if n % 6 in {"even": {0, 2, 4}, "third": {0, 3}}[mode] else "B"


def _points(rng, spec, axis, anchors):
    """Два начальных входа, две возможные пробы, калибровка и два новых задания."""
    domain = spec["domain"]
    fields, flags, _ = DOMAINS[domain]
    for stage in ("first", "second", "repeat", "contrast", "check", "base", "transfer"):
        k = next(anchors)
        # Не совпадают ни округлённые суммы, ни количества ящиков, ни маршруты.
        if domain == "rounding":
            numbers = [100 * a + rng.randint(1, 99) for a in (k, k + 50)]
        elif domain == "routing":
            numbers = [6 * k + rng.choice((2, 4)), 6 * k + 3]
        else:
            numbers = [k, k + 50]
        rng.shuffle(numbers)
        contrast = stage in ("contrast", "base", "transfer")
        other = rng.choice((False, True))
        if axis == "field":
            if not contrast:
                numbers[1] = numbers[0]
            switches = [stage == "second", False] if stage in ("first", "second") else [other, not other]
        elif axis == "exception":
            same = {"first": True, "second": False}.get(stage, other)
            switches = [same, not same if contrast else same]
        else:
            switches = [not contrast, {"first": True, "second": False}.get(stage, other)]
            if spec["exception"] == flags[1]:
                switches.reverse()
        yield dict(zip(fields + flags, numbers + switches, strict=True))


def _panel(rng, uid, spec, axis, anchors, scope):
    first, second, repeat, contrast, check, base, transfer = _points(rng, spec, axis, anchors)

    def observe(x):
        return dict(**scope, id=uid("m"), x=x, y=_signal(spec, x))

    initial = [observe(first), observe(second)]
    probes = [dict(id=uid("p"), x=x) for x in (repeat, contrast)]
    rng.shuffle(initial)
    rng.shuffle(probes)
    lab = dict(**scope, domain=spec["domain"], initial=initial, probes=probes, calibration=check)
    readings = {p["id"]: observe(p["x"]) for p in probes}
    readings["calibration"] = observe(check)
    return lab, readings, (base, transfer)


def _combine(question, signals):
    """Стоимость возврата зависит от двух показаний, а не только от одного."""
    values = {row["domain"]: y for row, y in zip(question["inputs"], signals, strict=True)}
    if question["task"] == "refund":
        values["rounding"] -= int(values["quantity"]) * question["fee"]
    elif question["task"] == "return_route":
        values["picking"] *= question["tariff"][values["routing"]]
    return [values[row["domain"]] for row in question["inputs"]]


def _question(rng, uid, family, labs, points, alternatives, transfer):
    task = {"orders": "refund", "dispatch": "return_route"}[family] if transfer else family
    question = dict(task=task, inputs=[], choices=[])
    if transfer:
        question["document"] = {}
        if task == "refund":
            question["fee"] = rng.randint(2, 9)
        else:
            question["tariff"] = {"A": 2, "B": 3}
    axes = []
    for lab, inputs, specs in zip(labs, points, alternatives, strict=True):
        x = inputs[int(transfer)]
        domain = lab["domain"]
        entry = dict(**binding(lab), domain=domain)
        if transfer:
            names = list(_RETURN_KEYS[domain])
            if rng.randrange(2):
                names[0], names[1] = names[1], names[0]
            entry["map"] = dict(zip(x, names, strict=True))
            for key, name in entry["map"].items():
                question["document"][name] = x[key]
            if domain == "routing":
                for field in DOMAINS[domain][0]:
                    question["tariff"][f"direct-{x[field]}"] = 5
        else:
            entry["x"] = x
        question["inputs"].append(entry)
        axes.append([_signal(spec, x) for spec in specs])
    pairs = [_combine(question, signals) for signals in product(*axes)]
    rng.shuffle(pairs)
    question["choices"] = [dict(id=uid("a"), pair=pair) for pair in pairs]
    return question


def generate(seed: str | int, family: str, changed_index: int = 0) -> dict:
    """Индекс — позиция в labs и во всех inputs; не влияет на исходный опыт."""
    if family not in FAMILIES or type(changed_index) is not int or changed_index not in (0, 1):
        raise ValueError("invalid family or changed_index")
    rng = Random(f"v2:{family}:{seed!r}")
    ids = iter(rng.sample(range(10000000, 99999999), 64))

    def uid(prefix):
        return f"{prefix}{next(ids)}"

    domains = rng.sample(_DOMAINS[family], 2)
    labs, alternatives, points, sensors = [], [], [], {}
    replacements = []
    for domain in domains:
        options = dict(zip(("field", "exception", "op"), DOMAINS[domain], strict=True))
        spec = dict(domain=domain, **{k: rng.choice(v) for k, v in options.items()})
        axis = "op" if domain == "quantity" else rng.choice(list(options))
        alternate, = [v for v in options[axis] if v != spec[axis]]
        variants = [spec, {**spec, axis: alternate}]
        alternatives.append(variants)
        anchors = iter(rng.sample(range(11, 60), 14))
        source, environment = uid("s"), uid("env")
        for i, variant in enumerate(variants):
            scope = dict(source=source, version=uid("v"), environment=environment)
            lab, readings, tasks = _panel(rng, uid, variant, axis, anchors, scope)
            sensors[scope["version"]] = dict(spec=variant, readings=readings, scope=scope)
            if i:
                replacements.append(lab)
            else:
                labs.append(lab)
                points.append(tasks)
    replacement = replacements[changed_index]
    base = _question(rng, uid, family, labs, points, alternatives, False)
    transfer = _question(rng, uid, family, labs, points, alternatives, True)
    changed = deepcopy(base)
    changed["inputs"][changed_index].update(binding(replacement))
    neighbor = dict(source=uid("s"), version=uid("v"), environment=labs[changed_index]["environment"])
    return dict(family=family, labs=labs, changed_index=changed_index, replacement=replacement,
                neighbor=neighbor, questions=dict(base=base, changed=changed,
                                                  neighbor=deepcopy(base), transfer=transfer),
                _sensors=sensors)


def measure(world: dict, lab: dict, probe_id: str | None = None) -> dict:
    """None — независимая калибровка. Вызов не меняет снимок исходного опыта."""
    sensor = world["_sensors"][lab["version"]]
    if binding(lab) != sensor["scope"]:
        raise ValueError("unknown source")
    if probe_id is not None and probe_id not in {p["id"] for p in lab["probes"]}:
        raise ValueError("unknown probe")
    return deepcopy(sensor["readings"]["calibration" if probe_id is None else probe_id])


def oracle(world: dict, question: dict) -> dict:
    """Что нужно сделать при полном знании. Доступность сведений проверяет score."""
    signals = []
    for entry in question["inputs"]:
        sensor = world["_sensors"][entry["version"]]
        if binding(entry) != sensor["scope"] or sensor["spec"]["domain"] != entry["domain"]:
            raise ValueError("unknown input")
        x = entry.get("x")
        if x is None:
            x = {name: question["document"][key] for name, key in entry["map"].items()}
        signals.append(_signal(sensor["spec"], x))
    pair = _combine(question, signals)
    action, = [choice["id"] for choice in question["choices"] if choice["pair"] == pair]
    return dict(action=action, pair=pair)
