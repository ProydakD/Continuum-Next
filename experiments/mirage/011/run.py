import json
from itertools import combinations

# Синтетические карточки: понимающий все слова справа получает термин слева.
ru = {"условия": {"стенд"}, "наблюдение": {"условия", "source"},
      "вывод": {"наблюдение", "claim"}, "основание": {"basis"}}
en = {"source": {"file"}, "claim": {"scope"}, "basis": {"основание"},
      "action": {"вывод", "version"}}
seeds = ["стенд", "file", "scope", "version", "наблюдение", "claim", "вывод", "source"]


def read(start, *decks):
    known = set(start)
    rounds = 0
    while True:
        new = {term for deck in decks for term, req in deck.items() if req <= known} - known
        if not new:
            return known, rounds
        known.update(new)
        rounds += 1


scores = {}
for size in range(1, 6):
    row = dict(cases=0, independent=0, meeting=0, alternating=0, circular=0, max_rounds=0)
    for start in combinations(seeds, size):
        first = read(start, ru)[0] | read(start, en)[0]
        once = read(first, ru)[0] | read(first, en)[0]
        both, rounds = read(start, ru, en)
        row["cases"] += 1
        row["independent"] += "action" in first
        row["meeting"] += "action" in once
        row["alternating"] += "action" in both
        row["circular"] += "basis" in both
        row["max_rounds"] = max(row["max_rounds"], rounds)
    scores[size] = row
print(json.dumps(scores))
