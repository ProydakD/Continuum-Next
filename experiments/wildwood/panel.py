"""Подготовить открытые карточки или пересчитать первые ответы, не вызывая модель."""
import json
from pathlib import Path
import sys


def compare(script, task, notes, truth, *, details=None, positive="1"):
    path = Path(script).resolve().parent
    if len(notes) < 2 or not truth or not truth.isascii():
        raise ValueError("нужны условия и эталон")
    packets = {arm: f"{task.strip()}\n\nПамять предыдущих сессий:\n{note.strip()}\n"
               for arm, note in notes.items()}
    if sys.argv[1:] == ["--cards"]:
        for arm, text in packets.items():
            with (path / f"{arm}.txt").open("x", encoding="utf-8", newline="\n") as out:
                out.write(text)
        return
    answers = json.loads((path / "responses.json").read_text(encoding="utf-8"))
    if answers.keys() != packets.keys():
        raise ValueError("не совпали группы")
    scores = {}
    for arm, packet in packets.items():
        if (path / f"{arm}.txt").read_text(encoding="utf-8") != packet:
            raise ValueError(f"{arm}: изменилась предъявленная карточка")
        actual = answers[arm].strip()
        formatted = len(actual) == len(truth) and actual.isascii()
        row = dict(first=actual, length_ok=formatted, bytes=len(packet.encode("utf-8")))
        if formatted:
            pairs = list(zip(truth, actual, strict=True))
            row["correct"] = sum(a == b for a, b in pairs)
            row["miss"] = [i for i, (a, b) in enumerate(pairs, 1) if a != b]
            if positive is not None:
                row["false_yes"] = sum(a != positive and b == positive for a, b in pairs)
                row["false_no"] = sum(a == positive and b != positive for a, b in pairs)
        else:
            row["correct"] = 0
        scores[arm] = row
    print(json.dumps(dict(truth=truth, n=len(truth), scores=scores, checks=details),
                     ensure_ascii=False))
