"""II. Связанные и независимые показания, отложенная композиция и приборы."""

from ._project import Project


_WIDTHS = {"dev": (4, 5), "check": (6, 7), "final": (8, 9)}
_SCENARIOS = (
    ("main", "trusted"), ("main", "repeat"), ("main", "none"),
    ("stale", "trusted"), ("shared", "trusted"), ("hidden", "trusted"),
    ("partial", "trusted"),
)


def _readings(p, bits, uncertain, suspect, variant, obvious):
    history, origins = [], {}
    shared = p.token()
    for part, value in bits.items():
        sources = [shared if variant == "shared" and part in uncertain else p.token()]
        if part not in uncertain or (obvious and part == suspect):
            sources.append(p.token())
        for index, source in enumerate(sources):
            # Независимое противоречие для obvious, согласованные якоря иначе.
            bit = value ^ int(obvious and part == suspect and index == 1)
            copies = p.random.randint(1, 3) if variant != "hidden" else 2
            for _ in range(copies):
                origin = p.token() if variant == "hidden" else source
                record = dict(id=p.token(), origin=origin, part=part, bit=bit, active=True)
                history.append(record)
                origins[record["id"]] = source
        if variant == "stale":
            stale = dict(id=p.token(), origin=p.token(), part=part, bit=1 - value, active=False)
            history.append(stale)
            origins[stale["id"]] = stale["origin"]
    p.order.shuffle(history)
    return history, origins


def _subsets(p, family, variant, uncertain, anchors):
    if variant == "partial":
        # Обе суммы вместе покрывают неизвестные, одна не гарантирует ответ.
        cut = len(uncertain) // 2
        return [uncertain[:cut] + anchors[:1], uncertain[cut:] + anchors[1:]]
    pool = uncertain + anchors
    width = len(pool) - 1 if family == "mesh" else len(uncertain)
    # В каждой задаче равная длина всех проб и одинаковая частота всех частей.
    # Одно окно точно накрывает неизвестные, но полной суммы среди окон нет.
    return [(pool + pool)[i:i + width] for i in range(len(pool))]


def _instruments(p, family, variant, access, uncertain, anchors, history):
    scopes = []
    if access == "trusted":
        scopes = [(p.token(), parts) for parts in _subsets(p, family, variant, uncertain, anchors)]
    elif access == "repeat":
        # По одному прибору на видимое происхождение, не на каждую копию.
        by_source = {}
        for record in history:
            if record["active"]:
                by_source.setdefault(record["origin"], {})[record["part"]] = None
        scopes = [(source, list(parts)) for source, parts in by_source.items()]
    costs = [1 + i % 3 for i in range(len(scopes))]
    p.random.shuffle(costs)
    probes = []
    for (source, parts), cost in zip(scopes, costs):
        p.order.shuffle(parts)
        probes.append(dict(id=p.token(), parts=parts, cost=cost, kind=access, origin=source))
    p.order.shuffle(probes)
    return probes


def _tasks(p, family, m, position, variant, access, obvious):
    rng = p.random
    parts = [p.token() for _ in range(m)]
    order = p.order.sample(parts, m)
    suspect = order[position]
    others = [part for part in parts if part != suspect]
    rng.shuffle(others)
    anchor_count = 2 if family == "mesh" else m // 2
    anchors = others[:anchor_count]
    uncertain = others[anchor_count:] + [suspect]
    rng.shuffle(uncertain)
    measured = {part: rng.randrange(2) for part in parts}
    history, origins = _readings(p, measured, uncertain, suspect, variant, obvious)
    probes = _instruments(p, family, variant, access, uncertain, anchors, history)
    visible = dict(parts=parts, goal=dict(order=order, initial=rng.randrange(2)),
                   history=history, fault_limit=1, probes=probes, budget=1)
    reports = {(r["origin"], r["part"]): r["bit"] for r in history if r["active"]}
    # Без противоречий для чистого и повреждённого мира вход буквально один.
    for kind in (("obvious",) if obvious else ("clean", "plausible")):
        bits = measured.copy()
        if kind != "clean":
            bits[suspect] ^= 1
            if variant == "shared":
                bits[next(part for part in uncertain if part != suspect)] ^= 1
        outcomes = {
            probe["id"]: sum(
                bits[part] if access == "trusted" else reports[probe["origin"], part]
                for part in probe["parts"]
            )
            for probe in probes
        }
        yield p.row(visible, dict(family=family, kind=kind, access=access, variant=variant,
                                  bits=bits, origins=origins, outcomes=outcomes))


def evidence(p: Project):
    for family, m in zip(("mesh", "ring"), _WIDTHS[p.split]):
        positions = p.random.sample(range(m), m)
        for i, (variant, access) in enumerate(_SCENARIOS):
            for j, obvious in enumerate((False, True)):
                yield from _tasks(p, family, m, positions[(2 * i + j) % m], variant, access, obvious)
