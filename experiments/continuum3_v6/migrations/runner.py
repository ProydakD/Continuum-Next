"""Поток назначений и исполнение проб. Каждая ветвь строится заново на копии байтов."""

from hashlib import sha256
import json

from .instrument import paid_trial
from .policy import ARMS, Policy, projection


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(obj):
    return sha256(encode(obj)).hexdigest()


def write_json(path, obj):
    with path.open("xb") as file:
        file.write(encode(obj) + b"\n")


def assign(tasks, path):
    with path.open("xb") as file:
        for task in tasks:
            visible = task["visible"]
            fields = {k: task[k] for k in ("project", "case", "pair", "panel", "cell")}
            row = dict(fields, arms=ARMS, history=digest(visible["links"]), signal=visible["signal"],
                       steps=visible["steps"], visible=digest(visible), commitment=digest(task))
            file.write(encode(row) + b"\n")


def execute(task, arm, recovered, sink):
    visible = task["visible"]
    links, signal = projection(arm, json.loads(recovered), visible["signal"])
    prefix = digest(dict(links=links, signal=signal))
    strategy = Policy(arm, links, signal)
    for i, step in enumerate(visible["steps"]):
        input_hash = digest(dict(prefix=prefix, step=step))
        action = strategy.choose(step)
        # Ветви доступно лишь текущее право и оплаченный ответ, не оценка судьи.
        answer, grade = paid_trial(step, action["first"], task["hidden"]["routes"][step["object"]])
        strategy.observe(step, answer["decision"])
        event = dict(project=task["project"], case=task["case"], step=i, arm=arm,
                     input_hash=input_hash, action=action, result=answer, **grade)
        sink.write(encode(event) + b"\n")
        prefix = digest(dict(input=input_hash, result=answer))
