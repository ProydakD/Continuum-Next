from copy import deepcopy
from unittest.mock import patch
from continuum_next import planning_report
import json
from importlib import import_module

lab = import_module("experiments.tide.041.run")
sessions = lab.collect()
old = [row for name, rows in sessions.items() if name < "272" for row in rows]
new = [row for name, rows in sessions.items() if name >= "272" for row in rows]

def locate(report, name):
    if name in report:
        return ()
    return next((k,) for k, v in report.items()
                if k != "totals" and isinstance(v, dict) and name in v)


def learn(rows):
    return {key: locate(report, key) for _, report in rows for key in report["totals"]}


def pages(request, limit):
    options = dict(request)
    with patch.object(planning_report, "_LIMIT", limit):
        while True:
            page = lab.planning.recommend(**options)
            yield page
            cursor = page["next_offset"]
            if cursor is None:
                break
            assert cursor > page["offset"]
            options.update(offset=cursor, snapshot=page["snapshot"])


def merge(parts, routes):
    result = deepcopy(parts[0])
    for part in parts[1:]:
        assert part["snapshot"] == result["snapshot"] and part["offset"] == result["next_offset"]
        for key in result["totals"]:
            path = routes.get(key, ())
            target = result[path[0]] if path else result
            source = part[path[0]] if path else part
            if key not in target:
                continue
            if isinstance(target[key], list):
                target[key].extend(source[key])
            else:
                target[key].update(source[key])
        result["next_offset"] = part["next_offset"]
    return result


if __name__ == "__main__":
    routes = learn(old)
    scores = {}
    for limit in (planning_report._LIMIT, 4096):
        total = split = direct = city = 0
        for request, _ in new:
            if request["offset"]:
                continue
            whole, = pages(request, 10**7)
            parts = list(pages(request, limit))
            split += len(parts) > 1
            total += 1
            city += merge(parts, routes) == whole
            direct += merge(parts, {}) == whole
        scores[limit] = dict(total=total, split=split, direct=direct, city=city)
    print(json.dumps(dict(routes=routes, scores=scores)))
