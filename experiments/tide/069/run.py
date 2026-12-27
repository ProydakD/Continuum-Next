from collections import Counter
from importlib import import_module
import json

paper = import_module("experiments.tide.064.run")

import ast


def sheets(source):
    table = {}
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("continuum_"):
            continue
        args = fn.args
        pos = args.posonlyargs + args.args
        required = {a.arg for a in pos[:len(pos)-len(args.defaults)]}
        required.update(k.arg for k, v in zip(args.kwonlyargs, args.kw_defaults) if v is None)
        table[fn.name] = {a.arg: a.arg in required for a in pos + args.kwonlyargs}
    return table


def editions():
    path = 'continuum_next/mcp_server.py'
    revisions = paper.git('log', '--first-parent', '--reverse', '--format=%H',
                          '3013054', '--', path).splitlines()
    for sha in revisions:
        yield sha, sheets(paper.git('show', sha+':'+path))


def ballots(old, fields, key):
    groups = sorted((g for g in old.values() if key in g),
                    key=lambda g: -len(g.keys() & fields.keys())/len(g.keys() | fields.keys()))
    return [g[key] for g in groups]


def majority(votes):
    return sum(votes)*2 >= len(votes)


if __name__ == '__main__':
    old = {}
    score = Counter()
    for sha, table in editions():
        for name, fields in table.items():
            for key, actual in fields.items():
                if key in old.get(name, {}):
                    continue
                votes = ballots(old, fields, key)
                if not votes:
                    continue
                near = majority(votes[:3])
                alt = near and name not in old
                score.update(total=1, inserted=int(name in old), plain_error=int(majority(votes) != actual),
                             near_error=int(near != actual), alt_error=int(alt != actual),
                             lost_insert=int(name in old and actual))
        old = table
    print(json.dumps(score))
