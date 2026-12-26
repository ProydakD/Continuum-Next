"""Восстановление адреса позиции из швов предыдущих снимков."""
from collections import Counter
from itertools import pairwise

from continuum_next.planning_report import explain
from experiments.wildwood.panel import compare

# Кодировочная таблица не отсортирована по порядку групп.
NAMES = dict(A="warnings", B="remaining_hypotheses", C="attempts", D="hypothesis_states",
             E="ranked", F="observations", G="excluded_hypotheses", H="skipped")


def tape(counts):
    result = {name: [{"id": str(i)} for i in range(count)]
              for name, count in zip(NAMES.values(), counts, strict=True)}
    result["hypothesis_states"] = {str(i): "active" for i in range(counts[3])}
    observations = result.pop("observations")
    page = explain(result, observations, 0, "test")
    assert page["next_offset"] is None
    symbols = {v: k for k, v in NAMES.items()}
    return "".join(symbols[k] * n for k, n in page["totals"].items())


def reconstructions(edges):
    def extend(prefix, left):
        if not left:
            return 1
        return sum(extend(prefix + ch, left - {ch}) for ch in sorted(left)
                   if all(v != ch or u in prefix for u, v in edges))
    return extend("", set(NAMES))


sources = [tape(row) for row in [(4, 3, 5, 6, 3, 5, 3, 7), (0, 3, 7, 0, 4, 2, 1, 5)]]
seams = sorted({(x, y) for row in sources for x, y in pairwise(row) if x != y})
cases = [
    ((0, 3, 5, 1, 0, 1, 2, 1), (0, 5, 6, 10)),
    ((2, 0, 0, 4, 1, 5, 1, 2), (1, 3, 6, 10)),
    ((4, 1, 3, 0, 3, 1, 4, 0), (2, 3, 10, 15)),
]
truth = ""
lines = []
for counts, indexes in cases:
    row = tape(counts)
    assert Counter(row) == Counter(dict(zip(NAMES, counts)))
    truth += "".join(row[i] for i in indexes)
    lines.append(f"{counts} -> {indexes}")
task = """Выгрузка отчёта. Категории A B C D E F G H идут сплошными блоками в постоянном
неизвестном порядке. Слева размеры по алфавиту, справа индексы с нуля в общей ленте.
Какие буквы там стоят? Ответь 12 заглавными латинскими буквами подряд, по строкам.
""" + "\n".join(lines)
notes = {"a": "Прежние ленты:\n" + "\n".join(sources),
         "b": "Встреченные стыки слева направо: " + " ".join(x + y for x, y in seams)}
compare(__file__, task, notes, truth, positive=None,
        details={"orders": reconstructions(seams), "orders_after_loss": {
            a + b: reconstructions(set(seams) - {(a, b)}) for a, b in seams}})
