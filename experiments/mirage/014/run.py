import json
from itertools import permutations

# В закрытой модели есть только две позиции, без нейтрального отношения.
active = {True: "подтверждает", False: "не подтверждает"}
passive = {True: "is not contradicted by", False: "is contradicted by"}


def parse(line):
    a, *verb, b = line.split()
    phrase = " ".join(verb)
    if phrase in active.values():
        return a, phrase == active[True], b
    if phrase in passive.values():
        return b, phrase == passive[True], a
    return None


def trial(mode, event):
    result = dict(correct=0, silent=0, refused=0)
    for a, b in permutations("ABC", 2):
        for stance in (True, False):
            front = f"{a} {active[stance]} {b}"
            back = f"{b} {passive[stance]} {a}"
            lines = {"one": [front], "twice": [front, front], "voices": [front, back]}[mode]
            if event == "lose_negation":
                lines = [line.replace("не ", "").replace(" not ", " ") for line in lines]
            if event == "first_flip":
                lines[0] = f"{a} {active[not stance]} {b}"
            if event == "swap":
                lines = [line.translate(str.maketrans(a+b, b+a)) for line in lines]
            readings = {parse(line) for line in lines}
            if len(readings) != 1 or None in readings:
                result["refused"] += 1
            else:
                result["correct" if (a, stance, b) in readings else "silent"] += 1
    return result


print(json.dumps({mode: {event: trial(mode, event)
                        for event in ("clean", "lose_negation", "first_flip", "swap")}
                  for mode in ("one", "twice", "voices")}))
