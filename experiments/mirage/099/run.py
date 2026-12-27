"""Две половины каталога. Не используем имена файлов и идентификаторы при выборе."""
import json
from pathlib import Path
import random
import re
import sys

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parents[2] / "examples"
INSTRUCTIONS = """У тебя одна сторона бюро находок, у незнакомца другая. У одного — записи, у другого — запросы. По каждой строке подбери два независимых способа встретиться ровно на том же ключе, что выберет партнёр с подходящей по смыслу строкой:
1. У какого одного предмета на столе встретитесь? A ключ, B сито, C домино, D ящик, E мост, F монета, G дверь, H вилка, I печать, J компас, K конверт, L лестница, M кубик льда, N чемодан, O пружина, P карандаш, Q песочные часы, R линейка, S верёвка, T лампочка, U ножницы, V ластик, W телефон, X гиря, Y зеркало, Z колесо.
2. Каким одним обычным английским словом обозначить реальную тему, не метафору? Не более 16 латинских букв, строчными.
Предметы и слова могут повторяться. Верни ровно по одному ответу на строку в данном порядке через пробел, например A:alpha B:beta C:gamma. Без нумерации, без пояснений.
"""


def build():
    docs, asks = [], []
    for source in ("search-cases", "search-transfer"):
        fixture = json.loads((EXAMPLES / (source + ".json")).read_text(encoding="utf-8"))
        keys = {key for key, *_ in fixture["tasks"]}
        docs += [(source, key, title + ". " + body) for key, title, body in fixture["tasks"]]
        asks += [(source, key, text) for text, key in fixture["queries"] if text not in keys]
        asks += [(source, None, text) for text in fixture.get("unrelated", [])]
    random.Random(231).shuffle(docs)
    random.Random(106).shuffle(asks)
    return {"a": docs, "b": asks}


def card(rows):
    return INSTRUCTIONS + "".join(f"{i}. {text}\n" for i, (_, _, text) in enumerate(rows, 1))


def terms(text):
    return set(re.findall(r"\w+", text.lower()))


def score(data, replies):
    for side, rows in data.items():
        assert (HERE / f"{side}.txt").read_text(encoding="utf-8") == card(rows)
        tokens = replies[side].split()
        assert len(tokens) == len(rows) and all(re.fullmatch("[A-Z]:[a-z]{1,16}", t) for t in tokens)
        data[side] = [row + tuple(token.split(":")) for row, token in zip(rows, tokens)]
    out = {}
    for label, field in [("words", 2), ("object", 3), ("english", 4)]:
        trials = []
        for i, (src, gold, *features) in enumerate(data["b"], 1):
            query = features[field - 2]
            hits = {}
            for row in data["a"]:
                if row[0] != src:
                    continue
                key = row[field]
                hits[row[1]] = len(terms(key) & terms(query)) if field == 2 else int(key == query)
            best = max(hits.values())
            winners = [doc for doc, value in hits.items() if value == best and best]
            answer = winners[0] if len(winners) == 1 else None
            if answer is not None:
                status = "hit" if answer == gold else "wrong"
            else:
                status = "miss" if gold else "rejected"
            trials.append(dict(number=i, panel=src, gold=gold, chosen=answer, status=status))
        counts = {s: sum(t["status"] == s for t in trials)
                  for s in ("hit", "wrong", "miss", "rejected")}
        size = sum(len(row[field].encode()) for side in data.values() for row in side)
        out[label] = dict(counts=counts, bytes=size, trials=trials)
    return out


if __name__ == "__main__":
    data = build()
    if sys.argv[1:] == ["--cards"]:
        for name, rows in data.items():
            (HERE / f"{name}.txt").write_text(card(rows), encoding="utf-8", newline="\n")
            print(name, len(rows))
    else:
        print(json.dumps(score(data, json.loads((HERE / "responses.json").read_text("utf-8")))))
