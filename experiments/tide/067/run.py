import ast
import json
from importlib import import_module

press = import_module("experiments.tide.061.run")

def signatures():
    for file, tree in press.trees():
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            args = fn.args
            pos = args.posonlyargs + args.args
            fields = pos + args.kwonlyargs
            values = [None]*(len(pos)-len(args.defaults)) + args.defaults + args.kw_defaults
            names = {x.arg for x in fields} - {'self', 'cls'}
            defaults = {k.arg: ast.unparse(v) for k, v in zip(fields, values) if v is not None}
            yield file, fn.name, names, defaults


def predictions():
    source = list(signatures())
    for file, name, fields, defaults in source:
        if file != 'mcp_server' or not name.startswith('continuum_'):
            continue
        for key, actual in defaults.items():
            donors = [(len(names & fields)/len(names | fields), values[key])
                      for f, _, names, values in source if f != file and key in values]
            if donors:
                best = max(v for v, _ in donors)
                plain = press.vote([val for _, val in donors])
                alt = press.vote([val for v, val in donors if v == best])
                yield name, key, actual, plain, alt


if __name__ == '__main__':
    rows = list(predictions())
    print(json.dumps(dict(total=len(rows), plain=sum(y == a for _, _, y, a, b in rows),
                          alt=sum(y == b for _, _, y, a, b in rows),
                          errors=[(n, k) for n, k, y, a, b in rows if y != b])))
