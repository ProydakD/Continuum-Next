import ast
import json


def program(size, limit):
    return ast.parse(f"def fits(n):\n    size = {size}\n    return size <= {limit}\n")


def merge(base, old, new):
    # Только фиксированный шаблон: позиции операторов не меняются.
    slots = [tree.body[0].body for tree in (base, old, new)]
    for i, (origin, left, right) in enumerate(zip(*slots, strict=True)):
        a, b, c = map(ast.dump, (origin, left, right))
        if a != b and a != c and b != c:
            return None
        slots[0][i] = right if a == b else left
    return base


def failures(tree, contract):
    namespace = {"__builtins__": {}}
    exec(compile(tree, "<trusted-template>", "exec"), namespace)
    return [n for n in (0, 1, 4, 5, 8, 9, 2048, 4095, 4096, 4097, 8192, 8193) if namespace["fits"](n) != contract(n)]


old = program("n", 4096)
cases = {
    "header": (program("n + 1", 8192), lambda n: n + 1 <= 4096),
    "kib": (program("n * 1024", 8192), lambda n: n <= 4),
    "rounded_kib": (program("(n + 1023) // 1024", 8192), lambda n: n <= 4096),
    "conflict": (program("n", 2048), lambda n: n <= 2048),
}
result = {}
for name, (new, expected) in cases.items():
    combined = merge(program("n", 8192), old, new)
    result[name] = {"new_only": failures(new, expected),
                    "merged": failures(combined, expected) if combined else None}
print(json.dumps(result))
