import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.search import _CONCEPTS

latin = "qwertyuiop[]asdfghjkl;'zxcvbnm,." + chr(96)
russian = "йцукенгшщзхъфывапролджэячсмитьбюё"
swap = str.maketrans(latin + russian, russian + latin)
entries = [(w, i) for i, group in enumerate(_CONCEPTS) for w in group.split()]


def score(mode, physical):
    scores = dict(correct=0, ambiguous=0, absent=0, wrong=0)
    for word, group in entries:
        wrong = word.translate(swap)
        midpoint = len(word) // 2
        query = {"clean": word, "flip": wrong, "collision": word,
                 "half": word[:midpoint] + wrong[midpoint:]}[mode]
        candidates = {query}
        if physical:
            candidates.add(query.translate(swap))
        matches = {i for term, i in entries if term in candidates}
        if mode == "collision" and wrong in candidates:
            matches.add(-1)
        if not matches:
            scores["absent"] += 1
        elif len(matches) > 1:
            scores["ambiguous"] += 1
        else:
            scores["correct" if group in matches else "wrong"] += 1
    return scores


print(json.dumps({mode: {"literal": score(mode, False), "physical": score(mode, True)}
                  for mode in ("clean", "flip", "collision", "half") }))
