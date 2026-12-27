import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import ast

tree = ast.parse((Path(__file__).resolve().parents[3] / "continuum_next/cli.py").read_text("utf-8"))
names = sorted({call.args[0].value for call in ast.walk(tree)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr == "add_parser" and call.args
                and isinstance(call.args[0], ast.Constant)})

keys = "asdfjkl;"


def measure(codes):
    changes = swaps = wrong = switched = 0
    for word in codes:
        for i in range(3):
            for key in keys:
                if key != word[i]:
                    changes += 1
                    wrong += word[:i] + key + word[i+1:] in codes
        for i in range(2):
            if word[i] != word[i+1]:
                swaps += 1
                switched += word[:i] + word[i:i+2][::-1] + word[i+2:] in codes
    return dict(words=len(codes), substitutions=changes, wrong=wrong,
                transpositions=swaps, switched=switched)


plain = {}
language = {}
for i, command in enumerate(names):
    a, b = divmod(i, 8)
    plain[keys[a // 8] + keys[a % 8] + keys[b]] = command
    if a < 8:
        language[keys[a] + keys[b] + keys[(a + b) % 8]] = command
print(json.dumps(dict(commands=len(names), plain=measure(plain), language=measure(language))))
