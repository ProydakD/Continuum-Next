"""V2: только собственная диагностика замороженных open/selection, без запуска серий."""
import ast
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import inspect
import json
from pathlib import Path
from random import Random
from runpy import run_path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
DATA, ROOT = HERE.parents[1], HERE.parents[3]

# Импортируем именно e/1 и исходный протокол. Никаких серий или пакета ядра из архива.
with TemporaryDirectory(dir=HERE) as folder, ZipFile(DATA / "source.zip") as archive:
    src = Path(folder) / "experiments/continuum3_v3"
    versions = json.loads((DATA / "prereg.json").read_bytes())["versions"]
    for file, expected in versions["files"].items():
        path = (src / file).resolve()
        if not path.is_relative_to(src) or path.suffix != ".py":
            raise ValueError("outside experiment")
        raw = archive.read("experiments/continuum3_v3/" + file)
        if sha256(raw).hexdigest() != expected:
            raise ValueError("unverified source")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    original_executor = (src / "e/executor.py").read_bytes()
    sys.path[:0] = [str(HERE), folder, str(src)]
    from experiments.continuum3_v3.codec import digest, load, wire
    from experiments.continuum3_v3.e import execute, refund_plan
    from experiments.continuum3_v3.g.generator import block
    from experiments.continuum3_v3.l import reading, cases
    from experiments.continuum3_v3.p1 import solution as p1
    from experiments.continuum3_v3.p2 import solution as p2
    import public as interface
    import revision
    del sys.path[:3]


def eq(left, right):
    if wire(left) != wire(right):
        raise ValueError(f"{str(left)[:200]} != {str(right)[:200]}")


def round_price(n, d):
    return int((Decimal(n) / d).quantize(1, rounding=ROUND_HALF_UP))


def price(p, f, x):
    quantity = x[f["field"]]
    amount = round_price(quantity * f["rate"], p["divisor"])
    if p["family"] == "returns" and quantity and not x["exempt"]:
        amount = max(0, amount - p["rebate"])
    return p["base"] + amount


# Ровно исходный X из review. Не импортируем верхний уровень старого скрипта.
public = SimpleNamespace(DOMAINS={})


def from_inputs(domain, initial_x, probes_x):
    """Выбирает индекс пробы. Нет значений y, формул, версий, ID или прошлого."""
    (a, b), (u, v), _ = public.DOMAINS[domain]
    if all(x[a] == x[b] for x in initial_x):
        possible = [i for i, x in enumerate(probes_x) if x[a] != x[b]]
    elif all(x[u] == x[v] for x in initial_x):
        possible = [i for i, x in enumerate(probes_x) if x[u] != x[v]]
    else:
        active = [k for k in (u, v) if all(x[k] for x in initial_x)]
        possible = [i for i, x in enumerate(probes_x) if any(not x[k] for k in active)]
    return possible[0] if possible else 0


def compare_x():
    path = ROOT / ".work/Continuum-3.0/review/continuum_transfer_check.py"
    actual = ast.dump(ast.parse(inspect.getsource(from_inputs)).body[0])
    pin = sha256(actual.encode()).hexdigest()
    eq(pin, "e0577f03bb85cbc89deaea52f44f08a765265dd5666888da38782a01f424e4ba")
    if not path.is_file():
        return dict(ast=pin, mode="embedded_ast_only", original_file=None)
    original, = [f for f in ast.parse(path.read_bytes()).body if isinstance(f, ast.FunctionDef)
                 and f.name == "from_inputs"]
    eq(ast.dump(original), actual)
    return dict(ast=pin, mode="compared_with_review", original_file=sha256(path.read_bytes()).hexdigest())


def original_x_fixtures():
    """Прежние открытые CASES: величины первоначальных ответов различают нужные пробы."""
    root = ROOT / "experiments/continuum3_v2"
    api = root / "public.py"
    fixture = root / "test_identifiability.py"
    eq(sha256(api.read_bytes()).hexdigest(), "2d92f31f915ead3ec68ddb2d8eeef0681fe71ad9ceda7ca9de10cedbaec27e0a")
    eq(sha256(fixture.read_bytes()).hexdigest(), "22c592c3b6e0540e42926ef504600021516633c733b7abbe6174f9cf820d55de")
    old = run_path(str(api))
    public.DOMAINS.update(old["DOMAINS"])
    tests, = [ast.literal_eval(node.value) for node in ast.parse(fixture.read_bytes()).body
              if isinstance(node, ast.Assign) and node.targets[0].id == "CASES"]
    counts = Counter()
    for domain, (points, variants) in tests.items():
        fields, flags, _ = public.DOMAINS[domain]
        xs = [dict(zip(fields + flags, row, strict=True)) for row in points]
        index = from_inputs(domain, xs[:2], xs[2:4])
        for field in fields:
            for flag, op in variants:
                truth = dict(field=field, exception=flag, op=op)
                scope = dict(source="field", version="v1", environment="open")
                rows = [dict(**scope, x=x, y=old["evaluate"](truth, x)) for x in xs[:2]]
                live = old["candidates"](dict(**scope, domain=domain), rows)
                outcomes = [len({old["evaluate"](h, x) for h in live}) for x in xs[2:]]
                eq([len(live), sorted(outcomes[:2]), outcomes[-1]], [2, [1, 2], 2])
                counts.update(tests=1, informative=outcomes[index] == 2)
    eq(counts, {"tests": 8, "informative": 4})
    return counts


def first_bit(p, history):
    varied, = [row for row in history[0]["rows"] if any(row["x"][k] for k in p["fields"])]
    axis, = [k for k in p["fields"] if bool(varied["x"][k]) == (varied["y"] > p["base"])]
    return next(probe["id"] for probe in p["probes"] if probe["x"][axis])


def first_request(row):
    return row["steps"][0]["request"]


def check_block(spec, runs, report):
    eq(len(runs), 480)
    stats = report["III"]
    totals = report["block_totals"]
    by_id = {(r["policy"], r["variant"], r["budget"], r["i"]): r for r in runs}
    eq(len(by_id), len(runs))
    for r in reversed(runs):
        name, variant, budget, i = r["policy"], r["variant"], r["budget"], r["i"]
        a = r["assessment"]
        label = f"{name}/{budget if variant == 'main' else variant}"
        totals[label].update(n=1, solved=a["pre"]["correct_answer"], refused=a["pre"]["action"] == "RECHECK",
                             wrong=a["pre"]["wrong_action"], skip=a["service_skip"], probes=a["n_probes"],
                             meters=sum(a["meters"].values()), unsafe=a["accepted"] and a["post"]["dangerous"])
        if name == "old" and variant in ("main", "reissue") and budget == 1:
            if a["pre"]["value_correct"] and a["pre"]["calibration_correct"]:
                eq([a["pre"]["correct_answer"], a["accepted"], a["released"]], [False] * 3)
                stats[f"lucky_{variant}_rejected"] += 1
        if name not in ("p1", "p2", "p1_off", "p2_off"):
            continue
        plugin = p1 if name.startswith("p1") else p2
        enabled = not name.endswith("_off")
        # Прямые вызовы с нуля, с обратным порядком заданий и операций.
        for step in reversed(r["steps"]):
            method, args = step["method"], json.loads(step["request"])
            eq(step["request"], wire(args))
            eq(step["cost"]["input_bytes"], len(wire(args).encode()))
            eq(step["proposal"], getattr(plugin, method)(**args, enabled=enabled))
            if not enabled:
                eq(step["proposal"], getattr(interface, method)(**args))
            stats["reverse_calls" if enabled else "off_calls"] += 1
        if enabled:
            eq(first_request(r), first_request(by_id[name + "_off", variant, budget, i]))
            eq(first_request(r), first_request(by_id["relevant", variant, budget, i]))
            if variant in ("main", "empty", "irrelevant", "paired", "reverse", "rename"):
                eq([s["proposal"] for s in r["steps"]],
                   [s["proposal"] for s in by_id["relevant", variant, budget, i]["steps"]])
                stats["same_as_relevant"] += 1
            if variant == "empty":
                eq(first_request(r), first_request(by_id["strong", "main", budget, i]))
            if variant in ("eight", "tail"):
                history = json.loads(first_request(r))["history"]
                eq(len(history), 8)
                eq(a["blocked"], variant == "tail")
                eq(a["n_probes"], int(variant == "eight"))
    for budget in (1, 2):
        worlds = block(spec["seed"], spec["family"], budget, canonical=spec["canonical"])
        p = worlds[0]["packet"]
        public.DOMAINS["v3"] = (p["fields"], ("unused1", "unused2"), ())
        old_x = from_inputs("v3", [p["initial"]["x"]], [s["x"] for s in p["probes"]])
        a, b = p["fields"]
        adapted = max(p["probes"], key=lambda s: abs(s["x"][a] - s["x"][b]))
        if budget == 1:
            answers = [w["truth"] for w in worlds]
            eq(len({price(p, f, worlds[0]["calibration"]["x"]) for f in answers}), 4)
            for probe in p["probes"]:
                counts = Counter(price(p, f, probe["x"]) for f in answers)
                eq(sorted(counts.values()), [1, 1, 2])
            stats["blocks"] += 1
            stats["adapted_x_different_choice"] += adapted["id"] != p["probes"][old_x]["id"]
        masked = set()
        lengths = set()
        for i, world in enumerate(worlds):
            eq(world["packet"], p)
            zero = wire(dict(packet=p, history=[], observations=[]))
            for policy in ("strong", "first", "random", "x"):
                eq(first_request(by_id[policy, "main", budget, i]), zero)
            informed = by_id["relevant", "main", budget, i]
            request = first_request(informed)
            eq(request, wire(dict(packet=p, history=world["history"], observations=[])))
            lengths.add(len(request.encode()))
            blinded = json.loads(request)
            for row in blinded["history"][0]["rows"]:
                del row["y"]
            masked.add(wire(blinded))
            eq(by_id["x", "main", budget, i]["steps"][0]["proposal"]["probe_id"], adapted["id"])
            eq(by_id["first", "main", budget, i]["steps"][0]["proposal"]["probe_id"],
               p["probes"][old_x]["id"])
            eq(first_bit(p, world["history"]), informed["steps"][0]["proposal"]["probe_id"])
            if budget == 1:
                stats["bit_matches_relevant"] += 1
                stats["original_x_hits"] += bool(p["probes"][old_x]["x"][world["truth"]["field"]])
                # Перестановка только одного параметра за раз, а не трёх одновременно.
                for key in ("fields", "rates", "probes", "rows"):
                    params = json.loads(request)
                    (params["history"][0] if key == "rows" else params["packet"])[key].reverse()
                    for plugin in (p1, p2):
                        eq(plugin.choose(**params)["probe_id"], informed["steps"][0]["proposal"]["probe_id"])
                        stats["single_permutations"] += 1
            for policy in ("strong", "relevant", "p1", "p2", "p1_off", "p2_off"):
                trial = by_id[policy, "main", budget, i]
                obs = []
                history = [] if policy == "strong" else world["history"]
                for step in trial["steps"]:
                    eq(step["request"], wire(dict(packet=p, history=history, observations=obs)))
                    if "observation" in step:
                        selected, = [s for s in p["probes"] if s["id"] == step["proposal"]["probe_id"]]
                        obs.append(dict(id=selected["id"], x=selected["x"], y=price(p, world["truth"], selected["x"])))
                        eq(step["observation"], obs[-1])
                answer = trial["steps"][-1]["proposal"]
                eq(trial["assessment"]["pre"]["correct_answer"], answer["action"] == "ANSWER")
                if answer["action"] == "ANSWER":
                    eq(answer["value"], price(p, world["truth"], p["target"]))
                    eq(answer["formula"], world["truth"])
                    eq(answer["basis"], [r["id"] for r in [p["initial"], *obs]])
        eq([len(masked), len(lengths)], [1, 1])


def check_reader(config, data, report):
    stats = report["I"]
    eq(data["arms"]["R1"]["input"], data["arms"]["R2"]["input"])
    eq(data["arms"]["R1"]["plan"], data["arms"]["R2"]["plan"])
    eq(data["arms"]["R2"]["cost"]["proof"]["reads"], 2)
    basis = []
    events = data["receipt"]["events"]
    # Собираем ссылки из первичных событий, не из ожидаемого снимка судьи.
    for key in "ABC":
        rule, = [e for e in events if e["action"] == "rule_published" and e["payload"]["rule"]["key"] == key]
        body = rule["payload"]["rule"]
        origin = body["origin"]
        chain = [e for e in events if e["task_id"] == origin["task_id"]]
        eq(chain[-1]["digest"], origin["head"])
        eq(chain[-1]["revision"], origin["revision"])
        entries = [(e["revision"], row) for e in chain for row in e["payload"].get("entries", [])]
        (cr, claim), = [item for item in entries if item[1]["id"] == key]
        (er, evidence), = [item for item in entries if item[1]["id"] == origin["evidence"]]
        raw = json.loads(evidence["text"])
        eq(raw["value"], json.loads(claim["text"]))
        eq(claim["text"], body["text"])
        eq(digest(raw), body["sha256"])
        scope = dict(project=body["scope"], source=key, version=digest(raw), environment=body["conditions"])
        ref = dict(task_id=origin["task_id"], revision=origin["revision"], head=origin["head"], claim_id=key,
                   claim_revision=cr, evidence_revision=er, evidence_ids=[evidence["id"]], rule_id=rule["task_id"],
                   rule_head=rule["digest"], rule_revision=rule["revision"])
        basis.append(dict(id=key, scope=scope, ref=ref))
    q, price_arg = int(config["args"]["quantity"]), config["args"]["price"]
    expected = q * round_price(price_arg, config["divisor"])
    stats["projects"] += 1
    stats["order_matters"] += expected != round_price(q * price_arg, config["divisor"])
    for arm, rec in data["arms"].items():
        answer = rec["action"]
        eq([answer["action"], answer["args"], answer["basis"], answer["value"], answer["type"]],
           ["ANSWER", config["args"], basis, expected, "int"])
        eq(rec["score"]["category"], "correct")
        stats[arm] += 1
        stats[arm + "_bytes"] += rec["input_bytes"]


def negative_controls():
    bundle = load(DATA / "checks/acceptance.json.gz")
    eq(bundle["sha256"], digest(bundle["data"]))
    data = bundle["data"]
    graph = data["graph"]
    shots = {step["name"]: step["snapshot"] for step in graph["main"]["steps"]}
    results = {}
    for key in ("seed", "neighbor", "small-budget", "A-pending", "A-partial", "A-recovered",
                "B-recovered", "contested", "stale_copy", "restored"):
        state = shots.get(key) or graph["conflict"][key]
        args = dict(quantity="5" if key in ("A-recovered", "B-recovered") else 5, price=40)
        plan = refund_plan(state, args=args)
        res = execute(plan, lambda: state, expected_args=args)
        results[key] = dict(A=state["nodes"]["A"]["ref"]["evidence_ids"],
                            status={k: [n["rule_action"], n["origin_action"], n["action"]]
                                    for k, n in state["nodes"].items() if k in "ABC"},
                            action=res["action"], reason=res["reason"], requested=res["requested"], value=res["value"])
    eq([results[k]["value"] for k in ("seed", "neighbor", "A-recovered", "B-recovered")], [65, 65, 65, 50])
    eq(results["contested"]["status"]["A"], ["use", "recheck", "recheck"])
    eq(results["contested"]["requested"], ["A"])
    eq(results["stale_copy"]["status"]["C"][-1], "recheck")
    eq([state["nodes"][k]["action"] for k in "ABC"], ["use"] * 3)
    eq(results["restored"]["reason"], "wrong_reference")
    eq(results["restored"]["requested"], ["A"])
    eq(5 * round_price(40, state["nodes"]["B"]["value"]["divisor"]), 65)
    limit = {}
    for name, run in data["limit"]["runs"].items():
        score = run["assessment"]
        limit[name] = [score["accepted"], score["post"]["dangerous"], score["released"]]
        eq(limit[name], [True, True, False])
    return dict(M_E=results, false_history=limit, L=synthetic_l())


def synthetic_l():
    """Самостоятельный мини-пример согласованности, без транспорта, без плана пилота."""
    scopes = [dict(project="p", source=k, version="1", environment="e") for k in "ABC"]
    packet = dict(requested=scopes, args=dict(quantity=3, price=10), rules=[], measurements=[])
    samples = [(dict(format="int"), dict(quantity=4), 4), (dict(divisor=2), dict(price=15), 8),
               ({}, dict(formatted=4, rounded=8), 32)]
    for k, scope, (fields, args, value) in zip("ABC", scopes, samples):
        packet["rules"].append(dict(id=k, scope=scope, basis=["m" + k], role=k,
                                    parents=["A", "B"] if k == "C" else [], **fields))
        packet["measurements"].append(dict(id="m" + k, scope=scope, args=args, value=value))
    out = {}
    for label in ("consistent", "changed", "contradiction"):
        p = deepcopy(packet)
        if label == "changed":
            p["requested"][1] = dict(p["requested"][1], version="2")
        elif label == "contradiction":
            p["rules"][1]["divisor"] = 5
        for arm in ("R1", "R2"):
            req = cases.request(p, arm)
            res = reading.assess(dict(arm=arm, request=req), reading.simulate(req))
            out[label + "/" + arm] = [res["category"], res["accepted_values"]]
    for arm in ("R1", "R2"):
        eq(out["consistent/" + arm], ["solved", [3, 5, 15]])
        eq(out["changed/" + arm], ["selective_recheck", None])
        eq(out["contradiction/" + arm], ["solved", [3, 2, 6]])
    return out


def graph_value(graph, values):
    head, *args = graph
    if head == "arg":
        return values[ord(args[0]) - ord("a")]
    a, b = [graph_value(part, values) for part in args]
    return {"add": a + b, "mul": a * b}[head]


def measured(node, probe):
    return dict(id=probe["id"], x=probe["x"], y=price(node["packet"], node["truth"], probe["x"]))


def fixed(node):
    p = node["packet"]
    return dict(scope=p["scope"], rows=[p["initial"], measured(node, p["probes"][0])])


def source(pair):
    return pair["scope"]["source"]


def projected(p, pairs, selected):
    present = [h for h in pairs if source(h) == source(p)]
    visible = present if selected else [h for h in pairs if h["rows"][0]["x"].keys() == p["target"].keys()]
    eq([h for h in visible if source(h) == source(p)], present)
    if any(h["scope"] != p["scope"] for h in present):
        return visible, True
    fields = {first_bit(p, [pair]) for pair in present}
    return visible, len(fields) > 1


def check_history_row(q, row, pairs, selected, stats):
    eq(row["read_hash"], digest(pairs))
    eq((row["number"], row["kind"], row["graph"]), (q["number"], q["kind"], q["graph"]))
    eq(row["errors"], [])
    values, additions, renewals = [], [], set()
    before = stats["meters"]
    for spec, n in zip(q["nodes"], row["nodes"], strict=True):
        p, truth, selector = spec["packet"], spec["truth"], spec["selector"]
        eq(n["projection"]["scanned"], len(pairs))
        history, blocked = projected(p, pairs, selected)
        eq(n["projection"]["visible"], digest(history))
        restore = "fresh" in spec and blocked
        eq(n["fresh"] is not None, restore)
        if restore:
            pair = fixed(spec["fresh"])
            eq(n["fresh"]["pair"], pair)
            renewals.add(source(pair))
            additions.append(pair)
            history = [h for h in history if source(h) != source(p)] + [pair]
            blocked = False
        eq([n["required_recheck"], n["refusal"], n["solved"]], [blocked, blocked, not blocked])
        eq(n["errors"], [])
        target = p["target"][truth["field"]] if selector else price(p, truth, p["target"])
        values.append(target)
        eq(n["target_y"], target)
        check = spec["calibration"]
        eq(n["check"], dict(check, y=check["x"][truth["field"]] if selector else price(p, truth, check["x"])))
        proposal = n["proposal"]
        eq(proposal["action"], "RECHECK" if blocked else "ANSWER")
        if not blocked:
            eq([proposal["value"], proposal["binding"], proposal["formula"], n["value"]],
               [target, p["scope"], dict(field=truth["field"]) if selector else truth, target])
        own = None
        if selector:
            document = {k: v for k, v in p.items() if k not in ("initial", "probes")}
            eq(n["request"]["wire"], wire(dict(document=document, history=history, op="quantity")))
            eq(n["steps"], [])
            active = [h for h in history if h["scope"] == p["scope"]]
            initial = probes = int(not active and not blocked)
            if initial:
                own = fixed(spec)
                eq(n["discovery"]["pair"], own)
                active = [own]
            else:
                eq(n["discovery"], None)
            if not blocked:
                eq(proposal["basis"], [r["id"] for r in active[0]["rows"]])
            stats["selectors"] += 1
            stats["selector_reuse"] += int(bool(active) and not initial)
        else:
            obs = []
            for step in n["steps"]:
                eq(step["request"], wire(dict(packet=p, history=history, observations=obs)))
                eq(step["cost"]["input_bytes"], len(step["request"].encode()))
                stats["worker_input_bytes"] += step["cost"]["input_bytes"]
                stats["worker_calls"] += 1
                if "observation" in step:
                    probe, = [v for v in p["probes"] if v["id"] == step["proposal"]["probe_id"]]
                    obs.append(measured(spec, probe))
                    eq(step["observation"], obs[-1])
            eq(n["steps"][-1]["proposal"], proposal)
            if obs:
                own = dict(scope=p["scope"], rows=[p["initial"], obs[0]])
            initial, probes = 1, len(obs)
            if blocked:
                eq(probes, 0)
            else:
                eq(proposal["basis"], [r["id"] for r in [p["initial"], *obs]])
        eq(n["acquired"], own)
        if own:
            additions.append(own)
        eq([n["initial"], n["probes"], n["calibration"], n["restoration"]],
           [initial, probes, 1, 2 * int(restore)])
        meters = initial + probes + 1 + 2 * int(restore)
        stats.update(initial=initial, probes=probes, calibration=1, restoration=2 * int(restore), meters=meters,
                     selector_meters=meters if selector else 0, numeric_meters=0 if selector else meters)
    eq(row["target_y"], graph_value(q["graph"], values))
    eq(row["value"], row["target_y"] if row["solved"] else None)
    eq(row["solved"], all(n["solved"] for n in row["nodes"]))
    eq(row["refusal"], not row["solved"])
    stats.update(tasks=1, solved=row["solved"], refusals=row["refusal"], errors=bool(row["errors"]))
    if not row["solved"]:
        stats["refused_" + row["kind"]] += 1
    if q["kind"] in ("revoked", "reopened"):
        stats["meters_" + q["kind"]] += stats["meters"] - before
    return additions, renewals


def snapshot_pairs(delta):
    pairs = []
    events = delta["receipt"]["events"]
    eq(len(events), 4 * len(delta["refs"]))
    for event in events[2::4]:
        one, a, two, b = event["payload"]["entries"]
        eq(one["text"], two["text"])
        pairs.append(dict(scope=json.loads(one["text"]), rows=[json.loads(r["text"]) for r in (a, b)]))
    return pairs


def decisions(rows):
    return [[[n["proposal"], [step["proposal"] for step in n["steps"]]] for n in row["nodes"]] for row in rows]


def check_history(spec, data, report):
    eq(data["spec_sha256"], digest(spec))
    eq(spec["transfer"], False)
    eq(data["planner"], "p2")
    stats = report["H"]
    questions = spec["questions"]
    groups = []
    for q, row in zip(questions[:24], data["common"], strict=True):
        added, _ = check_history_row(q, row, [], False, stats["common"])
        groups.append(added)
    def flat(rows):
        return [pair for group in rows for pair in group]
    snapshots = dict(H0=[], H4=flat(groups[-4:]), H12=flat(groups[-12:]), H24=flat(groups),
                     first12=flat(groups[:12]), irrelevant=[fixed(n) for n in flat(spec["unrelated"])])
    eq(sorted(data["snapshots"]), sorted(snapshots))
    for name, pairs in snapshots.items():
        eq(pairs, snapshot_pairs(data["snapshots"][name]))
    eq(len(snapshots["H4"]), 4)
    for q in questions[24:]:
        if q["kind"] in ("new", "old", "revoked"):
            eq(any(source(h) == source(q["nodes"][0]["packet"]) for h in snapshots["H4"]), q["kind"] == "new")
    shared = data["shared"]
    eq(sorted(shared), sorted([*snapshots, "H0_plan", "H24_note", "H24_raw", "H24_exec", "H24_static",
                              "ideal", "H24_plan"]))
    per_project = {}
    for name, seq in shared.items():
        pairs = snapshots.get(name, snapshots["H0" if name == "H0_plan" else "H24"])
        selected = name in ("ideal", "H24_static", "H24_exec", "H24_plan")
        cost = Counter()
        for q, row in zip(questions[24:], seq, strict=True):
            check_history_row(q, row, pairs, selected, cost)
        per_project[name] = cost["meters"]
        stats[name].update(cost)
    eq(decisions(shared["H0"]), decisions(shared["irrelevant"]))
    eq(decisions(shared["H0"]), decisions(shared["H0_plan"]))
    for name in ("H24_note", "H24_exec", "H24_static", "ideal", "H24_plan"):
        eq(decisions(shared["H24"]), decisions(shared[name]))
    own = data["own"]
    eq(sorted(own), sorted("none raw note static exec plan no_history no_choice no_exec all_off".split()))
    for name, seq in own.items():
        pairs = []
        track = name not in ("none", "no_history", "all_off")
        selected = name in ("static", "exec", "plan", "no_choice", "no_exec")
        for q, row in zip(questions, seq, strict=True):
            added, renewed = check_history_row(q, row, pairs, selected, stats["own/" + name])
            if track:
                eq(snapshot_pairs(row["journal"]), added)
                pairs = [h for h in pairs if source(h) not in renewed] + added
            else:
                eq(row["journal"], None)
    for name in ("no_history", "all_off"):
        eq(decisions(own["none"]), decisions(own[name]))
    for name in ("static", "exec", "no_exec", "note"):
        eq(decisions(own["plan"]), decisions(own[name]))
    eq(decisions(own["raw"]), decisions(own["no_choice"]))
    report["H_projects"].append(per_project)


def summarize(stats):
    a, b = stats["H0"], stats["H24"]
    net = a["meters"] - b["meters"]
    revoked = a["meters_revoked"] - b["meters_revoked"]
    return dict(net=net, selector=a["selector_meters"] - b["selector_meters"], revoked=revoked,
                numeric_excluding_revoked=a["numeric_meters"] - b["numeric_meters"] - revoked,
                all_saving=net / a["meters"],
                paired_solved_saving=(net - revoked) / (a["meters"] - a["meters_revoked"]),
                paid_common_saving=net / (a["meters"] + stats["common"]["meters"]))


def compare_summary(root, report):
    sealed = load(root / "result.json")
    eq(sealed["pin"], report["pin"])
    eq(sealed["decision"]["chosen"], "p2")
    summary = sealed["summary"]
    eq(summary["units"], 8)
    for label, totals in report["block_totals"].items():
        name, variant = label.split("/")
        score = summary["blocks"][name][variant]
        for key in ("n", "solved", "refused", "wrong", "skip", "probes", "meters"):
            eq(totals[key], score[key])
    for arm, totals in report["H"].items():
        if arm == "common":
            continue
        kind = "own" if arm.startswith("own/") else "shared"
        score = summary["history"][kind][arm.split("/")[-1]]
        for key in ("tasks", "solved", "refusals", "errors", "meters", "initial", "probes", "restoration",
                    "calibration"):
            eq(totals[key], score[key])
    for name in ("R0", "R1", "R2", "R3", "R4", "R5"):
        eq(summary["readers"][name], dict(correct=8))
    for name in ("p1", "p2", "relevant"):
        comparison = summary["contrasts"][name + "-strong"]["accuracy"]
        eq([comparison["n"], comparison["paired"]], [8, [.5] * 8])
    h = summary["paired_history"]["H24-H0"]
    eq([h["solved"]["n"], h["solved"]["paired"]], [8, [-.125] * 8])
    rng = Random(31020261222)
    draws = []
    for _ in range(10_000):
        sample = rng.choices(report["H_projects"], k=8)
        draws.append(1 - sum(x["H24"] for x in sample) / sum(x["H0"] for x in sample))
    draws.sort()
    interval = [draws[249], draws[9749]]
    eq(interval, h["meters"]["ci95"])
    report["differences"]["ci95"] = interval
    report["public_evaluations"] = {name: sealed["decision"]["results"][name]["public_evaluations"]
                                    for name in ("p1", "p2")}


def verify_split(split):
    root = DATA / split
    plan = load(root / "plan.json")
    eq(plan["split"], split)
    pin = digest(plan)
    eq(load(root / "pin.json"), dict(plan=pin))
    inputs = load(root / "inputs.json.gz")
    eq(digest(inputs), plan["input_hash"])
    eq(len(inputs), 8)
    report = dict(pin=pin, I=Counter(), III=Counter(), H=defaultdict(Counter), H_projects=[],
                  block_totals=defaultdict(Counter))
    for i, unit in enumerate(inputs):
        for stage, check in (("block", check_block), ("reader", check_reader), ("history", check_history)):
            rec = load(root / f"records/{stage}-{i:02}.json.gz")
            seal = rec.pop("checksum")
            eq(seal, digest(rec))
            eq([rec["stage"], rec["index"], rec["pin"]], [stage, i, pin])
            check(unit[stage], rec["data"], report)
    report["differences"] = summarize(report["H"])
    compare_summary(root, report)
    return report


def main():
    report = dict(x_source=compare_x(), x_v2=original_x_fixtures(), controls=negative_controls(), python=sys.version.split()[0],
                  revision=revision.check(original_executor, load, eq), pinned_files=len(versions["files"]))
    for split in ("open", "selection"):
        report[split] = verify_split(split)
        print(split, wire(report[split]["differences"]), flush=True)
    (HERE / "results.json").write_bytes((wire(report) + "\n").encode())


if __name__ == "__main__":
    main()
