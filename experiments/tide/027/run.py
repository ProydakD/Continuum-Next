import json
from importlib import import_module

stage_api = import_module("experiments.tide.021.run")
stage, act, live = stage_api.stage, stage_api.act, stage_api.live


def frames(verb, delay, duration, repeat):
    with stage() as (a, b, clock):
        key = a.create_task("Film", "reconstruct", "go")["id"]
        act(a, key, "take", 1)
        if repeat:
            act(a, key, "keep", 2)
        first = live(b, key)
        rev = first["revision"]
        clock.return_value += delay
        act(a, key, verb, rev, duration)
        last = live(b, key)
        fields = tuple(sorted(k for k in first if first[k] != last[k]))
        diff = b.task_diff(key, from_revision=rev, to_revision=rev + 1)
        return fields, tuple(diff["journal_actions"])


if __name__ == "__main__":
    verbs = ("keep", "renew")
    training = {v: frames(v, 20, 600, False) for v in verbs}
    scores = [0, 0]
    collisions = 0
    for delay, duration in [(5, 30), (10, 900), (40, 100)]:
        exam = {v: frames(v, delay, duration, True) for v in verbs}
        collisions += exam["keep"][0] == exam["renew"][0]
        for i in range(2):
            lessons = {signature[i]: v for v, signature in training.items()}
            scores[i] += sum(lessons.get(sig[i]) == v for v, sig in exam.items())
    print(json.dumps(dict(training=training, exact=scores, collisions=collisions)))
