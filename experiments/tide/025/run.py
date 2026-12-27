import json
from itertools import combinations
from importlib import import_module

api = import_module("experiments.tide.023.run")
claim, witness, play, exit_role = api.claim, api.witness, api.play, api.exit_role


def ending(scene, moves):
    return play(scene, list(moves))["t"] == "supported"


def cut(scene, moves):
    return [ending(scene, moves[:i] + moves[i + 1:]) for i in range(len(moves))]


def shortest(scene, moves):
    for size in range(len(moves) + 1):
        for subset in combinations(moves, size):
            if ending(scene, subset):
                return subset


def scripts():
    for alternative in (False, True):
        for duplicate in (False, True):
            scene = [claim("p"), claim("r"), claim("t", "p", "r" if alternative else ""),
                     witness("t", "base"), witness("r", "other")]
            moves = [witness("p", "first"), witness("r", "spare")]
            if alternative:
                moves[1] = exit_role("other")
            moves.append(witness("p" if duplicate else "t", "second"))
            yield scene, moves


if __name__ == "__main__":
    lessons = {}
    for scene, move in [([claim("t")], witness("t", "one")),
                        ([claim("t"), witness("t", "one")], witness("t", "two"))]:
        lessons[cut(scene, [move])[0]] = len(shortest(scene, [move]))
    rows = []
    for scene, moves in scripts():
        chosen = [x for x, flag in zip(moves, cut(scene, moves)) if lessons[flag]]
        rows.append(dict(used=len(chosen), optimal=len(shortest(scene, moves)),
                         works=ending(scene, chosen)))
    print(json.dumps(dict(lessons=lessons, exam=rows)))
