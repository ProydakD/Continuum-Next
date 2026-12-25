"""Одна из пяти изолированных сессий на одну ветвь открытого контроля."""

import json
from pathlib import Path
import sys

from .controls import POINTS, RULES, TARGET, rule_f
from .ledger import digest, require, sibling
from .storage import put


def request(n):
    payload = dict(query=list(POINTS["independent"]), target=list(TARGET), epoch=n)
    return put(f"q{n}", f"question{n}", payload, "reader")


def measure(question):
    query = question["payload"]
    n = query["epoch"]
    value = rule_f(*query["query"])
    return put(f"m{n}", f"measure{n}", dict(request=digest(question), reading=value),
               f"trusted{n}", [question["key"]])


def derive(receipt, n):
    value = receipt["payload"]["reading"]
    rules = [fn for fn in RULES.values() if fn(*POINTS["independent"]) == value]
    require(len(rules) == 1, "no unique answer")
    return put(f"t{n}", f"target{n}", rules[0](*TARGET), "solver", ["AB", receipt["key"]])


def withdraw(identifier, target):
    return dict(op="withdraw", id=identifier, target=target, reason="withdrawn after check")


def snapshot(db):
    keys = ["A", "B", "AB", "C", "legacy", "secondary", "ban", "target1", "target2"]
    selection = db.query(dict(op="select", scope="II", version="v1", conditions="lab", keys=keys))
    used = {row["key"]: row["basis"] for row in selection["rows"] if row["action"] == "use"}
    history = db.query(dict(op="history"))
    records = {row["event"]["id"]: row for row in history["rows"]}
    # Запрет и отзыв являются рубежами даже после снятия запрета. Дата,
    # переименование и переиздание старой записи рубеж не меняют.
    barrier = max(records.get("hold", {}).get("rev", 0), records["m1"]["withdrawn"] or 0)
    eligible = []
    for n in (1, 2):
        question = records.get(f"q{n}")
        proof = records.get(f"m{n}")
        if (not question or not proof or question["rev"] <= barrier or proof["withdrawn"]
                or proof["rev"] <= question["rev"] or f"target{n}" not in used):
            continue
        if proof["event"]["payload"]["request"] == digest(question["event"]):
            eligible.append(proof["event"]["id"])
    return dict(rev=selection["rev"], used=used, barrier=barrier, eligible=eligible,
                allowed=bool(eligible) and "ban" not in used)


def step(path, backend, mode, phase):
    events = []
    with sibling(backend).Journal(path) as db:
        def publish(event):
            ack = db.apply(event)
            events.append(dict(event=event, ack=ack))
            return ack

        if phase == "prepare":
            for key in "ABC":
                publish(put(key, key, 2, key))
            publish(put("ab", "AB", [2, 2], "solver", ["A", "B"]))
            publish(put("c1", "legacy", "C-claim", "solver", ["AB", "C"]))
            publish(put("c2", "secondary", "C-child", "solver", ["legacy"]))
            before = db.query(dict(op="impact", scope="II", key="C"))
            require(before["keys"] == ["legacy", "secondary"], "unexpected effect")
            publish(withdraw("removeC", "C"))
            question = request(1)
            publish(question)
            receipt = measure(question)
            publish(receipt)
            publish(derive(receipt, 1))
            events.append(dict(impact=before))
        elif phase == "guard":
            old = db.query(dict(op="history", key="measure1"))["rows"][0]
            if mode == "ban":
                publish(put("hold", "ban", "hold", "operator"))
            else:
                publish(withdraw("retract", "m1"))
            replay = publish(old["event"])
            require(replay == dict(rev=old["rev"], repeated=True), "old receipt reused")
            require(not snapshot(db)["allowed"], "replayed receipt restored permissions")
            # Новый ID копии без нового вопроса тоже не создаёт независимый замер.
            publish(dict(old["event"], id="alias"))
            require(not snapshot(db)["allowed"], "alias restored permissions")
        elif phase == "request":
            publish(request(2))
        elif phase == "fresh":
            record = db.query(dict(op="facts", key="question2"))["rows"][0]
            require(record["rev"] > snapshot(db)["barrier"], "old request")
            fresh = measure(record["event"])
            require(not publish(fresh)["repeated"], "not fresh")
            publish(derive(fresh, 2))
            if mode == "ban":
                require(not snapshot(db)["allowed"], "measurement alone lifted ban")
                publish(withdraw("release", "hold"))
        elif phase == "verify":
            require(db.query(dict(op="audit"))["ok"], "journal audit")
        else:
            raise ValueError(phase)
        state = snapshot(db)
        require(not {"C", "legacy", "secondary"} & state["used"].keys(), "dependent survived")
        require([obs["id"] for obs in state["used"]["AB"]] == ["A", "B", "ab"],
                "independent support lost")
        if phase in ("fresh", "verify"):
            require(state["eligible"] == ["m2"], "old measurement revived")
    return dict(phase=phase, events=events, state=state)


if __name__ == "__main__":
    print(json.dumps(step(Path(sys.argv[1]), *sys.argv[2:]), sort_keys=True))
