import json
from importlib import import_module

api = import_module("experiments.tide.023.run")
claim, witness, play, exit_role = api.claim, api.witness, api.play, api.exit_role


def prune(scene, moves):
    kept = moves.copy()
    for move in moves:
        trial = [x for x in kept if x != move]
        if play(scene, trial)["t"] == "supported":
            kept = trial
    return kept


def seat(rehearsals, moves):
    seats = {}
    for move in moves:
        mask = tuple(tuple(play(scene, [move]).items()) for scene in rehearsals)
        seats.setdefault(mask, move)
    return list(seats.values())


if __name__ == "__main__":
    base = [claim(x) for x in "abc"]
    lessons = [base, base + [witness("b", "solo"), witness("a", "echo")]]
    moves = [witness(x, f"{x}{i}") for x in "abc" for i in range(5)]
    cast = seat(lessons, moves)
    result = {}
    for name, script in [("all", moves), ("seated", cast)]:
        scores = []
        for parents in ["a", "bc", "ac", "abc"]:
            scene = base + [claim("t", parents), witness("t", "final")]
            chosen = prune(scene, script)
            scores.append(len(chosen) == len(parents) and play(scene, chosen)["t"] == "supported")
        calls = (len(moves) * len(lessons) if name == "seated" else 0) + len(scores) * (len(script) + 1)
        result[name] = dict(calls=calls, successes=sum(scores), cast=len(script))
    print(json.dumps(result))
