"""Структурные проверки входов. Здесь не оцениваются ответы участников."""

from collections import Counter, defaultdict
from functools import reduce
from operator import xor
from re import compile

from .history import SIZES

_ID = compile(r"[0-9a-f]{16}")
_REVERSE = str.maketrans("0123456789abcdef", "fedcba9876543210")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def remap(value, replace):
    """Переименование ID, в том числе в ключах таблицы ответов."""
    if isinstance(value, dict):
        return {remap(k, replace): remap(v, replace) for k, v in value.items()}
    if isinstance(value, list):
        return [remap(item, replace) for item in value]
    if isinstance(value, str) and _ID.fullmatch(value):
        return replace(value)
    return value


def rename(value):
    return remap(value, lambda key: key.translate(_REVERSE))


def pairs(rows):
    by_pair = defaultdict(list)
    for row in rows:
        by_pair[row["pair"]].append(row)
    for members in by_pair.values():
        require(len(members) == 2, "pair cardinality")
        a, b = sorted(members, key=lambda x: x["panel"], reverse=True)
        require(a["cell"] == b["cell"], "mixed cell")
        yield a, b


def check_i(a, b):
    visible = a["visible"]
    require(visible == b["visible"], "I projection differs")
    require(a["hidden"]["fault"] and b["hidden"]["fault"] is None, "I condition")
    require(a["hidden"]["bits"] != b["hidden"]["bits"], "I missing inversion")
    runs = visible["runs"]
    ids = {run["id"] for run in runs}
    require(len(ids) == len(runs), "I duplicate run")
    require(2 <= sum(len(r["groups"]) > 1 for r in runs) <= 4, "I disputed links")
    for node in visible["publications"]:
        require(node["id"] not in ids and set(node["parents"]) <= ids, "I publication order")
        ids.add(node["id"])
    actions = visible["actions"]
    for row in (a, b):
        truth = row["hidden"]
        groups, bits = truth["groups"], truth["bits"]
        require(len(actions) == len(truth["replies"]) == len({t["id"] for t in actions}),
                "I response cardinality")
        for run in runs:
            group = groups[run["id"]]
            require(group in run["groups"], "I unknown group")
            expected = bits[run["fact"]] ^ int(group == truth["fault"])
            require(expected == run["value"], "I fault scope")
        for action in actions:
            kind = action["kind"]
            if kind == "link":
                expected = groups[action["run"]] if ":registry:" in row["cell"] else None
            elif kind == "measure":
                expected = bits[action["fact"]]
            else:
                expected = reduce(xor, [bits[f] for f in action["facts"]])
            require(truth["replies"][action["id"]] == expected, "I instrument response")
            require(action["cost"] == {"link": 1, "measure": 2, "group": 3}[kind], "I price")


def check_iii(a, b):
    visible = a["visible"]
    require(visible == b["visible"], "III initial histories")
    steps = visible["steps"]
    links = {item["id"]: item["old"] for item in visible["links"]}
    n = len(links)
    require(n in (16, 32) and len(steps) in (2 * n, 4 * n), "III shape")
    level, _, ratio = a["cell"].split(":")
    sizes = ((n // 2, 3 * n // 4, 7 * n // 8), (1, 2, n // 4))
    for row, counts in zip((a, b), sizes):
        hidden = row["hidden"]
        changed = set(hidden["changed"])
        require(changed <= links.keys() and len(changed) == counts[int(level)], "III shifted links")
        require(len({s["object"] for s in steps}) == len(steps) == len(hidden["routes"]),
                "III object freshness")
        for step in steps:
            require(sorted(step["costs"]) == [1, int(ratio)] and step["allowed"], "III catalog")
            route = links[step["link"]] ^ int(step["link"] in changed)
            require(hidden["routes"][step["object"]] == route, "III inconsistent route")
    if level == "1":
        equal = [a["hidden"]["routes"][s["object"]] == b["hidden"]["routes"][s["object"]]
                 for s in steps[:3]]
        require(equal == [True, True, False], "III matching prefix and fork")


def check_v(a, b):
    left, right = a["visible"], b["visible"]
    require(left["query"] == right["query"], "V query mismatch")
    events, altered = left["events"], right["events"]
    require(len(events) == len(altered) == SIZES[-1], "V lengths")
    delta = [i for i, (x, y) in enumerate(zip(events, altered)) if x != y]
    require(len(delta) == 1 and delta[0] < SIZES[0], "V one early change")
    pos = delta[0]
    require(dict(events[pos], active=False) == altered[pos], "V one revocation")
    return pos


def check_event_order(events):
    seen = set()
    for event in events:
        require(event["id"] not in seen and set(event["requires"]) <= seen, "V causal order")
        seen.add(event["id"])


def check_vi(a, b):
    x, y = a["visible"], b["visible"]
    require(x["signal"] != y["signal"] and dict(x, signal=None) == dict(y, signal=None),
            "VI signal erasure")
    ids = {action["id"] for action in x["actions"]}
    require(len(ids) == len(x["actions"]) >= 2 and all(t["cost"] == 1 for t in x["actions"]),
            "VI catalog")

    def responsive(row):
        replies = row["hidden"]["replies"]
        require(set(replies) == ids and set(replies.values()) <= {0, 1, None}, "VI responses")
        return {k for k, bit in replies.items() if bit is not None}

    left, right = responsive(a), responsive(b)
    require(not left & right and left | right == ids and len(left) == len(right), "VI mirror")


def check_project(series, rows):
    require(len(rows) == {"I": 32, "III": 36, "V": 8, "VI": 8}[series], "assignment count")
    require(len({row["project"] for row in rows}) == 1, "mixed projects")
    require(len({row["case"] for row in rows}) == len(rows), "duplicate assignment")
    cells = Counter((row["cell"], row["panel"]) for row in rows)
    require(set(cells.values()) == ({2} if series in ("I", "VI") else {1}), "stratum weights")
    verify = {"I": check_i, "III": check_iii, "V": check_v, "VI": check_vi}[series]
    for a, b in pairs(rows):
        if series != "VI":
            require((a["panel"], b["panel"]) == ("main", "guard"), "panel mismatch")
        verify(a, b)
        if series == "V":
            continue
        left, right = rename(a), rename(b)
        for row in (left, right):
            if series in ("I", "VI"):
                row["visible"]["actions"].reverse()
            if series == "III":
                # Обмен обозначений каналов с ценами и ответами, но не порядка шагов.
                for link in row["visible"]["links"]:
                    link["old"] ^= 1
                for step in row["visible"]["steps"]:
                    step["costs"].reverse()
                routes = row["hidden"]["routes"]
                row["hidden"]["routes"] = {key: 1 - route for key, route in routes.items()}
        verify(left, right)
    if series == "V":
        events = rows[0]["visible"]["events"]
        check_event_order(events)
        check_event_order(rename(event) for event in events)
