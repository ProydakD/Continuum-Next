"""Сопоставить новый набор комбинаций с наблюдениями проверяющего кода."""
from itertools import product

from continuum_next.applicability import observation_target
from experiments.wildwood.panel import compare


def accept(bits):
    project, env, identity, complete, measured, watch = map(int, bits)
    task = {"version": "now" if project else "old", "delivery": {"watch": bool(watch)}}
    claim = {"id": "test", "complete_basis": bool(complete)}
    evidence = {"source": "bench", "conditions": "local" if env else "ci"}
    if identity:
        evidence["version"] = "v8"
    signals = {("bench", evidence["conditions"]): {"version": "v8"}} if measured else {}
    target, _ = observation_target(task, claim, evidence, signals, version="now",
                                   conditions="local", strict=True)
    return str(int(target is not None))


train = "111000 011000 101000 110000 111100 111001 011110 010110 001110 011100".split()
test = "111010 111101 011111 110011 111111 001011 011010 111011 101111 111110 011101 110110".split()
assert len(set(train + test)) == len(train + test)
task = """Строгий observation_target в Continuum 2.7.4. Для каждой строки предскажи допуск замера (1) или отказ (0).
Шесть бит по порядку: совпала версия проекта; совпала среда; у источника есть версия;
заявлены полные основания; у watch есть свежий замер этой версии источника в среде записи;
политика требует watch. Если версия источника отсутствует, свежий замер имеет известную версию.
Иных препятствий нет. Ответь только строкой из 12 бит, по порядку:
""" + " ".join(test)
notes = {
    "a": "Нужны та же среда и идентичность источника. При требовании watch нужен совпадающий замер. "
         "Полные основания заменяют совпадение версии проекта обязательным совпадающим замером; "
         "для неполных оснований версия проекта должна совпасть.",
    "b": " ".join(f"{row}:{accept(row)}" for row in train),
}
grid = ["".join(row) for row in product("01", repeat=6)]
compare(__file__, task, notes, "".join(map(accept, test)),
        details={"train": len(train), "allowed_grid": [row for row in grid if accept(row) == "1"]})
