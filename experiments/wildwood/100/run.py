"""Сверка квитанций на четырёх программах лаборатории."""
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from experiments.wildwood.panel import compare
from witness import Book, FIELDS

snapshot = import_module("experiments.wildwood.099.stage").snapshot
HERE = Path(__file__).parent
CLIENTS = (22, 33, 49, 64)
cards_only = sys.argv[1:] == ["--cards"]


def read_receipt(number):
    with tempfile.TemporaryDirectory() as work:
        script = Path(work) / "experiments" / "wildwood" / str(number) / "run.py"
        script.parent.mkdir(parents=True)
        script.write_text(snapshot(number, "run.py"), encoding="utf-8")
        raw = subprocess.check_output(
            [sys.executable, "-B", "-X", "utf8", str(HERE / "witness.py"), str(script),
             "cards" if cards_only else "full"], timeout=100)
        details = json.loads(raw)
    if details.pop("baseline") != json.loads(snapshot(number, "result.json")):
        raise ValueError(f"{number}: с исходной записью нет совпадения")
    return details


def grade(mask, actual):
    return {"reruns": mask.count("1"),
            "miss": sum(x < y for x, y in zip(mask, actual, strict=True)),
            "extra": sum(x > y for x, y in zip(mask, actual, strict=True))}


with ThreadPoolExecutor(max_workers=2) as pool:
    records = dict(zip(CLIENTS, pool.map(read_receipt, CLIENTS), strict=True))

stories, receipts, bits, literals, oracle = [], [], "", "", ""
for n, row in records.items():
    text = snapshot(n, "run.py")
    log = json.loads(snapshot(n, "record.json"))
    stories.append(f"{n}: {log['title']}. {log['summary']}")
    receipts.append(f"{n}: " + ", ".join(sorted(set(row["read"]) & set(FIELDS))))
    for field in FIELDS:
        literals += str(int(f'"{field}"' in text or f"'{field}'" in text))
        bits += str(int(field in row["read"]))
        oracle += str(int(row["outcomes"].get(field) != "same"))

task = """Лабораторный отчёт recommend потеряет ровно один ключ. Что из опытов перепроверить?
Для каждой строки и каждого поля по порядку верни 1 если результат может измениться или
скрипт сломается, иначе 0. Пропуски опасны, ненужные проверки дороги. Ответ только
32 бита подряд, без пробелов. Строки 22 33 49 64. Поля: """ + ", ".join(FIELDS)
notes = {"a": "\n".join(stories),
         "b": "Какие из этих ключей запрашивались на прошлом запуске ([]/get/in):\n" + "\n".join(receipts)}

reads = set()
book = Book({"recommended": "a", "ranked": [1]}, reads)
# Копирование всего словаря не вызывает ни одного из перехватчиков.
before = json.dumps(book.copy())
after = json.dumps({"ranked": [1]})
details = {"runs": records, "receipt": bits, "literal": literals,
           "silent_copy": {"changed": before != after, "keys_read": sorted(reads)},
           "costs": {name: grade(mask, oracle) for name, mask in
                     [("call", "1" * len(oracle)), ("literal", literals), ("receipt", bits)]}}
compare(__file__, task, notes, oracle, details=details)
