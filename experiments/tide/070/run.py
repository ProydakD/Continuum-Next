from collections import Counter
from importlib import import_module
import ast
import json

prior = import_module("experiments.tide.069.run")


def contracts(source):
    table = {}
    for cls in ast.parse(source).body:
        if not isinstance(cls, ast.ClassDef) or cls.name != 'Store':
            continue
        for fn in cls.body:
            if not isinstance(fn, ast.FunctionDef):
                continue
            args = fn.args
            pos = args.posonlyargs + args.args
            optional = [False]*(len(pos)-len(args.defaults)) + [True]*len(args.defaults)
            optional += [v is not None for v in args.kw_defaults]
            table[fn.name] = {k.arg: not v for k, v in zip(pos + args.kwonlyargs, optional)
                              if k.arg != 'self'}
    return table


def replay():
    path = 'continuum_next/store.py'
    revisions = prior.paper.git('log', '--first-parent', '--reverse', '--format=%H',
                                '3013054', '--', path).splitlines()
    old = {}
    revoked = set()
    groups = {'public': Counter(), 'internal': Counter()}
    for sha in revisions:
        table = contracts(prior.paper.git('show', sha+':'+path))
        revoke = set()
        for name, fields in table.items():
            if name not in old:
                continue
            group = 'internal' if name.startswith('_') else 'public'
            for key, actual in fields.items():
                if key in old[name]:
                    continue
                votes = prior.ballots(old, fields, key)
                if not votes:
                    continue
                near = prior.majority(votes[:3])
                alt = group in revoked and near
                groups[group].update(total=1, fixed_error=int(actual), near_error=int(near != actual),
                                     alt_error=int(alt != actual), near_lost=int(actual and not near),
                                     alt_lost=int(actual and not alt), after=int(group in revoked))
                if actual:
                    revoke.add(group)
        revoked |= revoke
        old = table
    return groups


print(json.dumps(replay()))
