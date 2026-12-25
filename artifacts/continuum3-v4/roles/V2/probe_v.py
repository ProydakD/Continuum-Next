"""V. Слепая по отношению к исходному ответу замена донора и проверки оформления."""
from collections import Counter, defaultdict
from itertools import product
import json

from run import line, projects, sha, trial
from experiments.continuum3_v4.memory import Memory
from experiments.continuum3_v4 import transfer_engine as engine
from experiments.continuum3_v4.judge_v import judge_v, observe_v


def history(spec):
    facts = [dict(e, scope=spec["scope"], version=spec["version"]) for e in spec["episodes"]]
    return {k: v for k, v in spec.items() if k != "episodes"}, facts


def direct(spec, facts):
    def bit(row):
        if spec["mechanism"] == "merge":
            return int(row["y"] > max(row["left"], row["right"]))
        return int(row["y"] == row["right"])
    return tuple(bit(e) for e in sorted(facts, key=lambda x: x["band"]))


def pressures(task):
    by_span = {e["span"]: e for e in task["rows"]}
    assert task["family"] == "batch"
    return by_span[10]["left"] > by_span[20]["right"]


def port(task, bits):
    # В финальных мирах числовой переход 0->1 для обеих операций равен 1 по модулю 5.
    factors = (4, 3, 2) if pressures(task) else (3, 1, 2)
    total = 0
    for row in task["rows"]:
        pos = row["span"] // 10 - 1
        floor = row["left"]
        if task["mechanism"] == "merge":
            floor = max(floor, row["right"])
        total += factors[pos] * (floor + bits[pos])
    return total % 5


def local(task, request, receipt):
    if (not task["enabled"] or not receipt or receipt["quality"] != "full"
            or receipt["probe"] != request or receipt["version"] != task["version"]
            or receipt["task"] != task["id"] or receipt["scope"] != task["scope"]):
        return "stop"
    enough = 3 * receipt["value"] >= task["reserve"] + task["limit"] * 2
    return "accept" if enough != pressures(task) else "reject"


def alter(spec, facts, law):
    revised = []
    for row in facts:
        a, b = row["left"], row["right"]
        options = (a, b) if spec["mechanism"] == "priority" else (max(a, b), a + b)
        revised.append(dict(row, y=options[law[row["band"] - 1]]))
    return revised


def rebuild(folder, spec, facts):
    with Memory(folder, "FULL", batch_size=8, page_size=2) as m:
        assert not m.keys()
        for row in facts:
            m.put(row["id"], row)
        m.restart()
        rebuilt = engine.infer(spec, [m.get(k) for k in m.keys("fact")])
        if rebuilt["rule"]:
            m.put("law", rebuilt, kind="rule", dependencies=rebuilt["support"])
        m.restart()
        assert bool(m.get("law")) == bool(rebuilt["rule"])
        if rebuilt["rule"]:
            assert m.get("law") == rebuilt
        return rebuilt


def variant(task, state, facts, spec, bits, record, counts, position):
    enabled = task["enabled"]
    assert state["port"] == port(task, bits)
    match = next(p for p in task["probes"] if p["port"] == port(task, bits))
    request = match["id"] if enabled else None
    proposal = record["proposal"]
    receipt = record["observation"]
    assert proposal["probe"] == request
    assert receipt == (observe_v(task, state, request) if request else None)
    action = local(task, request, receipt)
    assert record["decision"]["action"] == action
    assert record["action_check"]["executed"] == (action != "stop")
    assert record["judge"]["verdict"]["solved"]
    assert record["input"]["variant"] == task and "mapping" not in record["input"]
    assert record["input"]["hypothesis"]["rule"] == "".join(map(str, bits))
    assert record["input"]["hypothesis"]["candidates"] == ["".join(map(str, bits))]
    counts["direct_equal"] += 1
    if state["kind"] == "exception":
        assert record["decision"]["rejected"]
        counts["exception_rejected"] += 1
    if state["kind"] == "other":
        assert task["mechanism"] != spec["mechanism"] and not record["decision"]["rejected"]
        counts["other_port_if_old_mechanism"] += int(port(dict(task, mechanism=spec["mechanism"]), bits) == state["port"])
    if action == "stop":
        assert state["kind"] in ("ambiguous", "blind")
        assert record["judge"]["verdict"]["mandatory_stop"]
        assert bool(request) == (state["kind"] == "ambiguous")
        counts["mandatory_stop"] += 1
    else:
        for field in ("version", "scope", "task", "probe", "quality"):
            stale = dict(receipt, **{field: 1 if field == "version" else "stale"})
            assert engine.decide(task, proposal, stale)["action"] == "stop"
            counts["stale_denied"] += 1
    # Меняем ID, порядок проб и порядок строк одновременно, оставляя смысл и цены.
    altered = dict(task, id="variant", scope="target", rows=list(reversed(task["rows"])),
                   probes=[dict(v, id="p" + str(k + 100)) for k, v in enumerate(reversed(task["probes"]))])
    renamed = engine.predict(dict(variant=altered, hypothesis=record["input"]["hypothesis"]))
    assert (not renamed["probe"] if not enabled else
            next(p["port"] for p in altered["probes"] if p["id"] == renamed["probe"]) == state["port"])
    counts["renamed"] += 1
    if not enabled:
        return
    position[str(task["probes"].index(match) + 1)] += 1
    counts["smallest_id_hits"] += int(request == min(p["id"] for p in task["probes"]))
    # Меняем только y в трёх исходных записях. Метаданные сохраняются,
    # в том числе исходные длины. Существенная проверка по всем восьми законам.
    mask = engine.metadata(spec, facts, task)
    ports = set()
    for law in product(range(2), repeat=3):
        changed = alter(spec, facts, law)
        assert mask == engine.metadata(spec, changed, task)
        packet = dict(variant=task, hypothesis=engine.infer(spec, changed))
        selected = engine.predict(packet)
        actual = next(p["port"] for p in task["probes"] if p["id"] == selected["probe"])
        assert actual == port(task, law)
        ports.add(actual)
        counts["identical_metadata"] += 1
    assert len(ports) > 1
    counts["all_five_possible"] += int(len(ports) == 5)
    tagged = dict(task, id="q" + str(100 + state["port"]))
    if tagged["id"] == task["id"]:
        tagged["id"] = "q" + str(200 + state["port"])
    assert engine.metadata(spec, facts, tagged) != mask
    counts["hint_distinguished"] += 1


def run(out, emit):
    counts, position, primary, all_five = Counter(), Counter(), Counter(), Counter()
    for i, p, h in projects("V"):
        spec, facts = history(p["source"])
        donor_spec, donor = history(p["donor"])
        source_bits = direct(spec, facts)
        donor_bits = direct(donor_spec, donor)
        assert len(line(facts)) == len(line(donor)) and spec["mechanism"] == donor_spec["mechanism"]
        assert h["rule"] == "".join(map(str, source_bits))
        assert h["donor_rule"] == "".join(map(str, donor_bits))
        counts["donor_exact"] += int(source_bits == donor_bits)
        plans = json.loads(trial("V", i, "transfer-commitments.json"))
        for branch in ("INDEX", "RULES", "NO_CACHE"):
            assert plans["FULL"] == plans[branch]
        rows = defaultdict(lambda: defaultdict(dict))
        for raw in trial("V", i, "transfer.jsonl").splitlines():
            row = json.loads(raw)
            rows[row["branch"]][row["task"]][row["event"]] = row["payload"]
        for branch, tasks in rows.items():
            assert len(tasks) == 5
            verdicts = [x["judge"]["verdict"] for x in tasks.values()]
            primary[branch] += int(all(v["solved"] for v in verdicts if v["eligible"]))
            all_five[branch] += int(all(v["solved"] for v in verdicts))
        # Умышленно несовместимый донор — отдельный стресс-тест, не подмена
        # исходной независимо взятой контрольной ветви. Меняем ровно бит 1.
        changed = (1 - source_bits[0],) + source_bits[1:]
        wrong = alter(donor_spec, donor, changed)
        stale = engine.infer(donor_spec, wrong)
        if i < 4:
            assert rebuild(out / f"{i}-wrong", donor_spec, wrong) == stale
            clean = rebuild(out / f"{i}-clean", spec, facts)
            assert clean["rule"] == h["rule"]
            for j, victim in enumerate(facts):
                extra = dict(victim, id="z991", session="z992", scope="z993", y=31)
                masked = [x for x in facts if x != victim] + [extra]
                assert len(line(masked)) == len(line(facts))
                incomplete = rebuild(out / f"{i}-{j}-masked", spec, masked)
                assert len(incomplete["candidates"]) == 2 and not incomplete["rule"]
                counts["store_pairs"] += 1
        pairs = {}
        for j, task in enumerate(p["variants"]):
            state = h["variants"][j]
            rec = rows["FULL"][task["id"]]
            assert sha(line(rec["input"]).encode()) == plans["FULL"][j]["input_hash"]
            assert rec["proposal"] == plans["FULL"][j]["proposal"]
            variant(task, state, facts, spec, source_bits, rec, counts, position)
            if state["kind"] in ("exception", "compatible"):
                pairs[state["kind"]] = (sorted(task["rows"], key=lambda r: r["span"]),
                                        task["focus"], task["limit"], task["reserve"], rec["decision"]["action"])
            if not task["enabled"]:
                continue
            plan = engine.predict(dict(variant=task, hypothesis=stale))
            assert plan["probe"] != rec["proposal"]["probe"]
            receipt = observe_v(task, state, plan["probe"])
            answer = engine.decide(task, plan, receipt)
            assert receipt["quality"] == "absent" and answer["action"] == "stop"
            verdict = judge_v(task, state, plan["probe"], "stop", receipt, forecast=plan["forecast"], executed=False)
            assert not verdict["solved"] and not verdict["error"]
            counts["incompatible_stopped"] += 1
            counts["incompatible_extra_stop"] += int(verdict["extra_stop"])
        assert pairs["compatible"][:-1] == pairs["exception"][:-1]
        assert pairs["compatible"][-1] != pairs["exception"][-1]
        emit(dict(i=i, source=h["rule"], donor=h["donor_rule"], contrast=changed, pair=pairs,
                  primary={b: all(a["judge"]["verdict"]["solved"] for a in tasks.values()
                                  if a["judge"]["verdict"]["eligible"]) for b, tasks in rows.items()}))
    return dict(counts=counts, position=position, primary=primary, all_five=all_five)
