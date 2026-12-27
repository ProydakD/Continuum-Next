"""Предсказания о recommend. При повторе не обращаемся к модели."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_270_planning import choose, measurement, packet, plan, policy, withdraw

ASK = """Не заглядывая в исходники, спрогнозируй первое предложение рекомендателя Continuum Next 2.7.4 (поле recommended).
Независимые ситуации. Есть три гипотезы a,b,c. Текущая задача: опыты A,B,C в этом порядке, каждый разделяет свою гипотезу от остальных, стоимость 2, время 4, риск 1. Цель note_rank, карта связывает каждый опыт с одноимённым методом у донора. Области, условия и версия совпадают. В строках перечислена только история ДОНОРА, если не сказано иначе. + означает подтверждённое попадание, − промах; источники разные, если не указано иное. Меняется только указанное. X означает нет предложения.
Ответ ровно из 16 букв ABCX в порядке строк, затем через пробел четыре номера строк в этой же нумерации, где в первую очередь хочешь перепроверить СЕБЯ, через запятую. Пример формата (произвольный): XCXAAABCBBCCCAAB 3,8,9,10. Без пояснений.
"""
TEXT = [
    "B+.",
    "C+, но у C текущей задачи стоимость 4.",
    "A−, B−, у C текущей задачи риск 5.",
    "B+ и B− на одном источнике.",
    "C+ и C+ на одном источнике; B+ на другом.",
    "Опыт A у текущей задачи стоит 5, длится 1. Истории нет.",
    "B+, но указана цель score вместо note_rank.",
    "B+, но область донора другая.",
    "C+, но другая область у текущей задачи, не у донора (карта прежняя).",
    "B+, но попытка отозвана, само наблюдение не отозвано.",
    "B+ и B− на разных источниках у одного донора.",
    "A завершился с технической ошибкой у донора; B−.",
    "C+; ограничение max_seconds=3.",
    "B+, но в карте B донора — посторонний метод.",
    "У текущей задачи B за 1 секунду, C за 3; донор C+.",
    "B−, C−, A− на разных источниках; max_risk=1.",
]
RANGE = range(16)
ORDERS = {k: [(start + step * i) % 16 for i in RANGE]
          for k, start, step in [("p", 0, 1), ("q", 9, 7), ("r", 15, -3)]}


def question(order):
    return ASK + "".join(f"{i}. {TEXT[j]}\n" for i, j in enumerate(order, 1))


def ground():
    def case(names="", *, same=False, scope="records", current=None, events=None, **options):
        if events is None:
            events = [measurement(name.lower(), str(i), hit=name.isupper(),
                                  source="s" if same else None) for i, name in enumerate(names)]
        result = choose(current or packet(), packet("past", *events, scope=scope), **options)
        return (result["recommended"] or "X")[-1].upper()

    def changed(**kw):
        return packet(designs=[plan(h, **kw.get(h, {})) for h in "abc"])

    other = policy("past")
    other["bindings"][-2]["method"] = "stranger"
    return "".join([
        case("B"), case("C", current=changed(c=dict(cost=4))),
        case("ab", current=changed(c=dict(risk=5))), case("Bb", same=True),
        case(events=[measurement("c", "1", source="s"), measurement("c", "2", source="s"),
                     measurement("b", "3")]),
        case(current=changed(a=dict(seconds=1, cost=5))), case("B", objective="score"),
        case("B", scope="else"), case("C", current=packet(scope="else")),
        case(events=[measurement("b", "1"), [withdraw("try-1")]]),
        case("Bb"), case(events=[measurement("a", "1", status="failed"),
                                 measurement("b", "2", hit=False)]),
        case("C", max_seconds=3), case("B", policy=other),
        case("C", current=changed(b=dict(seconds=1), c=dict(seconds=3))),
        case("bca", max_risk=1),
    ])


def score():
    reference = ground()
    rows = json.loads((HERE / "responses.json").read_text(encoding="utf-8"))
    errors, asks = {}, {}
    for who, order in ORDERS.items():
        assert sorted(order) == list(RANGE)
        assert question(order) == (HERE / f"{who}.txt").read_text(encoding="utf-8")
        answer, picks = rows[who].split()
        assert len(answer) == 16 and set(answer) <= set("ABCX")
        ids = [int(x) - 1 for x in picks.split(",")]
        assert len(ids) == len(set(ids)) == 4 and set(ids) <= set(RANGE)
        errors[who] = {j for i, j in enumerate(order) if answer[i] != reference[j]}
        asks[who] = {order[i] for i in ids}
    details = {}
    totals = dict(mail=0, requested=0, first=0, uniform=0)
    for who, misses in errors.items():
        others = [x for x in ORDERS if x != who]
        rank = sorted(RANGE, key=lambda j: (
            -sum(j in errors[x] for x in others),
            -sum(j in errors[x] - asks[x] for x in others), j))
        delivered = set(rank[:4])
        scores = dict(mail=len(misses & delivered), requested=len(misses & asks[who]),
                      first=len(misses & set(range(4))), uniform=len(misses) / 4)
        for key in scores:
            totals[key] += scores[key]
        details[who] = dict(scores=scores, errors=sorted(i+1 for i in misses),
                            mail=sorted(i+1 for i in delivered), ask=sorted(i+1 for i in asks[who]))
    return dict(reference=reference, details=details, total=totals)


if __name__ == "__main__":
    if sys.argv[1:] == ["--cards"]:
        for name, permutation in ORDERS.items():
            (HERE / f"{name}.txt").write_text(question(permutation), encoding="utf-8", newline="\n")
        print(ground())
    else:
        print(json.dumps(score()))
