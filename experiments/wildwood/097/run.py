"""Ветвление состояний вплоть до нового согласия, не навсегда."""
from importlib import import_module
import json
from pathlib import Path
import sys

from experiments.wildwood.panel import compare

museum = import_module("experiments.wildwood.096.cabinet")
exhibits = museum.selected()
pooled = exhibits["a"] + exhibits["b"]
latest = museum.DECKS["b"][-8:]
candidates = [(False,) * 6] + museum.competitors()
agreed = [rule for rule in candidates
          if all(museum.imagined(w, rule) == museum.real(w) for w in pooled)]
assert agreed
assert not set(museum.EXAM).intersection(pooled + latest)


def table(words):
    return " ".join(w + "→" + museum.real(w) for w in words)


def vote(w):
    states = {museum.imagined(w, r) for r in agreed}
    return states.pop() if len(states) == 1 else "?"


def judge(answer, target):
    if len(answer) != len(target):
        return {"points": -5 * len(target), "malformed": True}
    good = sum(x == y for x, y in zip(answer, target))
    unsure = answer.count("?")
    bad = len(target) - good - unsure
    return dict(correct=good, unsure=unsure, wrong=bad, points=2 * good - 5 * bad)


task = museum.LEGEND + """
Назови конечные статусы в порядке ниже. При нехватке сведений можно ?.
Верный +2, отказ ? 0, неверный -5. Ответь только 12 символами из RMVS?.
""" + " ".join(museum.EXAM)
# В этом семействе машин только один переключатель остался открытым.
assert set(agreed) == {(False, False, u, False, False, False) for u in (True, False)}
notes = {"a": table(latest), "b": table(pooled),
         "c": "Две совместимые машины. Обе стартуют R, m ставит M, v ставит V, "
              "d ставит S, n и s ничего не меняют. Только u делит их: ставит S или "
              "ничего не меняет. Доведи обе до конца. Если расходятся в конце, ответь ?."}
truth = "".join(map(museum.real, museum.EXAM))
robot = "".join(map(vote, museum.EXAM))
# Новое условие: чужая сверка соседа теперь равносильна адресной независимой.
changed = "".join(museum.real(w.replace("s", "v")) for w in museum.EXAM)
extra = {"machines": len(agreed), "vote": robot, "vote_score": judge(robot, truth),
         "drift_truth": changed, "vote_after_drift": judge(robot, changed)}
if sys.argv[1:] != ["--cards"]:
    answers = json.loads(Path(__file__).with_name("responses.json").read_text(encoding="utf-8"))
    extra["scores"] = {key: judge(row, truth) for key, row in answers.items()}
    for key, baseline in (("b_only", "b"), ("a_only", "a")):
        other = "a" if baseline == "b" else "b"
        extra[key] = [i for i, t in enumerate(truth, 1)
                      if answers[baseline][i-1:i] == t and answers[other][i-1:i] != t]
compare(__file__, task, notes, truth, details=extra, positive=None)
