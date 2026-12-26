"""Прогноз контакта с кодом до появления динамической трассы."""
import json
import sys

from experiments.wildwood.panel import compare
from stage import TARGETS, measure, program, snapshot

notes, casts, direct = [], [], ""
for number, target in TARGETS.items():
    record = json.loads(snapshot(number, "record.json"))
    notes.append(f"{number}: {record['title']}. {record['summary']}")
    imported = program(number)
    cast = "; ".join(k + ":" + ",".join(v) for k, v in imported.items())
    casts.append(f"{number}: {cast}")
    direct += str(int("continuum_next." + target.split(".")[0] in imported))

task = """Для каждой пары опыт:модуль.функция угадай: при запуске опыта действительно вошли
хотя бы раз в указанную функцию Python из continuum_next (1) или нет (0)? У методов имя
класса пропущено. Считаем и непрямые вызовы. Ответ только 12 бит по порядку.\n"""
task += " ".join(f"{n}:{f}" for n, f in TARGETS.items())
memory = {"a": "\n".join(notes), "b": "Из каких модулей что импортировали:\n" + "\n".join(casts)}
if sys.argv[1:] == ["--cards"]:
    compare(__file__, task, memory, "0" * len(TARGETS))
else:
    traces = {n: measure(n) for n in TARGETS}
    truth = "".join(str(int(f in traces[n])) for n, f in TARGETS.items())
    compare(__file__, task, memory, truth, details={
        "module": direct, "correct": sum(x == y for x, y in zip(direct, truth)),
        "missed": [n for n, x, y in zip(TARGETS, direct, truth) if x == "0" and y == "1"],
        "scoped": {str(n): sorted(set(TARGETS.values()) & trace) for n, trace in traces.items()}})
