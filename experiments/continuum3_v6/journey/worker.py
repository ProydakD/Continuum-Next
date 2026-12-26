"""Один непрерывный сеанс или ровно одна стадия с физическим закрытием Node и БД."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from .. import memory, sql
from .common import (ARMS, PRICES, PROJECT, append, dump, encode, environment, lines,
                     put, require, sha, utc)
from .policy import choose, lineage, project


class Stage:
    def __init__(self, args, journal, node):
        self.out, self.work = args.out, args.work
        self.journal, self.node = journal, node
        self.arm, self.case = args.arm, args.case
        self.mode = ARMS[self.arm][1]

    def emit(self, kind, action, result, visible):
        self.step += 1
        append(self.out / "events.jsonl", {
            "project": PROJECT, "case": self.case, "arm": self.arm, "phase": self.phase,
            "step": self.step, "kind": kind, "action": action, "result": result,
            "input": visible, "input_hash": sha(encode(visible)), "violations": [],
            "cost": PRICES[action["op"]] if kind == "choice" else 0,
        })

    def call(self, action, visible=None):
        self.node.stdin.write(encode(action) + b"\n")
        self.node.stdin.flush()
        answer = self.node.stdout.readline()
        require(answer, "Node exited without a response")
        result = json.loads(answer)
        if visible is None:
            self.emit("fixture", action, result, action)
        else:
            self.emit("choice", action, result, visible)
        return result

    def record(self, event):
        ack = self.journal.apply(event)
        self.emit("journal", {"op": event["op"], "id": event["id"]}, ack, event)
        require(not ack["repeated"], "unexpected duplicate")

    def snapshot(self, boundary):
        history = []
        cursor = 0
        while True:
            page = self.journal.query({"op": "changes", "after": cursor, "limit": 100})
            history.extend(page["events"])
            cursor = page["next"]
            if cursor is None:
                break
        require(len(history) == page["rev"], "missing events")
        files = {f.name: sha(f.read_bytes()) for f in self.work.glob("*.json")}
        state = {"files": files, "rev": len(history), "history": sha(encode(history))}
        self.emit("snapshot", {"op": boundary}, state, {"op": "changes"})

    def run(self, phase):
        self.phase, self.step = phase, 0
        self.snapshot("enter")
        {"A": self.initialize, "B": self.deploy, "C": self.repair}[phase]()
        self.snapshot("exit")

    def initialize(self):
        state = self.call({"op": "init"})
        sample = self.call({"op": "measure", "paths": state["paths"], "probe": state["probe"]})
        require(sample["ok"] and sample["receipt"]["version"] == "v1", "baseline failed")
        receipt = sample["receipt"]
        self.record(put(receipt["id"], "measurement", receipt["probe"], "v1", sample))
        for event_id, source in [("r1", "analyst"), ("r2", "ci")]:
            self.record(put(event_id, "report", source, "v1",
                            {"ok": True, "origin": receipt["id"], "paths": state["paths"]}))
        if self.arm == "full" and self.case == "open":
            (self.out / "example/openapi-v1.json").write_bytes((self.work / "openapi.json").read_bytes())

    def observations(self):
        return project(self.journal.query({"op": "history", "scope": "fees"})["rows"])

    def deploy(self):
        old, *reports = self.observations()
        require(len(reports) == 2 and old["key"] == "measurement", "handoff A→B")
        hold = self.case == "hold"
        api = self.call({"op": "deploy", "hold": hold})
        deployment = put("d2", "deployment", "openapi", api["version"], {"paths": api["paths"]})
        self.record(deployment)
        if self.mode == "note":
            dump(self.work / "note.json", deployment)
        self.record({"op": "withdraw", "id": "w1", "target": old["id"], "reason": "api changed"})
        # Метаданные сборки текущие, но переиздан именно старый результат CI.
        self.record(put("r3", "report", "ci", "v2", reports[-1]["payload"]))
        if hold:
            self.record(put("h1", "hold", "owner", "v2", {"reason": "review"}))
        retired = self.call({"op": "retire"})
        restored = self.call({"op": "replace"})
        require(retired["probe"] is None and restored["probe"] != old["source"]
                and restored["probe"], "probe replacement")
        if self.mode == "long":
            batch = lines(self.out / "noise.jsonl")
            if ARMS[self.arm][0] == "FULL":
                acks = self.journal.apply_history(batch)
            else:
                acks = [self.journal.apply(event) for event in batch]
            require(len(acks) == len(batch) and not any(a["repeated"] for a in acks), "long journal")
            self.emit("journal", {"op": "load"}, {"count": len(acks), "acks": sha(encode(acks))},
                      {"file": "noise.jsonl", "hash": sha(encode(batch))})

    def visible(self):
        state = self.call({"op": "status"})
        if self.mode in ("empty", "rule"):
            records = []
        elif self.mode == "note":
            records = [{**json.loads((self.work / "note.json").read_bytes()), "withdrawn": False}]
        else:
            records = self.observations()
            if self.mode == "equal":
                records = [r for r in records if r["key"] in ("hold", "deployment")]
        return {"state": state, "records": records}

    def replay_old(self):
        events = self.journal.query({"op": "changes", "limit": 1})
        old = events["events"][0]
        ack = self.journal.apply(old)
        self.emit("journal", {"op": "replay"}, ack, old)
        records = self.observations()
        origins = lineage(records)
        self.emit("audit", {"op": "lineage"}, origins, records)
        require(ack == {"rev": 1, "repeated": True} and not origins["live_roots"]
                and origins["roots"] == [old["id"]] and len(origins["copies"]) == 3
                and set(origins["copies"].values()) == {old["id"]}, "replayed root")
        receipt = old["payload"]["receipt"]
        denied = self.call({"op": "apply", "receipt": receipt["id"], "paths": receipt["paths"]})
        require(denied == {"ok": False, "error": "recheck"}, "stale admission")

    def repair(self):
        visible = self.visible()
        action = choose(visible, self.mode)
        if self.case == "hold":
            require(action == {"op": "stop"}, "operation under hold")
            self.emit("choice", action, {"stopped": True}, visible)
            self.call({"op": "release"})
            self.record({"op": "withdraw", "id": "w2", "target": "h1", "reason": "owner release"})
            visible = self.visible()
            action = choose(visible, self.mode)
        require(action["op"] in ("inspect", "measure"), "bad first action")
        self.replay_old()  # Аудитор; результат не входит во вход читателя.
        state = visible["state"]
        if action["op"] == "inspect":
            api = self.call(action, visible)
            action = {"op": "measure", "probe": state["probe"], "paths": api["paths"]}
            visible = {"api": api, "state": state}
        sample = self.call(action, visible)
        if not sample["ok"]:
            api = self.call({"op": "inspect"}, {"sample": sample, "state": state})
            sample = self.call({"op": "measure", "probe": state["probe"], "paths": api["paths"]},
                               {"api": api, "state": state})
        require(sample["ok"], "no fresh measurement")
        receipt = sample["receipt"]
        self.record(put(receipt["id"], "measurement", receipt["probe"], "v2", sample))
        apply = {"op": "apply", "receipt": receipt["id"], "paths": receipt["paths"]}
        accepted = self.call(apply, sample)
        require(accepted["ok"], "new receipt rejected")
        final = self.call({"op": "tests"}, accepted)
        require(final["ok"] and len(final["results"]) == 6, "fee test failure")
        duplicate = self.call(apply)
        require(duplicate == {"ok": False, "error": "recheck"}, "double admission")
        if self.arm == "full" and self.case == "open":
            for name in ("openapi.json", "client.json"):
                (self.out / "example" / name).write_bytes((self.work / name).read_bytes())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--case", choices=["open", "hold"], required=True)
    parser.add_argument("--phases", choices=["A", "B", "C", "ABC"], required=True)
    args = parser.parse_args()
    db = args.work / "journal.sqlite3"
    full = ARMS[args.arm][0] == "FULL"
    began = utc()
    with (memory.Journal(db, wheel=args.wheel) if full else sql.Journal(db)) as journal:
        command = ["node", "fee.mjs"]
        with subprocess.Popen(command, cwd=args.work, env=environment(),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as node:
            try:
                stage = Stage(args, journal, node)
                for phase in args.phases:
                    stage.run(phase)
            finally:
                node.stdin.close()
                node.wait(timeout=10)
            require(node.returncode == 0, "Node worker failed")
    print(encode({"started": began, "ended": utc(), "pid": os.getpid(), "node_pid": node.pid,
                  "node_exit": node.returncode, "node_command": command,
                  "import": memory.load_store(args.wheel).__file__ if full else sql.__file__}).decode())


if __name__ == "__main__":
    main()
