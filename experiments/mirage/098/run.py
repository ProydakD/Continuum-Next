"""Интерпретатор масок. Все комбинации — запросы к одной функции."""
from itertools import product
from pathlib import Path
import json
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from continuum_next.applicability import observation_target


HEADER = """Составь булеву программу для предсказания поведения фильтра одного наблюдения observation_target в Continuum Next 2.7.4. Строгий режим, цель (среда, версия проекта) известна, версия источника указана. Считай, что прочих препятствий нет.
Семь битов слева направо означают: среда совпала; происхождение не разрешено; активен watch; есть точный текущий замер; основание полное; версия проекта совпала; источник соответствует назначенному для тезиса. Это независимые входы.
"""
FOOTER = """
Верни только список из 1–6 масок допуска через пробел. Каждая маска — 7 символов из 0,1,* в порядке семи битов. * = неважно. Достаточно совпадения хотя бы с одной маской, иначе отказ. Никаких пояснений.
"""
NAMES = "conditions_match, origin_unresolved, watch, measured, complete_basis, version_match, source_match"
CUES = {
    "j": NAMES,
    "k": ("must_match_env, block_unresolved, watch_requires_measure, measure_matches, "
          "measure_instead_of_version, version_matches, must_match_source"),
    "l": NAMES + """
Всегда требуй совпадения среды и назначенного источника, запрещай неразрешённое происхождение.
Если включён watch, нужен точный текущий замер. Независимо от watch, для полного основания требуй этот замер вместо совпадения версии проекта. Для неполного основания требуй совпадения версии проекта.""",
}


def truth(bits):
    env, unresolved, watch, measured, complete, revision, source_ok = bits
    task = dict(delivery=dict(watch=watch, sources={"c": "s" if source_ok else "other"}))
    claim = dict(id="c", origin_unresolved=unresolved, complete_basis=complete)
    obs = dict(source="s", claim="c", conditions="dev" if env else "lab",
               version="file:3", project_version="v2" if revision else "v1")
    readings = {("s", obs["conditions"]): {"version": "file:3"}} if measured else {}
    target, reason = observation_target(task, claim, obs, readings, version="v2",
                                        conditions="dev", strict=True)
    assert (target is not None) == (reason is None)
    return target is not None


def check(answers):
    table = {"".join(str(int(b)) for b in bits): truth(bits)
             for bits in product([False, True], repeat=7)}
    result = {}
    for key, cue in CUES.items():
        assert (HERE / f"{key}.txt").read_text(encoding="utf-8") == HEADER + cue + FOOTER
        masks = answers[key].split()
        if not (1 <= len(masks) <= 6 and all(re.fullmatch("[01*]{7}", m) for m in masks)):
            result[key] = {"invalid": True}
            continue

        def match(row):
            return any(all(symbol in ("*", bit) for symbol, bit in zip(mask, row))
                       for mask in masks)

        wrong = [row for row in table if match(row) != table[row]]
        result[key] = dict(cue_bytes=len(cue.encode()), wrong=len(wrong),
                           false_allow=sum(not table[row] for row in wrong),
                           missed=sum(table[row] for row in wrong), examples=wrong[:5])
    return dict(cases=len(table), allowed=sum(table.values()), scores=result)


if __name__ == "__main__":
    if sys.argv[1:] == ["--cards"]:
        for name, cue in CUES.items():
            (HERE / f"{name}.txt").write_text(HEADER + cue + FOOTER, encoding="utf-8", newline="\n")
    else:
        print(json.dumps(check(json.loads((HERE / "responses.json").read_text("utf-8")))))
