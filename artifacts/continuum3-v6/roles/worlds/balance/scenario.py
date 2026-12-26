"""V-balance/1: новые независимые от Worlds/1 открытые входы, без кода отбора."""

from random import Random

CELLS = ("rename", "chain", "scope", "independent")
SIZES = (256, 4096, 65536)
SIZE = SIZES[-1]
SEED = "V-balance/1:dev:"


def token(rng):
    return f"{rng.getrandbits(64):016x}"


def generate(index):
    """Три разных проекта; у каждого четыре запроса и по два снимка."""
    if index not in range(3):
        raise ValueError("fixed diagnostic cohort")
    design = Random(SEED + str(index))
    ids = Random(SEED + str(index) + ":ids")
    noise = Random(SEED + str(index) + ":background")
    project = token(ids)
    sessions = [token(design) for _ in range(24)]
    paths = [token(design) for _ in range(32)]
    fields = [token(design) for _ in range(16)]
    envs = [token(design), token(design)]
    versions = [token(design), token(design)]
    titles = ["сводка " + token(design) for _ in range(8)]
    streams = [token(ids) for _ in range(SIZE)]
    events = []
    for pos in range(SIZE):
        refs = [streams[noise.randrange(pos)]] if pos and noise.random() < 0.3 else []
        # Фоновая запись не может случайно совпасть по точному пути и полю.
        source = noise.choice(paths)
        field = noise.choice(fields)
        if source in paths[:4] and field == fields[paths.index(source)]:
            field = noise.choice(fields[4:])
        events.append(dict(id=streams[pos], source=source, field=field, session=noise.choice(sessions),
                           env=noise.choice(envs), version=noise.choice(versions), requires=refs,
                           rev=noise.randint(1, 4), active=noise.random() < 0.79,
                           text=noise.choice(titles), run=token(ids)))

    assignments = []
    taken = set()
    for j, cell in enumerate(CELLS):
        query = dict(source=paths[j], field=fields[j], version=versions[j // 2], env=envs[j % 2],
                     need=2 if cell == "independent" else 1, text=titles[j])
        other = titles[j + 4]
        zone = (j + index) % 3
        depth = 2 if cell == "chain" else 1
        groups = []
        for region in range(3):
            # Для всех типов равное число корней в каждой трети, включая ложные.
            if region == 0:
                lo, hi = (0, 256) if j % 2 == 0 else (512, 4096)
            elif region == 1:
                lo, hi = 24000, 41000
            else:
                lo, hi = 47000, SIZE
            statuses = ["revoked", "wrong_env", "valid" if zone == region else "revoked"]
            design.shuffle(statuses)
            for status in statuses:
                count = 1 + 2 * depth + 4
                places = sorted(design.sample([p for p in range(lo, hi) if p not in taken], count))
                taken.update(places)
                first = places[0]
                for pos in places:
                    events[pos].update(version=query["version"], env=query["env"], active=True,
                                       field=query["field"], source=paths[j + 4], requires=[])
                if status == "wrong_env":
                    events[first]["env"] = envs[1 - j % 2]
                elif status == "revoked":
                    events[first]["active"] = False
                # Две независимые ветви используют одну исходную опору. Каждый запуск
                # публикуется дважды: с буквальной формулировкой и с другой формулировкой.
                routes = []
                for branch in range(2):
                    parent = streams[first]
                    start = 1 + branch * depth
                    for pos in places[start:start + depth]:
                        events[pos].update(requires=[parent], session=sessions[(j + branch + pos) % 12],
                                           source=paths[j + 8])
                        parent = streams[pos]
                    run = token(ids)
                    routes.extend([(parent, run, query["text"]), (parent, run, other)])
                design.shuffle(routes)
                for pos, (parent, run, text) in zip(places[-4:], routes):
                    events[pos].update(source=query["source"], requires=[parent], run=run,
                                       text=text, session=design.choice(sessions[12:]))
                groups.append(dict(first=first, roots=places[-4:], kind=status, region=region))
        assignments.append(dict(query=query, pair=token(ids), main=token(ids), guard=token(ids),
                                cell=cell, region=zone, groups=groups))
    return project, events, assignments
