"""Можно ли отличить отсутствие допуска от нехватки информации двумя срезами?"""
from collections import Counter
from functools import lru_cache
from itertools import product

from continuum_next.applicability import evaluate
from experiments.wildwood.panel import compare


@lru_cache(maxsize=512)
def observed(bits):
    claims = [{"id": name, "state": "supported", "requires": deps}
              for name, deps in (("x", []), ("y", []), ("z", ["x", "y"]))]
    rows = [dict(id=str(i), source="s" + str(i), claim="xyz"[i // 3], conditions="lab",
                 version="v1", stance="supports", withdrawal=None,
                 project_version="now" if bit == "1" else "then") for i, bit in enumerate(bits)]
    evaluated = evaluate({"task": {}, "claims": claims, "evidence": rows},
                         version="now", conditions="lab", strict=True)
    return evaluated["z"]["usable"]


def classify(outcomes):
    if len(outcomes) == 2:
        return "?"
    return "1" if True in outcomes else "0"


def full(pattern):
    return classify({observed("".join(row))
                     for row in product(*("01" if x == "?" else x for x in pattern))})


def bounds(pattern):
    return tuple(pattern.replace("?", value) for value in "01")


def masks(pattern):
    return " / ".join("".join(key for i, key in enumerate("xyz")
                              if "1" in row[3*i:3*i+3]) or "-" for row in bounds(pattern))


errors = 0
counts = Counter()
for bits in product("01?", repeat=9):
    pattern = "".join(bits)
    key = full(pattern)
    counts[key] += 1
    errors += key != classify(set(map(observed, bounds(pattern))))

cases = ["110?01100", "0?01?1011", "001000??1", "???0?01??", "0101?0?01", "??0000100",
         "01?10100?", "0??000??0", "??10?1??1", "001001001", "001?00101", "1000?1000"]
task = """Есть три обязательных узла x,y,z. Для каждого достаточно одного замера проекта
нужной версии. Остальные условия выполнены. По каждой истории верни 1 если решение
применимо при любом заполнении, 0 если ни при одном, ? если зависит от неизвестного.
Ответ ровно 12 символов 10? без пробелов."""
notes = {"a": "x y z, по три замера: 1 версия та, 0 другая, ? неизвестно независимо:\n" +
              "\n".join(" ".join(row[k:k+3] for k in (0, 3, 6)) for row in cases),
         "b": "Узлы со своим подходящим замером: если все неизвестные не подошли / если все подошли. "
              "Дефис — нет узлов.\n" + "\n".join(map(masks, cases))}
compare(__file__, task, notes, "".join(map(full, cases)),
        details={"errors": errors, "all_patterns": counts, "distinct_concrete": observed.cache_info().currsize})
