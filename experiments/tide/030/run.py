import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import ConflictError, Store, demo
from continuum_next.ledger import Ledger
from importlib import import_module

api = import_module("experiments.tide.023.run")
claim, witness, play, exit_role = api.claim, api.witness, api.play, api.exit_role


def cues(row):
    return dict(direct=row["support_sources"] > row["counter_sources"],
                supported=row["state"] == "supported")


def casting():
    options = []
    for mode in ("neutral", "required", "rival"):
        scene = [claim("a"), claim("b", "a" if mode == "required" else "",
                                   "a" if mode == "rival" else ""),
                 witness("a", "first"), witness("b", "second")]
        ledger = Ledger()
        ledger.publish(scene, "cast", 1)
        options.append((mode, scene, cues(ledger.assess()["b"])))
    return options


def take(build, target, respond):
    with TemporaryDirectory() as root:
        path = Path(root) / "take.db"
        actor = Store(path, actor="reader")
        if callable(build):
            task = build(path)["task"]
            key = task["id"]
            actor.claim_task(key, expected_revision=task["revision"])
        else:
            key = actor.create_task("Play", "try", "read")["id"]
            actor.claim_task(key, expected_revision=1)
            actor.checkpoint_task(key, "read", "cast", expected_revision=2,
                                  entries=build, release=False)
        packet = actor.handoff(key)
        prediction = respond(packet, target)
        try:
            actor.finish_task(key, "attempt", expected_revision=packet["task"]["revision"],
                              conclusions=[target])
        except ConflictError:
            return prediction, False
        return prediction, True


def lesson(option, policies):
    _, scene, observed = option
    _, answer = take(scene, "b", lambda packet, target: observed[policies[0]])
    return [p for p in policies if observed[p] == answer]


def exam(respond):
    for build, targets in [(demo.scenario, ("clock", "sla")),
                           (demo.export_scenario, ("count", "match", "format"))]:
        for target in targets:
            prediction, answer = take(build, target, respond)
            yield target, prediction, answer


def interactive():
    def ask(packet, target):
        for row in packet["claims"]:
            print(row["id"], row["text"], row["state"], row["requires"])
        return input(f"Примет ли finish_task вывод {target}? [да/нет] ") == "да"

    for target, prediction, accepted in exam(ask):
        print(target, "принят" if accepted else "отвергнут", "верно" if prediction == accepted else "мимо")


if __name__ == "__main__":
    policies = import_module("experiments.tide.029.run").rehearse()
    options = casting()
    disputed = max(options, key=lambda x: len({x[2][p] for p in policies}))
    first = lesson(options[0], policies)
    active = lesson(disputed, policies)

    def predict(packet, target):
        return cues(next(row for row in packet["claims"] if row["id"] == target))

    scores = {"first": 0, "active": 0, "supported": 0}
    answers = {}
    for target, advice, answer in exam(predict):
        answers[target] = answer
        for label, policy in [("first", first[0]), ("active", active[0]), ("supported", "supported")]:
            scores[label] += advice[policy] == answer
    print(json.dumps(dict(scene=disputed[0], first=first, active=active, answers=answers, scores=scores)))
