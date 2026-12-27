from importlib import import_module
import json

lab = import_module("experiments.tide.151.run")
forms = import_module("experiments.tide.152.run")
import ast
from pathlib import Path


def corpus():
    for path in sorted(Path('tests').glob('test_*.py')):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
            if not isinstance(node, ast.Call) or getattr(node.func, 'attr', '') != 'checkpoint_task':
                continue
            for kw in node.keywords:
                if kw.arg == 'entries':
                    try:
                        yield ast.literal_eval(kw.value)
                    except (ValueError, SyntaxError):
                        yield None


def compatible(rows):
    return all(isinstance(r, dict) and 'kind' in r and 'id' in r for r in rows)


if __name__ == '__main__':
    all_calls = list(corpus())
    batches = [b for b in all_calls if b]
    exact = 0
    for b in batches:
        if compatible(b) and not len(b) % 2:
            chunks = [b[i:i+2] for i in range(0, len(b), 2)]
            if all(forms.pair(c) for c in chunks):
                exact += sum((forms.unpack(forms.pack(c)) for c in chunks), []) == b
    print(json.dumps(dict(calls=len(all_calls), skipped=len(all_calls)-len(batches),
                          literal=len(batches), exact=exact)))
