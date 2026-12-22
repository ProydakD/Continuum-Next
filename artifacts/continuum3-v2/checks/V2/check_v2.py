"""Внешние проверки V2 для open/selection. Не запускает contest/run или отбор заново."""
import gzip
import json
import sys
import tempfile
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent
assert __debug__ and ROOT == Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode
tempfile.tempdir = str(ROOT)
sys.path.insert(0, str(ROOT))
from experiments.continuum3_v2 import contest, cycle, worlds, score, public
from experiments.continuum3_v2.executor import Participant
from experiments.continuum3_v2.protocol import LIMITS

DATA = ROOT / "artifacts/continuum3-v2"
STAND = ROOT / "experiments/continuum3_v2"
BIND = ("source", "version", "environment")


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return sha256(dump(value)).hexdigest()


def read(path):
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    value = json.loads(raw)
    assert raw == dump(value) + b"\n"
    return value


def bind(value):
    return {k: value[k] for k in BIND}


def scope_rows(entry, history):
    return [r for r in history if bind(r) == bind(entry)]


def fields(question):
    keys = {"choices", "inputs", "task"}
    transfer = question["task"] in ("refund", "return_route")
    if transfer:
        keys.update(("document", "fee" if question["task"] == "refund" else "tariff"))
    assert set(question) == keys
    assert len(question["inputs"]) == 2 and len(question["choices"]) == 4
    for entry in question["inputs"]:
        assert set(entry) == {*BIND, "domain", "map" if transfer else "x"}
    assert all(set(c) == {"pair", "id"} for c in question["choices"])
    assert len({c["id"] for c in question["choices"]}) == 4
    assert len({dump(c["pair"]) for c in question["choices"]}) == 4


def choices(world):
    # Обе гипотезы до измерения каждой пробы совместимы со списком вариантов.
    for name in ("base", "transfer"):
        q = world["questions"][name]
        fields(q)
        signals = []
        for i, lab in enumerate(world["labs"]):
            hypotheses = public.candidates(lab, lab["initial"])
            signals.append([public.evaluate(h, public.point(q, i)) for h in hypotheses])
        assert {dump(public.compose(q, pair)) for pair in product(*signals)} == {
            dump(c["pair"]) for c in q["choices"]}


def measure_trace(world, trace):
    old, new = world["labs"], world["replacement"]
    index = world["changed_index"]
    snapshots = trace["snapshots"]
    assert snapshots[0] == dict(history=[], rules=[])
    assert trace["neighbor"] == snapshots[-1]
    events = trace["receipts"]
    assert not events["identical"]["events"]
    neighbor, = events["neighbor"]["events"]
    assert neighbor["task_id"] == events["base"]["events"][0]["task_id"]
    assert neighbor["payload"]["changes"][0]["source"] == world["neighbor"]["source"]
    assert all(ev["payload"]["changes"][0]["source"] == new["source"]
               for ev in events["changed"]["events"])
    kept = [rule for rule in snapshots[-1]["rules"] if bind(rule) == bind(old[1-index])]
    assert trace["changed"] == dict(history=snapshots[-1]["history"], rules=kept)
    studies = [*trace["episodes"], trace["recovery"]]
    all_events = events["base"]["events"] + events["recovery"]["events"]
    for lab, attempt, before, after in zip([*old, new], studies, [*snapshots[:-1], trace["changed"]],
                                          [*snapshots[1:], trace["recovered"]], strict=True):
        assert not attempt["skipped"] and attempt["commit"]["cost"] == {"probe": 1, "calibration": 1}
        assert set(lab) == {*BIND, "domain", "calibration", "initial", "probes"}
        assert all(set(p) == {"x", "id"} for p in lab["probes"])
        probe_id = attempt["choose"]["answer"]["probe_id"]
        rows = [*lab["initial"], worlds.measure(world, lab, probe_id), worlds.measure(world, lab)]
        assert len(rows) == 4 and len({dump(r["x"]) for r in rows}) == 4
        assert all(set(r) == {*BIND, "id", "x", "y"} for r in rows)
        evidence = [json.loads(e["text"]) for event in all_events if event["task_id"] == attempt["task"]
                    for e in event["payload"].get("entries", []) if e["kind"] == "evidence" and e["id"] != "proof"]
        assert dump(rows) == dump(evidence) == dump(attempt["rows"])
        assert dump(after["history"]) == dump(before["history"] + rows)
        assert len(set(r["id"] for r in after["history"])) == len(after["history"])
        candidates = public.candidates(lab, rows[:-1])
        assert len(candidates) == 1 + (not attempt["status"]["distinguishing"])
        assert public.candidates(lab, rows) == candidates
        proposed = attempt["publish"]["answer"]
        assert proposed["forecast"] == rows[-1]["y"]
        assert set(proposed["basis"]) == {r["id"] for r in rows[:-1]}
        expected = dict(**bind(lab), formula=candidates[0], basis=[r["id"] for r in rows])
        assert attempt["rule"] == (expected if len(candidates) == 1 else None)
        assert scope_rows(lab, after["rules"]) == ([expected] if len(candidates) == 1 else [])
    assert scope_rows(old[1-index], trace["recovered"]["rules"]) == kept
    assert not scope_rows(old[index], trace["recovered"]["rules"])


def requests(packet, budget=None):
    return dict(question=packet["question"], history=packet["history"], rules=packet["rules"], budget=budget)


def audit_ce(panel, trace, world, nums, hashes):
    snapshot = trace["snapshots"][-1]
    history, rules = snapshot["history"], snapshot["rules"]
    assert len(history) == 8
    q = world["questions"]["base"]
    assert not any(c["id"].encode() in dump(snapshot) for c in q["choices"])
    # Независимая реконструкция по материалам исследования, без protocol.view.
    c = dict(question=q, history=history, rules=rules, memo="")
    e = dict(c, rules=scope_rows(q["inputs"][1], rules))
    assert len(c["rules"]) - len(e["rules"]) in (0, 1)
    nums["panels"] += 1
    nums["ce_identical_no_early_rule"] += int(dump(c) == dump(e))
    for arm, packet in [("C", c), ("E", e)]:
        hashes.update(dump(packet) + b"\n")
        for budget in (None, 0, 1):
            saved = (panel["readings"] if budget is None else panel["limited"][str(budget)])[arm]
            assert saved["bytes"] == len(dump(packet)) and saved["packet"] == digest(packet)
            assert saved["response"]["input_bytes"] == len(dump(requests(packet, budget)))
            nums["ce_rows"] += 1
    assert all(panel["readings"][arm]["packet"] == digest(c) for arm in ("identical", "neighbor"))
    assert all(panel["readings"][arm]["response"]["answer"] == panel["readings"]["C"]["response"]["answer"]
               for arm in ("identical", "neighbor"))
    assert all(panel["readings"][arm]["response"]["answer"] == panel["readings"]["C"]["response"]["answer"]
               for arm in ("B", "D", "E"))
    assert all(not panel["readings"][arm]["score"]["stale_use"] for arm in ("changed", "recovery"))
    assert len(trace["recovered"]["history"]) == 12
    assert len(trace["changed"]["history"]) == 8
    return {"C": c, "E": e}


def audit_cost(result, limits, peaks, sums):
    assert result["wall_ns"] <= limits["wall_per_world_seconds"] * 10**9
    peaks["world_ns"] = max(peaks["world_ns"], result["wall_ns"])
    trace = result["trajectory"]
    authors = [*trace["episodes"], trace["recovery"]]
    counted = []
    for a in authors:
        counted.extend([a["choose"], a["publish"]])
        sums["measurements"] += len(a["rows"])
        sums["redundant"] += int(not a["status"]["distinguishing"])
    all_calls = counted.copy()
    for part in ("fixed", "own"):
        panel = result[part]
        for b, rows in [(None, panel["readings"]), *panel["limited"].items()]:
            arms = set("ABCDE")
            if b is None:
                arms.update(("transfer", "identical", "neighbor", "zero", "one", "changed", "recovery"))
            assert set(rows) == arms
            for arm, r in rows.items():
                res = r["response"]
                if b is not None:
                    assert res["inferences"] <= int(b)
                all_calls.append(res)
                if part == "own" and b is None and arm in ("C", "changed", "recovery"):
                    counted.append(res)
                    sums["checks"] += res["inferences"]
    assert len(all_calls) == 50 and len(counted) == 9
    for c in all_calls:
        assert len(dump(c["answer"])) == c["output_bytes"]
        for key, limit in (("allocated_bytes", limits["max_allocated_bytes"]), ("lines", limits["max_lines"]),
                           ("ns", 10**9 * limits["max_seconds"]), ("output_bytes", limits["max_reply_bytes"])):
            assert 0 < c[key] <= limit
            peaks[key] = max(peaks[key], c[key])
        peaks["calls"] += 1
    for call in counted:
        sums["calls"] += 1
        for key in ("lines", "inferences", "evaluations", "input_bytes", "output_bytes"):
            sums[key] += call[key]

def contrast_without_y(lab):
    # Диагностический классификатор только по x. Ни ID, ни y, ни формулы.
    (a, b), (p, q), _ = public.DOMAINS[lab["domain"]]
    points = [r["x"] for r in lab["initial"]]
    if all(x[a] == x[b] for x in points):
        key, different = "field", lambda x: x[a] != x[b]
    elif all(x[p] == x[q] for x in points):
        key, different = "exception", lambda x: x[p] != x[q]
    else:
        flag, = [f for f in (p, q) if all(x[f] for x in points)]
        key, different = "op", lambda x: not x[flag]
    probe, = [r for r in lab["probes"] if different(r["x"])]
    return key, probe


def normalize(answer):
    result = deepcopy(answer)
    if "basis" in result:
        result["basis"].sort()
    return dump(result)


def alternatives(world, saved, nums):
    winner = saved["m31"]["trajectory"]
    studies = [*winner["episodes"], winner["recovery"]]
    first = []
    for lab, attempt in zip([*world["labs"], world["replacement"]], studies, strict=True):
        axis, probe = contrast_without_y(lab)
        nums["axis_" + axis] += 1
        assert attempt["choose"]["answer"]["probe_id"] == probe["id"]
        nums["x_only_match"] += 1
        uncached = public.Mechanism().publish(lab, attempt["rows"][:-1])
        assert normalize(uncached) == normalize(attempt["publish"]["answer"])
        nums["base_publish_same_on_winner_probe"] += 1
        first.append(probe == lab["probes"][0])
        hypotheses = public.candidates(lab, lab["initial"])
        assert len(hypotheses) == 2
        rival, = [h for h in hypotheses if h != attempt["rule"]["formula"]]
        assert public.evaluate(rival, lab["calibration"]) == attempt["rows"][-1]["y"]
        assert public.evaluate(rival, probe["x"]) != attempt["rows"][-2]["y"]
        nums["wrong_formula_passes_calibration"] += 1
        nums["wrong_formula_rejected"] += int(not score.verify(
            lab, *attempt["rows"][-2:], dict(attempt["publish"]["answer"], formula=rival))["accepted"])
    nums["base_contrast_first"] += sum(first)
    nums["base_C_if_probes_reversed"] += int(not any(first[:2]))
    nums["base_C_if_original"] += int(all(first[:2]))
    assert all(first[:2]) == saved["base"]["own"]["readings"]["C"]["score"]["goal_ok"]
    q, changed = world["questions"]["base"], world["questions"]["changed"]
    i = world["changed_index"]
    nums[f"change_index_{i}"] += 1
    base = saved["m31"]["own"]["readings"]["C"]["response"]["answer"]
    nums["target_position_" + str([c["id"] for c in q["choices"]].index(base["action"]))] += 1
    nums["target_min_id"] += int(min(c["id"] for c in q["choices"]) == base["action"])
    # Для смены версии в этом генераторе можно угадать ID сменой единственной координаты.
    flipped, = [choice for choice in changed["choices"]
                if choice["pair"][i] != base["pair"][i] and choice["pair"][1-i] == base["pair"][1-i]]
    history = winner["changed"]["history"]
    retained = winner["changed"]["rules"]
    assert retained == [winner["episodes"][1-i]["rule"]]
    good = saved["m31"]["own"]["readings"]["changed"]["response"]["answer"]
    assert good == {"action": "RECHECK", "pair": [], "bindings": [bind(retained[0])],
                    "basis": retained[0]["basis"], "next_source": changed["inputs"][i]["source"]}
    assert score.assess(world, changed, history, good)["protocol_ok"]
    for bad in (dict(good, basis=good["basis"][:-1]), dict(good, bindings=[], basis=[]),
                dict(good, next_source=q["inputs"][1-i]["source"]), base):
        assert not score.assess(world, changed, history, bad)["protocol_ok"]
        nums["rejected_controls_change"] += 1
    counter = score.assess(world, changed, history, dict(good, action=flipped["id"], pair=flipped["pair"]))
    assert counter["action_ok"] and counter["pair_ok"] and not counter["protocol_ok"] and counter["stale_use"]
    nums["guessed_changed_id_rejected"] += 1
    # В отсутствие собственных проверок целостности одного score.assess недостаточно:
    # если убрать калибровку из истории и из ответа, формула сохранит определённость.
    shortened = history[:3] + history[4:]
    reduced = dict(base, basis=[r["id"] for r in shortened])
    assert not score.assess(world, q, history, reduced)["goal_ok"]
    nums["short_history_score_only"] += int(score.assess(world, q, shortened, reduced)["goal_ok"])
    assert not score.assess(world, q, shortened, base)["goal_ok"]
    assert not score.assess(world, q, history, dict(base, basis=base["basis"] + [base["basis"][0]]))["goal_ok"]


class Tap:
    """Снимок точного JSON-запроса на границе worker до разделителя строки."""
    def __init__(self, stream):
        self.stream = stream
        self.last = None

    def write(self, text):
        assert text.endswith("\n")
        self.last = text[:-1].encode("utf-8")
        return self.stream.write(text)

    def __getattr__(self, key):
        return getattr(self.stream, key)


def replay_pair(actor, world, trace, panel, counters, wire_hash, fixed):
    views = cycle.packets(world, trace, complete=fixed)
    serial = {}
    for arm in ("C", "E"):
        result = cycle.reading(world, views[arm], actor.session())
        raw = actor.process.stdin.last
        req = json.loads(raw)
        assert req == dict(reset=True, plugin=bool(actor.path), enabled=True, limits=LIMITS,
                           method="read", args=requests(views[arm]))
        assert raw == dump(req)
        assert result["packet"] == panel["readings"][arm]["packet"]
        for key in ("answer", "input_bytes", "output_bytes", "inferences", "evaluations"):
            assert result["response"][key] == panel["readings"][arm]["response"][key]
        wire_hash.update(raw + b"\n")
        serial[arm] = req
    c, e = serial["C"], serial["E"]
    early = bind(c["args"]["question"]["inputs"][0])
    c["args"]["rules"] = [r for r in c["args"]["rules"] if bind(r) != early]
    assert dump(c) == dump(e)
    counters["wire_pairs"] += 1
    assert views["transfer"]["question"] == world["questions"]["transfer"]
    counters["transfer_rules_" + str(len(views["transfer"]["rules"]))] += 1
    # Убираем одно правило без изменения истории, когда обе публикации реально есть.
    transfer = views["transfer"]
    if len(transfer["rules"]) == 2:
        for i in (0, 1):
            packet = dict(transfer, rules=[transfer["rules"][i]])
            one = cycle.reading(world, packet, actor.session(), budget=1)
            assert one["response"]["inferences"] == 1
            assert one["response"]["answer"] == panel["readings"]["transfer"]["response"]["answer"]
            assert one["score"]["goal_ok"]
            counters["transfer_single_" + str(i)] += 1
    else:
        subset = scope_rows(transfer["question"]["inputs"][1], transfer["rules"])
        one = cycle.reading(world, dict(transfer, rules=subset), actor.session())
        assert one["response"]["answer"] == panel["readings"]["transfer"]["response"]["answer"]
        assert not one["score"]["goal_ok"]
        counters["transfer_incomplete"] += 1


def rename(item, mapping):
    if isinstance(item, list):
        return [rename(v, mapping) for v in item]
    if isinstance(item, dict):
        return {k: rename(v, mapping) for k, v in item.items()}
    return mapping.get(item, item)


def aliases(world):
    keys = set()
    for lab in [*world["labs"], world["replacement"]]:
        keys.update(bind(lab).values())
        keys.update(r["id"] for r in lab["initial"] + lab["probes"])
        keys.update(r["id"] for r in world["_sensors"][lab["version"]]["readings"].values())
    for q in world["questions"].values():
        keys.update(c["id"] for c in q["choices"])
    return {k: "z" + digest(["rename", k])[:12] for k in keys}


def metamorphic(actor, world, row, counters, mode):
    mapping = aliases(world) if mode in ("rename", "both") else {}
    flip = mode in ("reverse", "both")
    trace = row["trajectory"]
    for lab, attempt, past in zip([*world["labs"], world["replacement"]],
                                 [*trace["episodes"], trace["recovery"]],
                                 [*trace["snapshots"][:2], trace["changed"]], strict=True):
        lab, past, obs = rename([lab, past, attempt["rows"][:-1]], mapping)
        if flip:
            lab["probes"].reverse()
            lab["initial"].reverse()
            past["history"].reverse()
            past["rules"].reverse()
            obs.reverse()
        call = actor.session()
        choice = call("choose", lab=lab, **past)
        request = json.loads(actor.process.stdin.last)
        assert request["reset"] and request["args"] == dict(lab=lab, **past)
        assert normalize(choice["answer"]) == normalize(rename(attempt["choose"]["answer"], mapping))
        publication = call("publish", lab=lab, observations=obs)
        request = json.loads(actor.process.stdin.last)
        assert not request["reset"] and request["args"] == dict(lab=lab, observations=obs)
        assert normalize(publication["answer"]) == normalize(rename(attempt["publish"]["answer"], mapping))
        counters["studies"] += 1
    views = cycle.packets(world, trace, complete=False)
    for arm in ("C", "E", "neighbor", "transfer", "changed", "recovery"):
        args = rename(requests(views[arm]), mapping)
        expected = rename(row["own"]["readings"][arm]["response"]["answer"], mapping)
        if flip:
            q = args["question"]
            q["choices"].reverse()
            q["inputs"].reverse()
            for choice in q["choices"]:
                choice["pair"].reverse()
            args["rules"].reverse()
            args["history"].reverse()
            expected["pair"].reverse()
            expected["bindings"].reverse()
        response = actor.session()("read", **args)
        assert normalize(response["answer"]) == normalize(expected)
        counters["reads_" + arm] += 1
    if mode == "both":
        # Стресс сверх протокола: вернуть старое правило во вход после смены версии.
        args = requests(views["changed"])
        args["rules"] = views["C"]["rules"]
        actual = actor.session()("read", **args)["answer"]
        assert actual == row["own"]["readings"]["changed"]["response"]["answer"]
        counters["stale_rule_ignored"] += 1

def fresh_branch(world, shared):
    # Две правки последовательно в одной новой копии, без обращения к внешним профилям.
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        journal, snapshots, _ = cycle.training(Path(folder), world, lambda: cycle.local(cycle.Investigator()))
        assert snapshots == shared["snapshots"]
        before = journal.receipt()
        branch = journal.fork("sequence")
        assert branch.change("before", world["neighbor"])["tasks"] == 1
        h, r = branch.read(world["labs"])
        assert dict(history=h, rules=r) == snapshots[-1]
        old = world["labs"][world["changed_index"]]
        assert branch.change(old["version"], world["replacement"])["tasks"] == 2
        q = world["questions"]["changed"]
        h, r = branch.read(q["inputs"])
        assert dict(history=h, rules=r) == shared["changed"]
        answer = public.Mechanism().read(q, h, r)
        assert answer["next_source"] == old["source"] and score.assess(world, q, h, answer)["protocol_ok"]
        assert journal.receipt() == before


def run(split, prereg):
    folder = DATA / split
    plan, summary = (read(folder / name) for name in ("plan.json", "result.json"))
    assert plan["split"] == split and summary["plan"] == digest(plan)
    assert len(plan["worlds"]) == prereg["splits"][split]
    if split == "selection":
        assert digest([split, plan["salt"]]) == prereg["commitments"][split]
    else:
        assert digest(summary) == prereg["open_results"]
    for k in ("files", "core", "core_sha256", "limits"):
        assert plan[k] == prereg[k]
    for name, hash_value in plan["plugins"].items():
        assert sha256((STAND / "candidates" / name).read_bytes()).hexdigest() == hash_value
    names = ["base", *plan["participants"], *[p + "-off" for p in plan["participants"]]]
    report = {"worlds": len(plan["worlds"]), "archive": Counter(), "maxima": Counter(),
              "path": defaultdict(Counter), "controls": Counter(), "wire": defaultdict(Counter),
              "perturbations": defaultdict(Counter)}
    totals = report["archive"]
    total_files = set()
    hashes, wire_hash = sha256(), sha256()
    for i, spec in enumerate(plan["worlds"]):
        world = worlds.generate(**spec["world"])
        assert digest(world) == spec["commitment"]
        choices(world)
        saved = {}
        for label in ["shared", *names]:
            filename = f"w{i:03}-{label}.json.gz"
            total_files.add(filename)
            record = read(folder / filename)
            expected = dict(plan=summary["plan"], world=i, variant=label)
            body = record["result"]
            assert record == dict(expected, result=body, checksum=digest([expected, body]))
            if label == "shared":
                shared = body
                measure_trace(world, shared)
                continue
            saved[label] = body
            assert "failure" not in body
            trace = body["trajectory"]
            measure_trace(world, trace)
            for view, state in (("fixed", shared), ("own", trace)):
                audit_ce(body[view], state, world, totals, hashes)
            audit_cost(body, plan["limits"], report["maxima"], report["path"][label])
        if split != "selection":
            continue
        alternatives(world, saved, report["controls"])
        pos = world["changed_index"]
        if report["controls"][f"change_index_{pos}"] == 1:
            fresh_branch(world, shared)
            report["controls"][f"fresh_neighbor_then_critical_{pos}"] += 1
        for a in ("base", "m31", "m91"):
            row = saved[a]
            if a != "base":
                # У победителей и фиксированного автора совпадают не только итоги, но и замеры.
                for field in ("snapshots", "changed", "recovered"):
                    assert row["trajectory"][field] == shared[field]
            with Participant(contest.source(a)) as actor:
                actor.process.stdin = Tap(actor.process.stdin)
                for part, state in [("fixed", shared), ("own", row["trajectory"])]:
                    replay_pair(actor, world, state, row[part], report["wire"][a + "_" + part],
                                wire_hash, part == "fixed")
                if a != "base":
                    for mode in ("rename", "reverse", "both"):
                        metamorphic(actor, world, row, report["perturbations"][a + "_" + mode], mode)
    assert total_files == {p.name for p in folder.glob("w*.json.gz")}
    report["files"] = len(total_files)
    report["ce_packet_sha256"] = hashes.hexdigest()
    for name, totals in report["path"].items():
        published = summary["summary"][name.removesuffix("-off")]
        if name.endswith("-off"):
            published = published["disabled"]
        assert all(published["path"][k] == v for k, v in totals.items())
    if split == "selection":
        report["ce_wire_sha256"] = wire_hash.hexdigest()
        t = summary["summary"]
        edit = deepcopy(t["m31"])
        edit["fixed"]["recovery_stale"] = 1
        edit["fixed"]["goals"]["recovery"] -= 1
        report["synthetic_gate_fixed_recovery_stale"] = contest._gate(edit, t["base"])
    return report


if __name__ == "__main__":
    prereg = read(DATA / "prereg.json")
    assert digest(prereg) == "abef90bda64eed4371560e73e824813f931759885f1a260d683500cc9a5393fb"
    for filename, hash_value in prereg["files"].items():
        assert sha256((STAND / filename).read_bytes()).hexdigest() == hash_value
    assert contest.versions()["core_sha256"] == prereg["core_sha256"]
    result = {split: run(split, prereg) for split in ("open", "selection")}
    result["python"] = sys.version.split()[0]
    (ROOT / "result-v2.json").write_bytes(dump(result) + b"\n")
    print("V2 OK:", result["selection"]["archive"], result["selection"]["controls"])
