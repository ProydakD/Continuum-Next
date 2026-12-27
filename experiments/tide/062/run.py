import ast
from collections import defaultdict, Counter
from pathlib import Path
import json
from importlib import import_module

press = import_module("experiments.tide.061.run")

links = defaultdict(lambda: defaultdict(set))
for path in sorted(Path('tests').glob('test_*.py')):
    for call in ast.walk(ast.parse(path.read_text('utf-8'))):
        if not isinstance(call, ast.Call):
            continue
        name = getattr(call.func, 'id', getattr(call.func, 'attr', None))
        for kw in call.keywords:
            if kw.arg and isinstance(kw.value, ast.Name):
                links[name, kw.value.id][kw.arg].add(path.stem)

scores = Counter(changed=0, new_errors=0, repairs=0)
for file, name, call in press.calls():
    for kw in call.keywords:
        if not isinstance(kw.value, ast.Name):
            continue
        plain = kw.value.id
        choices = links[name, plain]
        alt = plain
        if len(choices) == 1 and len(next(iter(choices.values()))) >= 2:
            alt = next(iter(choices))
        scores.update(total=1, plain_hit=int(plain == kw.arg), alt_hit=int(alt == kw.arg),
                      changed=int(plain != alt), repairs=int(plain != kw.arg == alt),
                      new_errors=int(plain == kw.arg != alt))
print(json.dumps(scores))
