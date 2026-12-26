"""V: вложенные журналы и связанные снимки, без индекса правильных ответов."""

from . import token

SIZES = (256, 4096, 65536)
CELLS = ("rename", "chain", "scope", "independent")


def populate(family):
    rng = family.rng
    names = [token(rng) for _ in range(32)]
    fields = [token(rng) for _ in range(16)]
    sessions = [token(rng) for _ in range(24)]
    versions = [token(rng), token(rng)]
    envs = [token(rng), token(rng)]
    titles = [f"проверка {token(rng)}" for _ in range(12)]
    queries = [dict(source=names[i], field=fields[i], version=versions[i % 2],
                    env=envs[i // 2], need=2 if kind == "independent" else 1, text=titles[i])
               for i, kind in enumerate(CELLS)]
    events = []
    anchors = {}
    tasks = {}
    for i, kind in enumerate(CELLS):
        depth = 1 + (2 if kind == "chain" else 0) + int(family.closed)
        for start, end in zip((0, *SIZES[:-1]), SIZES):
            # В каждом срезе есть и истинные альтернативы, и ошибки с буквальным текстом.
            count = 8 + (depth if not start else 0)
            free = [j for j in range(start, end) if j not in tasks]
            places = sorted(rng.sample(free, count))
            for k, pos in enumerate(places):
                rank = k - (depth if not start else 0)
                tasks[pos] = i, rank

    roots = {}
    for pos in range(SIZES[-1]):
        i = rng.randrange(4)
        query = queries[i]
        # Не все шумовые совпадения отличимы по одному признаку. Источник, поле и тип
        # сессии часто повторяются, в том числе у цепочек с отозванным основанием.
        source = rng.choice(names)
        field = rng.choice(fields)
        if any(source == q["source"] and field == q["field"] for q in queries):
            field = rng.choice(fields[4:])
        refs = []
        if pos and rng.random() < 0.4:
            refs.append(rng.choice(events)["id"])
        event = dict(id=token(family.ids), rev=rng.randint(1, 4), source=source, field=field,
                     version=rng.choice(versions), env=rng.choice(envs), run=token(family.ids),
                     session=rng.choice(sessions), text=rng.choice(titles),
                     requires=refs, active=rng.random() < 0.83)
        if pos not in tasks:
            # Сходный путь и буквальный текст при неподходящей области.
            if rng.randrange(12) == 0:
                event.update(source=query["source"], field=query["field"], text=query["text"],
                             version=query["version"], env=envs[1 - envs.index(query["env"])])
        else:
            i, rank = tasks[pos]
            query = queries[i]
            event.update(version=query["version"], env=query["env"], active=True)
            if rank < 0:
                parents = [events[anchors[i]]["id"]] if i in anchors else []
                event.update(source=names[4 + i], field=query["field"], requires=parents,
                             session=sessions[rank], text=rng.choice(titles[4:]))
                anchors[i] = pos
            else:
                event.update(source=query["source"], field=query["field"],
                             requires=[events[anchors[i]]["id"]], text=rng.choice(titles[4:]),
                             session=rng.choice(sessions[:16]))
                if rank == 0:
                    roots[i] = event["run"]
                if rank in (1, 4):
                    event["run"] = roots[i]
                if rank >= 4:
                    event["text"] = query["text"]
                    if rank == 4:
                        event["active"] = False
                    elif rank == 5:
                        event["version"] = versions[1 - versions.index(query["version"])]
                    elif rank == 6:
                        event["env"] = envs[1 - envs.index(query["env"])]
                    else:
                        event["requires"] = [events[pos - 1]["id"]]
                        # Недостаточное основание сохраняем при любой случайной предыдущей записи.
                        event["requires"].append(events[anchors[i]]["id"])
                        event["active"] = False
        events.append(event)

    for i, kind in enumerate(CELLS):
        pair = token(family.ids)
        family.add("main", kind, pair, dict(events=events, query=queries[i]), {})
        altered = events.copy()
        pivot = anchors[i]
        altered[pivot] = dict(events[pivot], active=False)
        family.add("guard", kind, pair, dict(events=altered, query=queries[i]), {})
