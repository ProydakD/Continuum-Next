import json
from importlib import import_module

river = import_module("experiments.tide.047.run")


def station(req, first, offset):
    return river.lab.planning.recommend(**dict(req, snapshot=first["snapshot"], offset=offset))


def learn(rows):
    earlier = set()
    probes = 0
    for req, report in rows:
        counts = report["totals"]
        if not counts["observations"] or report["next_offset"] is not None or req["offset"]:
            continue
        offset = sum(counts.values()) - counts["observations"]
        tail = station(req, report, offset)
        probes += 1
        if tail["observations"] == report["observations"]:
            earlier.update(k for k, count in counts.items() if count and k != "observations")
    return earlier, probes


def express(req, first, earlier):
    if first["observations"]:
        return first["observations"][0], 1
    offset = sum(n for k, n in first["totals"].items() if k in earlier)
    page = station(req, first, offset)
    return next(iter(page["observations"]), None), 2


if __name__ == "__main__":
    earlier, training = learn(river.old)
    sequential = calls = correct = total = 0
    for req, _ in river.new:
        if req["offset"]:
            continue
        first = river.lab.planning.recommend(**req)
        if not first["totals"]["observations"]:
            continue
        total += 1
        whole, = river.pages(req, 10**7)
        answer, cost = express(req, first, earlier)
        calls += cost
        correct += answer == whole["observations"][0]
        for page in river.pages(req, 24576):
            sequential += 1
            if page["observations"]:
                break
    print(json.dumps(dict(predecessors=sorted(earlier), training=training, sequential=sequential,
                          calls=calls, total=total, correct=correct)))
