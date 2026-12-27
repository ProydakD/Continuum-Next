"""Входы обеих групп. Эталон целевой задачи не требуется."""
from itertools import combinations, product
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent
CASES = ["".join(bits) for bits in product("01", repeat=5)]


def order(seed):
    questions = CASES.copy()
    random.Random(seed).shuffle(questions)
    return questions


def distance(rows):
    return sum(a[k] != b[k] for a, b in combinations(rows, 2)
               for k in ("watch", "complete", "moved"))


def tutorials():
    source = json.loads((HERE.parent / "121/result.json").read_text("utf-8"))
    rows = [r for r in source["rows"] if not r["abroad"]]
    options = (p for p in combinations(rows, 4) if sum(r["action"] == "use" for r in p) == 2)
    spread = max(options, key=distance)
    selected = json.loads((HERE.parent / "122/result.json").read_text("utf-8"))
    edges = selected["selected"]["complete"]
    return {"r": edges["recheck"] + edges["use"], "s": spread}


def card(rows, seed):
    examples = sorted(f'{int(r["watch"])}{int(r["complete"])}{int(r["moved"])}'
                      f' → {int(r["action"] == "use")}' for r in rows)
    return """Спрогнозируй ответ Continuum Next 2.7.4 Store.context(for_use=True, strict=True).
1 = action use, 0 = любой иной итог. Все наблюдения подтверждают свои тезисы, не отозваны,
содержат sha256 исходного файла, среда совпадает. Файлы неизменны. У тезиса один источник.
W=1: файл включён в локальный watch, W=0: не включён, иных текущих замеров нет.
C: явное значение complete_basis тезиса. V=0: запрошена исходная версия проекта,
V=1: запрошена другая версия проекта. Иных отличий нет.
Чужие опыты на одиночных тезисах в формате WCV → результат:
""" + "\n".join(examples) + """
Теперь в новой задаче два тезиса A и B с разными файлами. B требует A, других связей нет.
Нужно спрогнозировать ТОЛЬКО результат B. Пять бит на строку: W_A C_A W_B C_B V.
Строки независимы. Верни одну строку ровно из 32 бит ответов в заданном порядке, без пояснений.
""" + "\n".join(order(seed)) + "\n"


if __name__ == "__main__":
    for group, rows in tutorials().items():
        print(group, distance(rows), card(rows, 404).split("результат:\n")[1].split("Теперь")[0])
        for seed in range(404, 407):
            (HERE / f"{group}{seed}.txt").write_text(card(rows, seed), encoding="utf-8", newline="\n")
