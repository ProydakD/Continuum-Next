import ast
import json
from pathlib import Path


def tests(name):
    tree = ast.parse(Path("tests", f"test_{name}.py").read_text("utf-8"))
    return {f.name: {n.slice.value for n in ast.walk(f) if isinstance(n, ast.Subscript)
                     and isinstance(n.ctx, ast.Load) and isinstance(n.slice, ast.Constant)
                     and isinstance(n.slice.value, str)}
            for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name.startswith("test_")}


def coverage(source, dest):
    bank = tests(source)
    need = set().union(*tests(dest).values())
    shared = set().union(*bank.values()) & need
    remaining = shared.copy()
    greedy = []
    while remaining:
        method = max(bank, key=lambda m: len(remaining & bank[m]))
        remaining -= bank[method]
        greedy.append(method)
    states = {frozenset(): ()}
    for method, fields in bank.items():
        for keys, sequence in list(states.items()):
            more = keys | (fields & shared)
            if more not in states or len(states[more]) > len(sequence) + 1:
                states[more] = (*sequence, method)
    return dict(total=len(need), shared=sorted(shared), greedy=len(greedy),
                optimal=states[frozenset(shared)])


if __name__ == "__main__":
    print(json.dumps(coverage("applicability", "261_interfaces")))
