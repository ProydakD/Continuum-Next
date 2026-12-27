import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

source = import_module("experiments.tide.195.run")


def seating(packet):
    for plan in packet["experiments"]:
        local, neighbors = [], []
        for attempt in packet["attempts"]:
            if (attempt.get("experiment") == plan["id"] and
                    all(attempt[k] == plan[k] for k in ("version", "conditions"))):
                local.append(f'{attempt["id"]}: {attempt["status"]}')
            elif attempt["text"] == plan["text"]:
                neighbors.append(attempt["id"])
        yield dict(plan=plan["id"], attempts=local or ["нет своей попытки"], namesakes=neighbors)


if __name__ == "__main__":
    p = source.attempts()
    literal = [(e["id"], a["id"]) for e in p["experiments"] for a in p["attempts"]
               if e["text"] == a["text"]]
    print(json.dumps(dict(literal=literal, seats=list(seating(p))), ensure_ascii=False))
