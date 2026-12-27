import ast
from importlib import import_module
from collections import Counter
import json

forms = import_module("experiments.tide.067.run")


def rows():
    source = list(forms.signatures())
    tree = next(t for f, t in forms.press.trees() if f == 'mcp_server')
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith('continuum_'):
            continue
        _, _, names, defaults = next(s for s in source if s[:2] == ('mcp_server', fn.name))
        for field in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs:
            key = field.arg
            ballots = [(len(names & fs)/len(names | fs), key not in ds)
                       for f, _, fs, ds in source if f != 'mcp_server' and key in fs]
            if ballots:
                ballots.sort(key=lambda vote: -vote[0])
                all_votes = [b for _, b in ballots]
                yield (fn.name, key, key not in defaults, 'None' not in ast.unparse(field.annotation),
                       sum(all_votes)*2 >= len(all_votes),
                       sum(all_votes[:3])*2 >= len(all_votes[:3]))


if __name__ == '__main__':
    score = Counter()
    for _, _, actual, typed, plain, alt in rows():
        score.update(total=1, mandatory=int(actual), typed_error=int(typed != actual),
                     plain_error=int(plain != actual), alt_error=int(alt != actual),
                     lost=int(actual and not alt))
    print(json.dumps(score))
