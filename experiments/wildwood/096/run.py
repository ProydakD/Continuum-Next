"""Сравнить отбор людей-моделей по числу исключённых ошибочных правил."""
from functools import reduce
from itertools import combinations, product
from operator import or_
import json
import sys

from cabinet import DECKS, EXAM, HERE, cards, competitors, imagined, real, selected


def experiment():
    rules = competitors()
    library = DECKS["a"] + DECKS["b"]
    assert not set(EXAM).intersection(library)
    actual = {word: real(word) for word in library + EXAM}
    hits = {word: sum(1 << i for i, rule in enumerate(rules) if imagined(word, rule) != answer)
            for word, answer in actual.items()}

    def mask(words):
        return reduce(or_, map(hits.get, words), 0)

    def evaluate(words):
        killed = mask(words)
        return {"words": words, "excluded": killed.bit_count(),
                "still_wrong_on_exam": (mask(EXAM) & ~killed).bit_count()}

    options = [{mask(group) for group in combinations(deck, 4)} for deck in DECKS.values()]
    best = max((x | y).bit_count() for x, y in product(*options))
    picks = selected()
    return dict(author=evaluate(picks["a"] + picks["b"]), last=evaluate(DECKS["a"][-4:] + DECKS["b"][-4:]),
                all_examples=evaluate(library), optimal=best, competitors=len(rules),
                mismatch_reference=[w for w in actual if imagined(w, (False,) * 6) != actual[w]])


if __name__ == "__main__":
    for key, text in cards().items():
        path = HERE / (key + ".txt")
        if sys.argv[1:] == ["--cards"]:
            with path.open("x", encoding="utf-8", newline="\n") as out:
                out.write(text)
        elif path.read_text(encoding="utf-8") != text:
            raise ValueError(f"{key}: изменилась карточка")
    if sys.argv[1:] != ["--cards"]:
        print(json.dumps(experiment()))
