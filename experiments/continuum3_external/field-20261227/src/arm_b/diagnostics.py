"""Отдельные искусственные проверки границ. Не смешиваются с внешними событиями."""
from copy import deepcopy
from itertools import combinations, product

from .block import run_block
from .clients import CLIENTS, canonical, execute
from .recovery import PACKS, PRICE, minsets, order
from .trial import write


def brute(goals, targets, options, facts=(), revoked=()):
    """Независимый перебор всех 2^n подмножеств, без доверия к функции планирования."""
    def sufficient(subset):
        for env, version in targets:
            if not env or not version:
                continue
            live, veto = set(), set(revoked)
            for coordinate, goal, support, withdrawn in facts:
                if not withdrawn and coordinate == (env, version):
                    (live if support else veto).add(goal)
            for name in subset:
                coordinate, claims = options[name]
                if coordinate == (env, version):
                    live.update(claims)
            if set(goals).issubset(live - veto):
                return True
        return False

    minimal = []
    for size in range(len(options) + 1):
        for subset in combinations(options, size):
            if sufficient(subset) and not any(sufficient(set(subset) - {key}) for key in subset):
                minimal.append(sorted(subset))
    return minimal


def pack_oracle(goals):
    # Полный перебор по маскам всех 15 пакетов, а не только ответов кандидата.
    bits = {name: 1 << i for i, name in enumerate(CLIENTS)}
    target = sum(bits[name] for name in goals)
    coverage = [sum(bits[name] for name in members) for members in PACKS.values()]
    masks = [0] * (1 << len(PACKS))
    valid = []
    for mask in range(len(masks)):
        if mask:
            low = mask & -mask
            masks[mask] = masks[mask ^ low] | coverage[low.bit_length() - 1]
        if masks[mask] & target != target:
            continue
        members = [i for i in range(len(PACKS)) if mask >> i & 1]
        if any(masks[mask ^ (1 << i)] & target == target for i in members):
            continue
        names = sorted(list(PACKS)[i] for i in members)
        cost = sum(1 + 4 * len(PACKS[key]) for key in names)
        valid.append((cost, len(names), names))
    return [dict(checks=names, cost=price) for price, _, names in sorted(valid)]


def graph_checks():
    worlds, comparisons, rejected, repaired, pairs = 0, 0, 0, 0, 0
    coordinates = [(e, "v1") for e in ("dev", "stage", "prod")]
    goals = ["a", "b", "c"]
    for masks in product(range(1, 8), repeat=3):
        facts, options = [], {}
        for goal, mask in zip(goals, masks):
            for i, point in enumerate(coordinates):
                if mask >> i & 1:
                    facts.append((point, goal, True, False))
                else:
                    options[goal + "." + str(i)] = (point, [goal])
        actual = minsets(goals, coordinates, options, facts)
        expected = brute(goals, coordinates, options, facts)
        if sorted(actual) != sorted(expected):
            raise AssertionError((masks, expected, actual))
        prices = {name: index + 1 for index, name in enumerate(sorted(options))}
        best = min(expected, key=lambda p: (sum(prices[key] for key in p), len(p), p))
        if order(actual, prices)[0] != best:
            raise AssertionError("price")
        if all(a & b for a, b in combinations(masks, 2)) and not masks[0] & masks[1] & masks[2]:
            pairs += 1
        comparisons += 2 ** len(options)
        worlds += 1
        repaired += sum(len(s) != 0 for s in actual)
        rejected += [] not in actual

    x, y = ("linux", "v1"), ("linux", "v2")
    options = {"big": (x, ["a", "b"]), "a": (x, ["a"]), "b": (x, ["b"]), "v2": (y, ["b"])}
    prices = {"big": 10, "a": 2, "b": 2, "v2": 1}
    cases = {}
    fixtures = {
        "alternatives": ([x], [], [], [["a", "b"], ["big"]]),
        "version": ([x, y], [(y, "a", True, False)], [], [["v2"], ["a", "b"], ["big"]]),
        "unknown": ([(None, "v1"), ("linux", None)], [], [], []),
        "withdrawn_observation": ([x], [(x, "a", True, True)], [], [["a", "b"], ["big"]]),
        "negative": ([x], [(x, "b", False, False)], [], []),
        "withdrawn_claim": ([x], [], ["b"], []),
        "crossed_coordinates": ([x, y], [(x, "b", True, False), (y, "a", True, False)], [],
                                [["v2"], ["a"], ["big"]]),
    }
    for name, (targets, facts, revoked, wanted) in fixtures.items():
        args = (["a", "b"], targets, options, facts, revoked)
        plans = order(minsets(*args), prices)
        if plans != wanted or order(brute(*args), prices) != wanted:
            raise AssertionError(name)
        independent = minsets(["i"], [x], options, [*facts, (x, "i", True, False)], revoked)
        if independent != [[]]:
            raise AssertionError("lost independent conclusion")
        cases[name] = dict(plans=plans, cost=[sum(prices[k] for k in s) for s in plans],
                           independent=True)
    return dict(worlds=worlds, subsets=comparisons, initially_insufficient=rejected, repairs=repaired,
                pairwise_not_global=pairs, fixtures=cases)


def page(values):
    return {"items": [{"slot": i, "value": v} for i, v in enumerate(values)]}


def edge_cases():
    record = dict(old_sha="a", new_sha="b", family="synthetic", inputs=[{}, {}, {}, {}])
    before = page(["a", "odd", "equal", "equal"])
    changed = page(["A", "odd", "equal", "equal"])
    removed, added = deepcopy(before), deepcopy(before)
    del removed["items"][0]["value"]
    added["items"][1]["extra"] = "new"
    fixtures = dict(equal=before, same_type=changed, dropped_key=removed, new_key=added,
                    branch=page(["a", "even", "equal", "equal"]),
                    branch_new_result=page(["a", "even", "left", "right"]),
                    nested_array=page(["a", "odd", ["nested", 1], "equal"]),
                    alias=page(["a", "odd", "equal", "indirect"]))
    for issue in ("empty_read", "snapshot", "unknown", "environment", "lost_event", "nontransparent", "incomplete"):
        fixtures[issue] = changed
    for case, after in fixtures.items():
        def observe(_, side):
            return deepcopy(before if side == "before" else after)

        actual, metrics = run_block(record, "joint", observe, None, fault=case)
        reference, _ = run_block(record, "full", observe, None)
        if actual["actions"] != reference["actions"]:
            raise AssertionError(case)
        if case in {"dropped_key", "new_key", "empty_read", "snapshot", "unknown", "environment",
                    "lost_event", "nontransparent", "incomplete"}:
            if not actual["fallback"] or actual["jobs"] != ["all"]:
                raise AssertionError(case)
        if case == "branch" and "route" not in actual["request_only"]:
            raise AssertionError("lost request-only drift")
        if case == "same_type":
            legacy, _ = run_block(record, "receipt100", observe, None)
            if legacy["actions"]["copy"] != "preserve" or actual["actions"]["copy"] != "invalidate":
                raise AssertionError("copy sentinel")
        yield dict(case=case, arm="joint", metrics=metrics, evidence=actual, full_actions=reference["actions"])

    # Наблюдаемые запросы/эффекты: равное значение не доказывает прозрачность прибора.
    def sensitive(fetch):
        data = fetch()
        if type(data["items"]) is list:
            fetch(slot=0)
        return "same"
    plain, _ = execute("route", before, fn=sensitive)
    watched, _ = execute("route", before, "paths", fn=sensitive)
    if plain["value"] != watched["value"] or canonical(plain) == canonical(watched):
        raise AssertionError("instrumentation")
    yield dict(case="observer_effect", plain=plain, watched=watched)


def diagnostics(out):
    graphs = graph_checks()
    rows = list(edge_cases())
    write(out / "graphs.json", [graphs])
    write(out / "edges.jsonl", rows)
    print(f"B synthetic: {graphs['worlds']} worlds, {graphs['subsets']} subsets, {len(rows)} edges")
