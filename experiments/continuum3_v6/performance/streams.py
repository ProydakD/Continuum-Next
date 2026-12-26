"""Детерминированные открытые назначения; один seed на целую семью."""

from hashlib import sha256
from itertools import permutations
import json
from random import Random


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def generate(seed, shape, size):
    if shape not in ("chain", "wide", "merge") or size < 128:
        raise ValueError("invalid pilot")
    rng = Random(seed)
    scope = f"g{rng.getrandbits(48):012x}"
    commands, keys, live, writes = [], [], [], []
    parents = {}
    frequency = {"chain": .045, "wide": .22, "merge": .12}[shape]
    interval = {"chain": 12, "wide": 6, "merge": 8}[shape]

    def read(wanted, version="v1", env="main", **kw):
        return dict(op="select", scope=scope, keys=wanted, version=version, conditions=env, **kw)

    for rev in range(1, size + 1):
        unique = f"e{rng.getrandbits(56):014x}"
        if len(live) > 4 and rng.random() < frequency:
            target = live.pop(rng.randrange(len(live)))
            event = dict(op="withdraw", id=unique, target=target, reason="исправлено")
        else:
            if len(keys) >= 5 and rng.random() < .135:
                key = rng.choice(keys[:5])
            else:
                key = f"k{rng.getrandbits(48):012x}"
                bases = []
                if keys and rng.random() > .105:
                    if shape == "wide":
                        bases = [rng.choice(keys[:4])]
                    elif shape == "merge":
                        bases = rng.sample(keys, min(len(keys), rng.randint(2, 4)))
                    else:
                        bases = keys[-1:]
                parents[key] = bases
                keys.append(key)
            event = dict(op="put", id=unique, scope=scope, key=key, requires=parents[key],
                         version="v2" if rng.random() < .08 else "v1",
                         conditions="test" if rng.random() < .12 else "main",
                         source=f"probe{rng.randrange(10)}", source_version=f"r{rev}",
                         payload={"value": rng.getrandbits(48), "units": "коп"})
            live.append(unique)
        commands.append(event)
        writes.append(event)
        if rev % interval == 0:
            focus = [keys[0], keys[-1], rng.choice(keys)]
            commands.append(read(focus))
            if rng.random() < .45:
                commands.append(read(focus))
            if rng.random() < .3:
                commands.append(read(focus, at=rng.randrange(1, rev)))
        if rev == size // 2:
            commands.extend([dict(op="reopen"), writes[0], read([keys[0]], at=1)])
    # Нагрузка на LRU: минимум 160 различных (ключ, версия, среда) после последней записи.
    sample = rng.sample(keys, min(48, len(keys)))
    for version, env in (("v1", "main"), ("v2", "main"), ("v1", "test"), ("v2", "test")):
        commands.append(read(sample, version, env))
    commands.extend([read(sample, "v2", "test"), read(sample[:5], at=size // 2),
                     read([keys[0], "absent"], cursor=size - 1), dict(op="impact", scope=scope, key=keys[0]),
                     dict(op="facts", source="probe1"), dict(op="history", key=keys[0])])
    commands.extend(dict(op="changes", after=i, limit=100, at=size) for i in range(0, size, 100))
    commands.extend([rng.choice(writes), dict(op="audit")])
    return commands


TRIO = ("FULL", "OPT", "SQL")


def plans(phase):
    """Каждый профиль check порождает независимый граф и шесть парных блоков."""
    layouts = {
        "scale": [(512, "wide"), (4096, "merge")],
        "dev": [(128, "chain")],
        "profile": [(128, "chain")],
        "check": [(128, shape) for shape in ("chain", "wide", "merge")],
    }
    for i, (size, graph) in enumerate(layouts[phase]):
        family = "dev" if phase == "profile" else phase
        seed = int(digest([family, i, 67103])[:16], 16)
        project = f"ii-{family}-{seed:016x}"
        commands = generate(seed, graph, size)
        rng = Random(seed + 1)
        if phase == "check":
            blocks = list(permutations(TRIO))
            rng.shuffle(blocks)
        else:
            arms = list(TRIO)
            if phase == "dev":
                arms.extend(("PREFIX", "PACKET", "SQL_no_LRU"))
            elif phase == "profile":
                arms.remove("SQL")
            rng.shuffle(arms)
            blocks = [arms]
        yield dict(project=project, phase=phase, shape=graph, changes=size, seed=seed,
                   commands=commands, visible_sha256=digest(commands), blocks=blocks)
