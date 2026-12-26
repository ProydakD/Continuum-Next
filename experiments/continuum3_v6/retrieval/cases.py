"""Назначения до запуска. Судья и участники получают разные проекции одного мира."""

from hashlib import sha256
from random import Random

from .selection import key, pack

SLICES = (256, 4096, 65536)
VARIANTS = {
    "FULL": ("full", "shared"), "EXACT": ("sql", "exact"), "HYBRID": ("sql", "hybrid"),
    "SQL_SHARED": ("sql", "shared"), "BM25": ("sql", "bm25"), "WINDOW": ("full", "window"),
    "NO_STATUS": ("full", "no_status"), "NO_LINKS": ("full", "no_links"),
    "NO_ORIGIN": ("full", "no_origin"),
}
DEFAULT = (8, 4096)
CAPS = (DEFAULT, (2, 1024), (65536, 1073741824))


def permute(rows):
    # Обратный порядок внутри уровня DAG, взаимно однозначное переименование.
    names = {r["id"]: f'{i:016x}' for i, r in enumerate(reversed(rows))}
    levels = {}
    for row in rows:
        levels[row["id"]] = max((levels[p]+1 for p in row["requires"]), default=0)
    return [dict(row, id=names[row["id"]], requires=[names[p] for p in row["requires"]])
            for row in sorted(reversed(rows), key=lambda r: levels[r["id"]])]


def grids(tasks, split, index, slices=SLICES):
    project = tasks[0]["project"]
    events = next(t["visible"]["events"] for t in tasks if t["panel"] == "main")
    if len(events) != 65536 or len(tasks) != 8:
        raise ValueError("incomplete project")
    changes = {}
    for task in tasks:
        visible = task["visible"]["events"]
        if len(visible) != len(events):
            raise ValueError("truncated stream")
        if task["panel"] == "guard":
            (pivot,) = [i for i, pair in enumerate(zip(events, visible)) if pair[0] != pair[1]]
            if visible[pivot] != dict(events[pivot], active=False):
                raise ValueError("guard changes more than validity")
            changes[task["pair"]] = pivot
        elif visible != events:
            raise ValueError("different main histories")
    rng = Random("V/6:" + project)
    for count, transform in [*((n, "base") for n in slices), (256, "permute"),
                             (256, "alternative"), (256, "overflow")]:
        rows = events[:count]
        if transform == "overflow":
            for pivot in changes.values():
                rows[pivot] = dict(rows[pivot], text="ю"*2200)
        if transform == "alternative":
            for t in tasks:
                if t["panel"] == "main":
                    q = t["visible"]["query"]
                    pos = next(i for i, row in enumerate(rows) if key(row) == key(q) and row["active"])
                    rows[pos] = dict(rows[pos], active=False)
        if transform == "permute":
            rows = permute(rows)
        order = ["full", "sql"]
        rng.shuffle(order)
        stream = pack(rows)
        sha = sha256(stream).hexdigest()
        cases = []
        for t in tasks:
            delta = None
            snapshot = stream
            if t["panel"] == "guard":
                pivot = changes[t["pair"]]
                if transform == "permute":
                    pivot = next(i for i, row in enumerate(rows) if row["id"] == f"{255-pivot:016x}")
                delta = dict(rows[pivot], active=False)
                snapshot = stream.replace(pack(rows[pivot]), pack(delta), 1)
            q = t["visible"]["query"]
            visible_sha = sha256(b'{"events":' + snapshot + b',"query":' + pack(q) + b'}').hexdigest()
            cases.append(dict(project=project, split=split, index=index, case=t["case"],
                              cell=t["cell"], pair=t["pair"], panel=t["panel"], size=count,
                              transform=transform, query=q, delta=delta, visible_hash=visible_sha,
                              events_hash=sha256(snapshot).hexdigest(), base_hash=sha, order=order))
        yield rows, cases


def assignments(case):
    arms = list(VARIANTS)
    Random(case["visible_hash"]).shuffle(arms)
    for arm in arms:
        storage, variant = VARIANTS[arm]
        standard = arm in ("FULL", "EXACT", "HYBRID")
        if not standard and case["transform"] != "base":
            continue
        limits = CAPS if standard and case["size"] == 65536 else (DEFAULT,)
        for capacity in limits:
            yield dict(project=case["project"], case=case["case"],
                       step=f'{case["size"]}:{case["transform"]}:{capacity[0]}',
                       arm=arm, storage=storage, action=variant, limits=list(capacity),
                       visible_hash=case["visible_hash"])


def schedule(cases, storage):
    groups, roster = [], []
    for case in cases:
        assigned = [a for a in assignments(case) if a["storage"] == storage]
        roster.extend(assigned)
        groups.append(dict(query=case["query"], delta=case["delta"],
                           variants=[[a["action"], a["limits"]] for a in assigned]))
    return groups, roster
