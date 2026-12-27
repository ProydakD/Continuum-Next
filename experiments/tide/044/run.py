import json
from importlib import import_module

lab = import_module("experiments.tide.041.run")
sessions = lab.collect()
old = [row for name, rows in sessions.items() if name < "272" for row in rows]
new = [row for name, rows in sessions.items() if name >= "272" for row in rows]


def leaves(obj, prefix=()):
    for k, v in obj.items():
        if isinstance(v, dict):
            yield from leaves(v, prefix + (k,))
        elif v is not None and not isinstance(v, list):
            yield prefix + (k,), lab.canonical(v)


def project(rows):
    paths = [dict(leaves(req)) for req, _ in rows]
    learned = {}
    for key in sorted(set.intersection(*(set(report) for _, report in rows))):
        target = [lab.canonical(r[key]) for _, r in rows]
        if len(set(target)) < 2:
            continue
        options = [p for p in paths[0] if [m.get(p) for m in paths] == target]
        if len(options) == 1:
            learned[key] = options[0]
    return learned


def changes(rows):
    for req, _ in rows:
        updated = dict(req, conditions="another bench", policy=None, history=[], snapshot=None, offset=0)
        try:
            yield updated, lab.planning.recommend(**updated)
        except ValueError:
            continue


def check(rows, paths):
    good = bad = 0
    fields = set()
    for req, result in rows:
        values = dict(leaves(req))
        for key, path in paths.items():
            if path in values:
                fields.add(key)
                if key in result and lab.canonical(result[key]) == values[path]:
                    good += 1
                else:
                    bad += 1
    return dict(correct=good, wrong=bad, fields=sorted(fields))


if __name__ == "__main__":
    pairs = new + list(changes(new))
    direct = {k: (k,) for _, result in old for k in result}
    paths = project(old)
    print(json.dumps(dict(pairs=len(pairs), direct=check(pairs, direct), paths=paths, city=check(pairs, paths))))
