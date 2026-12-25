"""Назначения V. Реализациям отправляется только текущий внешний поток."""

from collections import Counter
import itertools
import json
import random

from .reference import canonical, digest, expected
from .run import AUDIT, CLOCK, REOPEN, write_json

SIZES = (32, 64, 128)
PROFILES = tuple(itertools.product(SIZES, ("read", "write"), ("rare", "often")))
REPEATS = 3


def _links(split, nodes, rng):
    n = len(nodes)
    if n < 2:
        return nodes.copy()
    # Непересекающиеся семейства: check — дерево с хордами; final — гиперрёбра.
    if split == "dev":
        return [nodes[n - 1]]
    if split == "check":
        root = nodes[0] if n % 3 == 2 else nodes[(n - 1) // 2]
        return [root, rng.choice([k for k in nodes if k != root])] if n % 3 == 1 else [root]
    if n == 4 or (n > 4 and n % 5 == 0):
        return rng.sample(nodes, k=rng.randint(3, min(5, n)))
    return [rng.choice(nodes)] if n % 3 else [nodes[-1], rng.choice(nodes[:-1])]


def stream(split, profile, rng):
    size, load, frequency = profile
    spacing = 19 if frequency == "rare" else 6
    context = dict(scope="shop", version="v1", conditions="prod")
    nodes = []
    active = []
    flow = []
    for rev in range(1, size + 1):
        if rev % spacing == 0:
            # В половине отзывов склоняемся к старым основаниям.
            position = rng.randrange(0, len(active)) if rng.choice((True, False)) else 0
            target = active.pop(position)
            event = dict(op="withdraw", id=f"w{rev}", target=target, reason="source advanced")
        else:
            if rev % 11 == 0:
                key, parents = nodes[0], []
            else:
                key = f"k{len(nodes)}"
                parents = _links(split, nodes, rng)
                nodes.append(key)
            event = dict(op="put", id=f"o{rev}", key=key, requires=parents, **context,
                         source=f"probe{rng.randrange(6)}", source_version=f"r{rev}",
                         payload={"value": rng.randrange(100), "note": "x" * rng.randrange(40)})
            if rev % 13 == 0:
                event["conditions"] = "test"
            active.append(event["id"])
        flow.append(event)
        # На проверке локальные повторы, в закрытой серии — пакетные чтения окна.
        if split == "final":
            gap, count = (4, 5) if load == "read" else (16, 2)
        else:
            gap, count = (2, 2) if load == "read" else (8, 1)
        if rev % gap == 0:
            query = dict(op="select", **context, keys=[nodes[-1], rng.choice(nodes)])
            for j in range(count):
                if split == "final" and j and j % 2 == 0:
                    query = query | dict(keys=rng.choices(nodes[-8:], k=3))
                flow.append(query)
        if rev % 31 == 0:
            flow.append(dict(op="facts", **context, source="probe1"))
            flow.append(dict(op="impact", scope="shop", key=nodes[0]))
    keys = [nodes[-1], nodes[0], "absent"]
    query = dict(op="select", **context, keys=keys)
    page = 19
    flow.extend([query, query, REOPEN, dict(op="changes", cursor=size - 1)])
    flow.extend(dict(op="changes", after=i, limit=page, at=size, cursor=size) for i in range(0, size, page))
    flow.extend([flow[0].copy(), query, query | dict(at=size // 2), query | dict(conditions="test"),
                 dict(op="history", source="probe0", at=size // 2), AUDIT])
    return flow


def profile_of(flow):
    events = {c["id"]: c for c in flow if "id" in c}
    keys = {(e["scope"], e["key"]) for e in events.values() if e["op"] == "put"}
    links = [e.get("requires", []) for e in events.values() if e["op"] == "put"]
    return dict(objects=len(keys), logical_changes=len(events), operations=len(flow),
                op_counts=Counter(c["op"] for c in flow), max_parents=max(map(len, links)),
                structural_sha256=digest([dict(op=c["op"], requires=c.get("requires"), target=c.get("target"),
                                               keys=c.get("keys"), key=c.get("key")) for c in flow]))


def projects(split, seed, n):
    if n < 1:
        raise ValueError("empty roster")
    rng = random.Random(f"V:{split}:{seed}:allocation")
    profiles = []
    seen = set()
    for i in range(n):
        if not profiles:
            profiles = list(PROFILES)
            rng.shuffle(profiles)
        profile = profiles.pop()
        project = f"V-{split}-{i:06}"
        stream_rng = random.Random(f"V:{split}:{seed}:stream:{i}")
        commands = stream(split, profile, stream_rng)
        info = profile_of(commands)
        if info["structural_sha256"] in seen or info["logical_changes"] != profile[0]:
            raise ValueError(f"{project}: repeated structure or wrong length")
        seen.add(info["structural_sha256"])
        yield dict(project=project, profile=profile, commands=commands, **info)


def schedule(roster, seed):
    rng = random.Random(f"V:{seed}:pairs")
    first = {p: rng.choice(("FULL", "SQL")) for p in roster}
    for repeat in range(1, REPEATS + 1):
        order = list(roster)
        rng.shuffle(order)
        for project in order:
            pair = ["FULL", "SQL"]
            if first[project] != "FULL":
                pair.reverse()
            if repeat % 2 == 0:
                pair.reverse()
            yield dict(project=project, repeat=repeat, order=pair)


def prepare(output, split, seed, n):
    start = CLOCK()
    rows = list(projects(split, seed, n))
    roster = [row["project"] for row in rows]
    pairs = list(schedule(roster, seed))
    made = CLOCK()
    for row in rows:
        replies = expected(row["commands"])
        row["reference_sha256"] = digest(replies)
        row["step_sha256"] = [digest(reply) for reply in replies]
        row["input_sha256"] = digest(row["commands"])
    verified = CLOCK()
    write_json(output / "roster.json", roster)
    write_json(output / "pairs.json", pairs)
    with (output / "projects.jsonl").open("xb") as file:
        for row in rows:
            file.write(canonical(row) + b"\n")
    manifest = dict(split=split, seed=seed, n=n, repeats=REPEATS, projects=digest(rows),
                    pairs=digest(pairs), roster=digest(roster), generation_ns=made - start,
                    verification_ns=verified - made)
    write_json(output / "manifest.json", manifest)
    print(f"Assignments: n={n}, pairs={len(pairs)}, lock={digest(manifest)}", flush=True)


def check_lock(folder, lock):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    if digest(manifest) != lock:
        raise ValueError("assignment lock mismatch")
    rows = [json.loads(s) for s in (folder / "projects.jsonl").read_bytes().splitlines()]
    pairs = json.loads((folder / "pairs.json").read_bytes())
    roster = json.loads((folder / "roster.json").read_bytes())
    if any(digest(items) != manifest[k] for k, items in (("projects", rows), ("pairs", pairs), ("roster", roster))):
        raise ValueError("assignment edit")
    ids = [row["project"] for row in rows]
    if ids != roster or len(set(ids)) != manifest["n"] or pairs != list(schedule(ids, manifest["seed"])):
        raise ValueError("invalid or duplicate project")
    for row in rows:
        if digest(row["commands"]) != row["input_sha256"]:
            raise ValueError("unbound project")
    return rows, pairs
