"""Дополнительная регрессия F4 на трёх замороженных локальных архивах.
Границы кратны 1/2 и лежат в [-1,1]. Сетка 1/4 в [-2,2] представляет все
непустые ячейки между возможными границами, целые, дробные, ноль и оба хвоста.
Оракул — множество конкретных значений, не расчёт допустимого интервала.
"""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from itertools import combinations, product
import json
from pathlib import Path
import subprocess
import sys

ASSERTIONS = ("required", "enum", "nullable", "nonnullable", "boolean", "string", "number", "integer",
              "nonnegative_integer", "positive_integer", "zero_allowed", "zero_forbidden")
KINDS = ("boolean", "null", "string", "integer", "number")
GRID = list(range(-8, 9))


def schema(types, left, right, enum, legacy):
    if legacy:
        node = dict(type=types[0], nullable="null" in types)
    else:
        node = dict(type=list(types))
    for (k, strict), field in ((left, "minimum"), (right, "maximum")):
        if k is None:
            continue
        exclusive = "exclusive" + field.capitalize()
        node[exclusive if strict and not legacy else field] = Decimal(k) / 4
        if legacy:
            node[exclusive] = strict
    if enum:
        node["enum"] = [Decimal(v) / 4 if t == "n" else v for t, v in enum]
    return node


def oracle(types, left, right, enum):
    values = enum or [("n", n) for n in GRID] + [("boolean", False), ("string", "z"), ("null", None)]
    lo, hi = left[0], right[0]
    nums, rest = [], set()
    for kind, v in values:
        if kind != "n":
            if kind in types:
                rest.add(kind)
        elif ("number" in types or ("integer" in types and v % 4 == 0)) and (
                lo is None or v > lo or v == lo and not left[1]) and (
                hi is None or v < hi or v == hi and not right[1]):
            nums.append(v)
    if not nums and not rest:
        return set()
    answer = {"required", "nullable" if "null" in rest else "nonnullable"}
    if enum:
        answer.add("enum")
    if rest:
        if not nums and len(rest) == 1 and "null" not in rest:
            answer.update(rest)
        return answer
    answer.update(["number", "zero_allowed" if 0 in nums else "zero_forbidden"])
    if not any(n % 4 for n in nums):
        answer.add("integer")
        if min(nums) >= 0:
            answer.add("nonnegative_integer")
        if min(nums) > 0:
            answer.add("positive_integer")
    return answer


def check(archive):
    sys.path.insert(0, str(archive))
    from continuum_next import __version__, openapi
    assert archive.name in openapi.__file__
    endpoints = [(None, False), *product((-4, -2, 0, 2, 4), (True, False))]
    lists = [None, [("null", None), ("n", 0), ("n", 4)],
             [("n", -4), ("n", 0), ("n", 3), ("boolean", False), ("string", "z")],
             [("n", -1), ("n", 1), ("n", 8)]]
    all_types = [group for n in range(1, 6) for group in combinations(KINDS, n)]
    old_types = [(k,) + suffix for k in KINDS if k != "null" for suffix in [(), ("null",)]]
    flags = Counter()
    for legacy, groups in [(False, all_types), (True, old_types)]:
        for group, left, right, enumeration in product(groups, endpoints, endpoints, lists):
            flags["schemas_30" if legacy else "schemas_31"] += 1
            expected = oracle(group, left, right, enumeration)
            node = schema(group, left, right, enumeration, legacy)
            different = False
            for key in ASSERTIONS:
                flags["assertions"] += 1
                try:
                    status, _ = openapi._test(node, key, legacy, [])
                except openapi._Unknown as exc:
                    status = str(exc)
                good = ((status == "verified") == (key in expected)
                        and (status == "empty_domain") == (not expected))
                if not good:
                    flags["differences"] += 1
                    different = True
                    flags["false_permission" if status == "verified" else
                          "refusal" if key in expected else "diagnostic"] += 1
            flags["schemas_with_differences"] += different
    print(json.dumps(dict(version=__version__, digest=sha256(archive.read_bytes()).hexdigest(), **flags)))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    if len(sys.argv) > 1:
        check(Path(sys.argv[1]).resolve())
    else:
        here = Path(__file__).resolve().parent
        results = []
        for bundle in (here.parent / "cn-261/BASELINE.zip", here / "BASELINE.zip", here / "MODIFIED_FILE.zip"):
            answer = subprocess.check_output([sys.executable, "-I", "-B", "-X", "utf8", __file__, bundle])
            results.append(json.loads(answer))
        print(json.dumps(results, indent=2))
        assert [r["version"] for r in results] == ["2.6.0", "2.6.1", "2.7.0"]
        assert results[0]["differences"] > 0 and not any(r["schemas_with_differences"] for r in results[1:])
