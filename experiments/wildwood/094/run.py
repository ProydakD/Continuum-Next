"""Записи, источники и реальные результаты note_rank."""
from fractions import Fraction
from pathlib import Path
import sys

from experiments.wildwood.panel import compare

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
from test_270_planning import choose, measurement, packet  # фикстуры проекта

# Одна буква группы — один физический прибор, кратность — число повторов.
CASES = [
    ("+++++++ - -", "+", "++--"),
    ("++ -- +", "+++++++++ -", "+- + +"),
    ("----- + +", "+++- ++", "+ -"),
    ("---", "+++ ------", "+++ + ---- -"),
    ("++- +++ -", "---- ++ --", "++++ +-"),
    ("++ - ----", "++ + -----", "++++++ ----"),
    ("+++---", "+++ +++ -", "----- ++++ ++ +"),
    ("+++++ - ++", "++++++ ++ -", "+ --- +"),
    ("++- ---", "- +++++ ++++-", "------ + + ++-"),
    ("+++++ +-----", "++++ +++ --", "+++++ ++ +-"),
]


def pick(groups):
    def score(i):
        signs = groups[i].replace("!", "")
        return Fraction(1 + signs.count("+"), 2 + len(signs))
    return "ABC"[max(range(3), key=score)]


expanded, chairs, truth, independent, naive = [], [], "", "", ""
reasons = []
for number, group in enumerate(CASES, 1):
    events, tokens, seats = [], [], []
    for method, blocks in zip("abc", group, strict=True):
        ballot = ""
        for device, repeats in enumerate(blocks.split()):
            source = method + str(device)
            for sign in repeats:
                events.append(measurement(method, str(len(events)), hit=sign == "+", source=source))
                tokens.append(source + sign)
            ballot += repeats[0] if len(set(repeats)) == 1 else "!"
        seats.append(ballot)
    live = choose(packet(), packet("past", *events))
    reasons.append(live.get("reason"))
    truth += (live["recommended"] or "X").split("-")[-1].upper()
    independent += pick(seats)
    naive += pick([s.replace(" ", "") for s in group])
    expanded.append(f"{number}: " + " ".join(tokens))
    chairs.append(f"{number}: " + " ".join(seats))

task = """В каждой из 10 историй выбери метод a, b или c. Один прибор — один голос
независимо от повторов. При обоих знаках у прибора голос исчезает. Выигрывает максимум
(число плюсов + 1)/(число учтённых голосов + 2), при равенстве первый по алфавиту.
Ответ только 10 латинских заглавных букв ABC подряд."""
notes = {"a": "Метод, номер прибора внутри метода, знак:\n" + "\n".join(expanded),
         "b": "В трёх столбцах a b c по символу на прибор, ! означает спор:\n" + "\n".join(chairs)}
compare(__file__, task, notes, truth, positive=None,
        details={"reasons": reasons, "per_device": independent, "no_choice": "X", "per_record": naive,
                 "naive_vs_votes": sum(x != y for x, y in zip(naive, independent)),
                 "naive_errors": sum(x != y for x, y in zip(naive, truth))})
