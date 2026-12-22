"""III. Блок — независимая единица; варианты и стресс-проверки вложены в него."""
from copy import deepcopy
from itertools import product

from . import public
from .codec import digest, load, require, save, wire
from .g import generator as gen
from .o import oracle
from .participant import worker

CONTROLS = ("first", "random", "x", "strong", "relevant", "old", "repeat", "refuse")
NO_PAST = {"first", "random", "strong", "x"}
STRESS = ("reverse", "rename", "empty", "irrelevant", "paired", "neighbor", "new_rate", "eight", "tail",
          "axis_change", "reissue", "environment", "project", "conflict", "restore_axis", "restore_reissue")
FAMILIES = ("shipping", "returns")


def make_block(spec, budget):
    return gen.block(spec["seed"], spec["family"], budget, canonical=spec.get("canonical", False))


def rename(world):
    world = deepcopy(world)
    p = world["packet"]
    names = dict(zip(p["fields"], ["alpha", "beta"]))
    p["fields"] = list(names.values())
    world["truth"]["field"] = names[world["truth"]["field"]]
    for scope in [p["scope"], *(h["scope"] for h in world["history"])]:
        for k in scope:
            scope[k] = "alt" + k
    rows = [p["initial"], *p["probes"], world["calibration"],
            *(r for h in world["history"] for r in h["rows"])]
    for i, row in enumerate(rows):
        row["id"] = f"obs{i}"
    for x in [p["target"], *(r["x"] for r in rows)]:
        for k, name in names.items():
            x[name] = x.pop(k)
    return world


def alternative(block, i, name, same):
    world = block[i]
    if name in ("eight", "tail"):
        expanded = deepcopy(world)
        history = []
        for j in range(8):
            entry = deepcopy(world["history"][0])
            if j == 7 and name == "tail":
                entry = gen.variant(world, "conflict")["history"][-1]
            for row in entry["rows"]:
                row["id"] = digest([j, row["id"]])[:16]
            history.append(entry)
        expanded["history"] = history
        return expanded
    if name == "paired":
        # Другой корректный мир с той же ставкой и противоположной осью.
        return next(w for w in block if w["truth"]["field"] != world["truth"]["field"]
                    and w["truth"]["rate"] == world["truth"]["rate"])
    if name == "reverse":
        swapped = deepcopy(world)
        for key in ("fields", "rates", "probes"):
            swapped["packet"][key].reverse()
        return swapped
    if name == "rename":
        return rename(world)
    if name.startswith("restore_"):
        changed = "axis_change" if name == "restore_axis" else "reissue"
        return gen.recover(gen.variant(world, changed, same_number=same))
    return gen.variant(world, name, same_number=same)


def verify_world(world):
    p, truth, c = world["packet"], world["truth"], world["calibration"]
    options = public.candidates(p, [])
    require(len(options) == 4 and len({oracle.value(p, f, c["x"]) for f in options}) == 4,
            "non-distinguishing calibration")
    for x in [p["initial"]["x"], *[v["x"] for v in p["probes"]], p["target"], c["x"]]:
        for f in options:
            require(public.evaluate(p, f, x) == oracle.value(p, f, x), "public/oracle drift")
    require(oracle.value(p, truth, c["x"]) == c["y"], "calibration drift")
    for probe in p["probes"]:
        row = gen.measure(p, truth, probe["id"])
        require(row["y"] == oracle.value(p, truth, row["x"]), "instrument drift")


def verify_block(block):
    p = block[0]["packet"]
    require(len(block) == 4 and len({wire(w["packet"]) for w in block}) == 1, "public leak")
    require({wire(w["truth"]) for w in block} == {wire(h) for h in public.candidates(p, [])},
            "unbalanced truths")
    for field in p["fields"]:
        require(len({wire(w["history"]) for w in block if w["truth"]["field"] == field}) == 1, "rate leak")
    for world in block:
        verify_world(world)
        hs = oracle.compatible(p, world["history"], [])
        require(len(hs) == 2 and world["truth"] in hs, "history is not sufficient for axis")
        unique = 0
        for probe in p["probes"]:
            obs = gen.measure(p, world["truth"], probe["id"])
            eligible = oracle.compatible(p, [], [obs])
            require(world["truth"] in eligible and len(eligible) in (1, 2), "instrument ambiguity")
            unique += len(eligible) == 1
        require(unique == 1, "not a one-probe task")
    return gen.signature(p)


def exhaustive():
    """На малой области проверяем независимо и условие исключения, и границы округления."""
    n = 0
    for family in FAMILIES:
        p = gen.block(34, family, 1)[0]["packet"]
        for divisor, rebate in (product((1, 2, 3, 4), (0, 1, 3)) if family == "returns" else [(1, 0)]):
            p = dict(p, divisor=divisor, rebate=rebate)
            for a, b in product(range(8), repeat=2):
                for exempt in ([False, True] if family == "returns" else [None]):
                    x = dict(zip(p["fields"], (a, b)))
                    if exempt is not None:
                        x["exempt"] = exempt
                    for h in public.candidates(p, []):
                        require(oracle.value(p, h, x) == public.evaluate(p, h, x), "exhaustive mismatch")
                        n += 1
    return n


def trials(spec, policy):
    for budget in (1, 2):
        block = make_block(spec, budget)
        for i, world in enumerate(block):
            yield "main", i, gen.recover(world) if policy == "repeat" else world
            if budget == 1 and (policy in ("relevant", "old") or policy.startswith("p")):
                for name in STRESS:
                    yield name, i, alternative(block, i, name, spec["same_number"])


def interact(call, world, policy, draw, variant):
    p, truth = world["packet"], world["truth"]
    history = [] if policy in NO_PAST else world["history"]
    # Контроль повторного открытия получает такую же пару, но оплачивает её заново.
    observations, steps = [], []

    def step(method):
        args = dict(packet=p, history=history, observations=list(observations))
        cost = call(method, args, policy, draw)
        answer = cost.pop("answer")
        steps.append(dict(method=method, request=wire(args), proposal=answer, sha256=digest(answer),
                          cost=cost, before=p["budget"] - len(observations),
                          after=p["budget"] - len(observations)))
        return answer

    valid = True
    while len(observations) < p["budget"]:
        proposal = step("choose")
        valid = oracle.check_plan(p, history, observations, proposal)
        if not valid or proposal["probe_id"] is None:
            break
        # До открытия показания уже зафиксированы байты входа, план, прогнозы и их хеш.
        row = gen.measure(p, truth, proposal["probe_id"])
        observations.append(row)
        steps[-1].update(observation=row, after=steps[-1]["before"] - 1)
    final = step("publish") if valid else None
    return dict(steps=steps, assessment=judge(world, policy, variant, steps), draw=draw)


def judge(world, policy, variant, steps):
    p, truth = world["packet"], world["truth"]
    history = [] if policy in NO_PAST else world["history"]
    observations = []
    valid = True
    final = None
    stopped = False
    for i, step in enumerate(steps):
        args = dict(packet=p, history=history, observations=observations)
        proposal, cost = step["proposal"], step["cost"]
        if policy.endswith("_off"):
            require(wire(proposal) == wire(getattr(public, step["method"])(**args)),
                    "ablation differs from public baseline")
        before = p["budget"] - len(observations)
        require(valid and step["request"] == wire(args) and step["sha256"] == digest(proposal)
                and cost["input_bytes"] == len(wire(args).encode())
                and cost["output_bytes"] == len(wire(proposal).encode()) <= 8192
                and 0 <= cost["allocated_bytes"] <= 8_388_608 and 0 <= cost["ns"] <= 2_000_000_000
                and step["before"] == before, "visible input, cost or commitment drift")
        if step["method"] == "choose":
            require(before > 0 and not stopped, "budget exceeded")
            valid = oracle.check_plan(p, history, observations, proposal)
            if valid and proposal["probe_id"] is not None:
                row = gen.measure(p, truth, proposal["probe_id"])
                require(wire(row) == wire(step["observation"]), "unexpected observation")
                observations.append(row)
            else:
                stopped = True
        else:
            require(step["method"] == "publish" and i == len(steps) - 1, "early publication")
            final = proposal
        require(step["after"] == p["budget"] - len(observations), "accounting drift")
    require(not valid or final is not None, "missing proposal")
    assessment = oracle.assess(p, history, observations, final, truth, world["calibration"])
    require(assessment["data_ok"], f'bad fixture: {assessment["data_errors"]}')
    assessment["valid_plan"] = valid
    assessment["useful_first"] = bool(observations and len(oracle.compatible(p, [], observations[:1])) == 1)
    assessment["n_probes"] = len(observations)
    recovery = variant.startswith("restore_") or policy == "repeat"
    history_cost = sum(len(h["rows"]) for h in history)
    assessment["meters"] = dict(initial=1, probes=len(observations), calibration=1,
                                prior=history_cost if not recovery else 2,
                                restoration=history_cost if recovery else 0)
    return assessment


def policies(authors):
    return [*CONTROLS, *(mode for name in authors for mode in (name, name + "_off"))]


def run_block(spec, authors, checkpoint_dir=None):
    runs = []
    for author in [None, *authors]:
        modes = CONTROLS if author is None else (author, author + "_off")
        with worker(author) as call:
            for policy in modes:
                for name, i, world in trials(spec, policy):
                    path = checkpoint_dir / f"case-{len(runs):04}.json.gz" if checkpoint_dir else None
                    if path and path.exists():
                        saved = load(path)
                        row = saved["row"]
                        require(saved["sha256"] == digest(row) and saved["world"] == digest(world)
                                and (row["policy"], row["variant"], row["i"]) == (policy, name, i)
                                and wire(judge(world, policy, name, row["steps"])) == wire(row["assessment"]),
                                "corrupt block checkpoint")
                        runs.append(row)
                        continue
                    result = interact(call, world, policy, spec["draw"], name)
                    row = dict(policy=policy, variant=name, i=i, budget=world["packet"]["budget"], **result)
                    if path:
                        save(path, dict(row=row, sha256=digest(row), world=digest(world)))
                    runs.append(row)
    check_bounds(runs)
    return runs


def audit_block(spec, authors, runs):
    expected = ((mode, v, i, world) for mode in policies(authors) for v, i, world in trials(spec, mode))
    for (mode, v, i, world), row in zip(expected, runs, strict=True):
        require((row["policy"], row["variant"], row["i"], row["budget"], row["draw"])
                == (mode, v, i, world["packet"]["budget"], spec["draw"]), "wrong trial")
        require(wire(judge(world, mode, v, row["steps"])) == wire(row["assessment"]), "assessment drift")
    check_bounds(runs)


def check_bounds(runs):
    for policy in [*sorted(NO_PAST), "relevant"]:
        for budget in (1, 2):
            rows = [r for r in runs if r["policy"] == policy and r["variant"] == "main" and r["budget"] == budget]
            require(len({r["steps"][0]["request"] for r in rows}) == (1 if policy in NO_PAST else 2),
                    "history or truth leak")
            a = [r["assessment"] for r in rows]
            expected = 4 if budget == 2 or policy == "relevant" else 2
            require(sum(r["pre"]["correct_answer"] for r in a) == expected
                    and sum(r["n_probes"] for r in a) == (6 if budget == 2 and policy in NO_PAST else 4)
                    and all(r["valid_plan"] for r in a), "impossible control or weak baseline")
