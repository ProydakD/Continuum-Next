"""Нижняя граница ошибок на фиксированном мультимножестве реплик."""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.search import _keys

# Слева разрешение сохранить вывод, справа его отсутствие.
pairs = [
    ("Запомнить, нельзя забыть", "Запомнить нельзя, забыть"),
    ("Да, сохраняем.", "Да, сохраняем?"),
    ("Это правило, не пример", "Это пример, не правило"),
    ("Сохрани итог, не черновик", "Сохрани черновик, не итог"),
    ("Не исключай вывод, оставь пример", "Исключай вывод, не оставь пример"),
    ("Ну конечно, запиши", "Ну конечно, запиши"),  # без интонации
    ("Запиши вывод", "Не запиши вывод"),
]


def bound(mode):
    cells = defaultdict(Counter)
    for yes, no in pairs:
        for answer, text in enumerate((no, yes)):
            key = frozenset(_keys(text))
            if mode == "ordered":
                key = key, tuple(re.findall(r"\w+", text))
            if mode == "raw":
                key = text
            cells[key][answer] += 1
    return sum(sum(c.values()) - max(c.values()) for c in cells.values())


print(json.dumps({"utterances": len(pairs) * 2,
                  "minimum_errors": {m: bound(m) for m in ("keys", "ordered", "raw")}}))
