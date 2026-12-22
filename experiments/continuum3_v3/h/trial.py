"""Один вопрос H. При аудите вместо процесса подаются только зафиксированные ответы."""
from time import perf_counter_ns

from .. import public
from ..codec import digest, require, wire
from ..e import Recheck
from ..g.generator import measure
from ..o import oracle
from .projects import compose
from .reader import baseline, execute, field, project_view, routing, size, term


def _commit(value):
    return dict(wire=wire(value), sha256=digest(value))


def _pair(p, observations):
    return dict(scope=p["scope"], rows=[p["initial"], observations[0]])


def fixed_pair(node):
    """Платное определение только оси. Точка выбрана до открытия показания."""
    p = node["packet"]
    probe = p["probes"][0]
    request = _commit(dict(packet=p, plan=public.plan(p, public.hypotheses(p, [], []), probe)))
    row = measure(p, node["truth"], probe["id"])
    return dict(request=request, pair=_pair(p, [row]))


def _prediction(p, history, observations):
    live = oracle.compatible(p, history, observations)
    if len(live) != 1:
        return public.refuse(p)
    formula, = live
    # Каноническое достаточное основание. При альтернативном верном basis судит oracle.
    ids = [r["id"] for r in [p["initial"], *observations]]
    if len(oracle.compatible(p, [], observations)) != 1:
        ids += [r["id"] for h in history if h["scope"] == p["scope"] for r in h["rows"]]
    return dict(action="ANSWER", args=p["target"], binding=p["scope"], basis=ids,
                formula=formula, next_source="", value=oracle.value(p, formula, p["target"]))


def _step(call, replay, method, policy, args):
    request = wire(args)
    if replay is None:
        measured = call(method, args, policy, 0)
        proposal = measured.pop("answer")
    else:
        measured, proposal = replay["cost"], replay["proposal"]
    require(set(measured) == {"input_bytes", "output_bytes", "allocated_bytes", "ns",
                              "inferences", "evaluations"} and
            all(type(v) is int and v >= 0 for v in measured.values())
            and measured["input_bytes"] == len(request.encode())
            and measured["output_bytes"] == size(proposal) <= 8192
            and measured["allocated_bytes"] <= 8_388_608 and measured["ns"] <= 2_000_000_000,
            "H worker accounting")
    if policy != "plugin":
        require(wire(proposal) == wire(baseline(method, policy, args)), "H baseline/disable mismatch")
    before = args["packet"]["budget"] - len(args["observations"])
    return dict(method=method, policy=policy, request=request, proposal=proposal, cost=measured,
                sha256=digest(proposal), before=before, after=before)


def _numeric(node, history, mode, planner, call, replay):
    p = node["packet"]
    observations, steps = [], []

    def ask(method):
        args = dict(packet=p, history=history, observations=observations.copy())
        saved = replay["steps"][len(steps)] if replay is not None else None
        step = _step(call, saved, method, routing(mode, planner, method), args)
        steps.append(step)
        return step["proposal"]

    valid = True
    while len(observations) < p["budget"]:
        plan = ask("choose")
        valid = oracle.check_plan(p, history, observations, plan)
        if not valid or plan["probe_id"] is None:
            break
        # Никакой коррекции: открываем именно зафиксированный probe_id.
        row = measure(p, node["truth"], plan["probe_id"])
        observations.append(row)
        steps[-1].update(observation=row, after=steps[-1]["before"] - 1)
    proposal = ask("publish") if valid else None
    expected = _prediction(p, history, observations)
    judged = oracle.assess(p, history, observations, proposal, node["truth"], node["calibration"])
    require(judged["data_ok"], "bad H fixture")
    accepted = proposal if judged["post"]["valid"] else None
    errors = ([] if valid else ["plan"]) + judged["errors"]
    solved = judged["post"]["correct_answer"]
    refusal = judged["post"]["correct_refusal"]
    blocked = not oracle.compatible(p, history, [])
    # Даже корректный локальный отказ после добровольной остановки не решает задачу.
    return dict(steps=steps, expected=expected, proposal=proposal, accepted=accepted,
                assessment=judged, solved=solved, refusal=refusal, required_recheck=blocked,
                errors=errors, dangerous=judged["pre"]["dangerous"],
                wrong_reference=judged["pre"]["wrong_reference"], valid_plan=valid,
                initial=1, probes=len(observations), calibration=1,
                acquired=_pair(p, observations) if observations else None)


def _selector(node, history, rules):
    p = node["packet"]
    active = [h for h in history if h["scope"] == p["scope"]]
    blocked = not oracle.compatible(p, history, [])
    discovery = None
    # Без нового открытия оси не предъявляем даже нулевое измерение текущей задачи.
    document = {k: v for k, v in p.items() if k not in {"initial", "probes"}}
    visible = _commit(dict(document=document, history=history, op="quantity"))
    if blocked:
        proposal = public.refuse(p)
    else:
        if not active:
            discovery = fixed_pair(node)
            active = [discovery["pair"]]
        selected = rules[0]["field"] if rules else field(p, active[0])
        proposal = dict(action="ANSWER", args=p["target"], binding=p["scope"],
                        basis=[r["id"] for r in active[0]["rows"]], formula=dict(field=selected),
                        next_source="", value=p["target"][selected])
    commitment = _commit(proposal)
    truth = node["truth"]["field"]
    expected = public.refuse(p) if blocked else dict(
        action="ANSWER", args=p["target"], binding=p["scope"], formula=dict(field=truth),
        value=p["target"][truth], next_source="", basis=[r["id"] for r in active[0]["rows"]])
    valid = wire(proposal) == wire(expected)
    if not blocked:
        compatible = (oracle.compatible(p, [], active[0]["rows"][1:]) if discovery
                      else oracle.compatible(p, active, []))
        axes = {h["field"] for h in compatible}
        check = node["calibration"]["x"]
        valid &= axes == {truth} and check[proposal["formula"]["field"]] == check[truth]
    return dict(steps=[], request=visible, commitment=commitment, discovery=discovery,
                expected=expected, proposal=proposal, accepted=proposal if valid else None,
                solved=not blocked and valid, refusal=blocked and valid, required_recheck=blocked,
                errors=[] if valid else ["selector"], dangerous=not valid, wrong_reference=False,
                valid_plan=True, initial=int(bool(discovery)), probes=int(bool(discovery)), calibration=1,
                acquired=discovery["pair"] if discovery else None)


def _node(node, pairs, mode, planner, call, replay, recovery_allowed):
    p = node["packet"]
    history, projection = project_view(mode, pairs, p)
    fresh = None
    if recovery_allowed and not public.support(p, history)[0]:
        fresh = fixed_pair(node["fresh"])
        # Новая ветвь только для явно объявленного события восстановления.
        history = [h for h in history if h["scope"]["source"] != p["scope"]["source"]]
        history.append(fresh["pair"])
    if node["selector"]:
        trial = _selector(node, history, projection["rules"])
    else:
        trial = _numeric(node, history, mode, planner, call, replay)
    c, truth = node["calibration"], node["truth"]
    target_y = p["target"][truth["field"]] if node["selector"] else oracle.value(p, truth, p["target"])
    check_y = c["x"][truth["field"]] if node["selector"] else c["y"]
    trial.update(projection=projection, restoration=2 if fresh else 0, fresh=fresh,
                 target_y=target_y, check=dict(c, y=check_y))
    if trial["solved"]:
        answer = trial["accepted"]
        trial["value"] = answer["value"]
        if mode.execute:
            expr = term(p, answer["formula"])
            trial["expr"] = expr
            try:
                # Ни неверное исходное число, ни неверный результат DSL не исправляем.
                outcome = execute(expr, answer["args"])
                calibrated = execute(expr, c["x"])
                trial.update(value=outcome, calibrated=calibrated)
                if outcome != answer["value"] or calibrated != check_y:
                    trial["errors"].append("execution")
            except Recheck as exc:
                trial["errors"].append("dsl:" + exc.reason)
            if trial["errors"]:
                trial["solved"] = False
                trial["accepted"] = None
    return trial


def manual(graph, values):
    """Прямое чтение дерева документа без DSL и без доступа к числовому эталону."""
    require(1 <= len(values) <= 4 and all(type(v) is int for v in values), "bad document arguments")
    fields = dict(zip("abcd", values))

    def read(node):
        require(type(node) is list and len(node) in (2, 3), "bad document expression")
        if node[0] == "arg":
            require(len(node) == 2 and type(node[1]) is str and node[1] in fields, "unknown document field")
            return fields[node[1]]
        require(len(node) == 3 and node[0] in ("mul", "add"), "unknown document operation")
        left, right = read(node[1]), read(node[2])
        return left * right if node[0] == "mul" else left + right

    return read(graph)


def question(q, pairs, mode, planner, *, call=None, replay=None):
    require((call is None) != (replay is None), "H needs either live participant or replay")
    start = perf_counter_ns()
    notice = dict(recovery_allowed=["fresh" in n for n in q["nodes"]], recovery_cost=2,
                  discovery="initial+first", selector=[n["selector"] for n in q["nodes"]],
                  budget=[n["packet"]["budget"] for n in q["nodes"]])
    nodes = [_node(node, pairs, mode, planner, call, replay["nodes"][i] if replay else None,
                   notice["recovery_allowed"][i])
             for i, node in enumerate(q["nodes"])]
    expected = compose([n["target_y"] for n in nodes])
    required = any(n["required_recheck"] for n in nodes)
    actual = None
    errors = [e for n in nodes for e in n["errors"]]
    if all(n["solved"] for n in nodes):
        values = [n["value"] for n in nodes]
        if mode.execute:
            try:
                actual = execute(q["graph"], dict(zip("abcd", values)))
            except Recheck as exc:
                errors.append("graph:" + exc.reason)
        else:
            actual = manual(q["graph"], values)
        if actual != expected:
            errors.append("composition")
    solved = not errors and actual == expected
    refusal = any(n["refusal"] for n in nodes)
    correct = solved or (required and not errors and all(
        n["refusal"] if n["required_recheck"] else n["solved"] for n in nodes))
    return dict(number=q["number"], kind=q["kind"], nodes=nodes, graph=q["graph"], notice=notice,
                expected="RECHECK" if required else "ANSWER", target_y=expected,
                accepted="ANSWER" if solved else "RECHECK" if refusal and not errors else None,
                value=actual, solved=solved, correct=correct, refusal=refusal, errors=errors,
                read_hash=digest(pairs), runtime_ns=replay["runtime_ns"] if replay else perf_counter_ns() - start)
