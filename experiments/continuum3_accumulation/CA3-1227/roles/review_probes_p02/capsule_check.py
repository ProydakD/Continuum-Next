"""Шаблон для штатного bridge.check; импорт SQLFluff только на стороне контейнера."""
from hashlib import sha256
import json


def response_hash(item, value):
    def supported(x):
        return x is None or type(x) in (str, int) or type(x) is list and all(supported(v) for v in x)
    if not supported(value):
        return "type"
    raw = json.dumps([item, value], sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def structure(node):
    return node.type, node.raw, tuple(structure(child) for child in node.segments)


def examine(method, dialect, inputs):
    from sqlfluff.api import simple
    from sqlfluff.core import FluffConfig, Linter

    engine = Linter(config=FluffConfig(overrides={"dialect": dialect}))
    fn = getattr(simple, method, None)

    def case(item):
        sql, args = item
        try:
            parsed = engine.parse_string(sql)
            errors = parsed.violations if hasattr(parsed, "violations") else parsed[1]
            tree = parsed.tree if hasattr(parsed, "tree") else parsed[0]
            if errors or not tree or tree.raw != sql:
                return ["parse"] * 2
            before = structure(tree)
        except Exception:
            return ["parse"] * 2
        if not callable(fn):
            return ["missing"] * 2
        output = []
        for _ in range(2):
            try:
                value = fn(tree, *args)
                output.append(response_hash(item, value) if structure(tree) == before else "mutation")
            except Exception:
                output.append("exception")
        return output

    print("P02_CHECK:" + json.dumps([case(item) for item in inputs], separators=(",", ":")))
