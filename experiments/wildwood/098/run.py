"""В прогонах меняются пять параметров доверенного локального интерпретатора."""
from functools import lru_cache
from itertools import product
from pathlib import Path
import sys
from unittest.mock import patch

from continuum_next.ledger import Ledger
from continuum_next.planning import recommend
from experiments.wildwood.panel import compare

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
from test_270_planning import TARGET, choose, measurement, packet, plan
from test_274_cursor import rows

designs = [plan("a", id=f"probe-{i:03d}") for i in range(90)]
groups = [designs[i:i + 20] for i in range(0, len(designs), 20)]
large = packet("now", *groups)
empty = Ledger().packet(dict(id="now", workspace="lab", revision=1, head="seed"))
history = packet("old", *(measurement("b", str(n)) for n in range(32)))
small = packet()
tests = ["tiny", "many", "empty", "change", "history"]


@lru_cache(maxsize=600)
def read(name, changed, offset=0, stamp=None, whole=False):
    with patch("continuum_next.planning_report._LIMIT", 10 ** 7 if whole else 4400):
        options = dict(offset=offset, snapshot=stamp)
        if name == "empty":
            return recommend(empty, **TARGET, history=[], **options)
        if name == "history":
            return choose(large, history, compare_history=True, **options)
        return choose(small if name == "tiny" or changed else large, **options)


def trial(name, bits):
    bind, by_rank, take_all, stop_early, discard = map(int, bits)
    expected = list(rows(read(name, name == "change", whole=True)))
    seen = []
    pos, snapshot = 0, None
    changed = False
    for _ in range(80):
        try:
            page = read(name, changed, pos, snapshot)
        except ValueError as exc:
            if "planning snapshot changed" not in str(exc):
                if "offset requires a snapshot" not in str(exc):
                    raise
                return "no_snapshot"
            if discard:
                seen.clear()
            pos, snapshot = 0, None
            continue
        seen.extend(row for row in rows(page) if take_all or row[0] == "ranked")
        if page["next_offset"] is None or (stop_early and not page["ranked"]):
            if seen == expected:
                return "ok"
            return "extra" if len(seen) > len(expected) else "different"
        changed = name == "change"
        snapshot = page["snapshot"] if bind else None
        pos = pos + len(page["ranked"]) if by_rank else page["next_offset"]
    return "stalled"


programs = ["".join(bits) for bits in product("01", repeat=5)]
runs = {prog: {name: trial(name, prog) for name in tests} for prog in programs}
survivors = [bits for bits in programs if set(runs[bits].values()) == {"ok"}]
task = """Собери пятибитовый клиент Continuum recommend. Нужны все строки каждого раздела ровно один раз
с одного актуального снимка. При смене данных продолжай с первой страницы новой выдачи.
Выбери 0 или 1 на позицию, верни подряд 5 бит:
1) Переносить snapshot в продолжении? 1 да, 0 нет.
2) Следующая позиция: 1 прибавить длину ranked, 0 взять next_offset.
3) Собрать 1 все разделы, 0 только ranked.
4) При пустом ranked и непустом next_offset: 1 финиш, 0 ещё читать.
5) При отказе из-за смены снимка: 1 очистить буфер, 0 дописывать к старому."""
notes = {"a": "Учебный упрощённый успешный запуск: offset 0 → ranked=[P,Q], next_offset=null. Сдано [P,Q].",
         "b": "Учебные отказы. Без снимка запрос offset 2 отклонён. При пустом ranked пропали хвостовые "
              "observations. После перезапуска нашли в ответе строку от старой версии."}

# Одностраничный учебный диалог A не различает программы. B исключает
# отсутствие снимка, сбор одних ranked, преждевременное завершение и старый буфер.
summary = {"one_page_ranked_only": len(programs),
           "negative_constraints": sum(s[0] == s[2] == s[4] == "1" and s[3] == "0" for s in programs),
           "survivors": survivors, "tests": tests,
           "totals": {n: len(list(rows(read(n, False, whole=True)))) for n in tests}}
if sys.argv[1:] != ["--cards"]:
    import json
    answers = json.loads(Path(__file__).with_name("responses.json").read_text(encoding="utf-8"))
    summary["execution"] = {key: runs.get(code, "invalid") for key, code in answers.items()}
assert "10101" in survivors
compare(__file__, task, notes, "10101", details=summary, positive=None)
