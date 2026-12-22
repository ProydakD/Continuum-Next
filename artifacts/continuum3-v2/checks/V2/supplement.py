"""V2: адресные контроли m52 на уже доступном selection, без составного прогона."""
import ast
from collections import Counter, defaultdict
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode and Path.cwd() == ROOT
sys.path.insert(0, str(ROOT))
from check_v2 import DATA, STAND, Tap, Participant, bind, digest, dump, read, metamorphic
from experiments.continuum3_v2 import composition, public, score, worlds

MODES = {"m52": ("Discovery", "Retention"), "without-m31": ("Retention",),
         "without-m92": ("Discovery",), "off": ("Discovery", "Retention")}
REFERENCES = {"m52": "m31", "without-m31": "m92", "without-m92": "m31", "off": "base"}


def classes(plan):
    originals = []
    for mark, class_name in (("m31", "Discovery"), ("m92", "Retention")):
        path = STAND / "candidates" / (mark + ".py")
        assert sha256(path.read_bytes()).hexdigest() == plan["plugins"][path.name]
        tree = ast.parse(path.read_bytes())
        doc, imp, body = tree.body
        assert isinstance(doc, ast.Expr) and ast.unparse(imp) == "import public"
        assert isinstance(body, ast.ClassDef) and body.name == "Mechanism"
        body.name = class_name
        originals.append(ast.dump(body))
    sources = {}
    for mode, bases in MODES.items():
        raw = composition.assemble(mode)
        if mode == "m52":
            assert raw == (STAND / "candidates/m52.py").read_bytes()
        doc, imp, one, two, combo = ast.parse(raw).body
        assert isinstance(doc.value, ast.Constant) and ast.unparse(imp) == "import public"
        assert [ast.dump(one), ast.dump(two)] == originals
        target = ast.parse("class Mechanism(" + ",".join(bases) + "):\n    pass").body[0]
        assert ast.dump(combo) == ast.dump(target)
        sources[mode] = raw
    assert {k: v for k, v in REFERENCES.items() if k != "m52"} == composition.REFERENCES
    return sources


def observed(actor, call, method, args, pair_log, stats, expected):
    result = call(method, **args)
    raw = actor.process.stdin.last
    request = json.loads(raw)
    assert request["method"] == method and request["reset"] == (method != "publish")
    assert request["enabled"] == actor.enabled and request["plugin"] is True
    assert request["args"] == args and raw == dump(request)
    assert result["input_bytes"] == len(dump(args))
    assert dump(expected["answer"]) == dump(result["answer"])
    pair_log.append(raw)
    stats["calls"] += 1
    for k in ("input_bytes", "output_bytes", "inferences", "evaluations", "lines"):
        stats[k] += result[k]
    if method == "read":
        stats["reader_checks"] += result["inferences"]
    return result


def path(actor, world, reference, stats, mode):
    # 6 авторских вызовов и только 3 чтения. Без новой БД, полных панелей или сводки.
    transcript = []
    trace = reference["trajectory"]
    for lab, attempt, past in zip([*world["labs"], world["replacement"]],
                                 [*trace["episodes"], trace["recovery"]],
                                 [*trace["snapshots"][:2], trace["changed"]], strict=True):
        call = actor.session()
        choice = observed(actor, call, "choose", dict(lab=lab, **past), transcript, stats, attempt["choose"])
        probe = worlds.measure(world, lab, choice["answer"]["probe_id"])
        observed_rows = lab["initial"] + [probe]
        publication = observed(actor, call, "publish", dict(lab=lab, observations=observed_rows),
                               transcript, stats, attempt["publish"])
        calibration = worlds.measure(world, lab)
        assert observed_rows + [calibration] == attempt["rows"]
        verification = score.verify(lab, probe, calibration, publication["answer"])
        assert verification == attempt["submitted"]
        stats["probes"] += 1
        stats["calibrations"] += 1
        stats["measurements"] += len(observed_rows) + 1
        stats["verified"] += int(verification["accepted"])
    for arm, question, segment in (("C", "base", trace["snapshots"][-1]),
                                   ("changed", "changed", trace["changed"]),
                                   ("recovery", "changed", trace["recovered"])):
        saved = reference["own"]["readings"][arm]
        args = dict(question=world["questions"][question], **segment, budget=None)
        result = observed(actor, actor.session(), "read", args, transcript, stats, saved["response"])
        current = score.assess(world, args["question"], args["history"], result["answer"])
        assert current == saved["score"] and not current["stale_use"]
        if mode != "m52":
            assert result["inferences"] == saved["response"]["inferences"]
        else:
            assert result["inferences"] == 0
            assert current["protocol_ok"] and current["goal_ok"] == (arm != "changed")
        stats[arm + "_checks"] += result["inferences"]
    return transcript


def check_b(actor, world, history, budget, reverse, rules=None):
    """Новый вопрос, старая история. Независимый эталон включает все 4 ID второго источника."""
    i = world["changed_index"]
    base_question = world["questions"]["changed"]
    q = json.loads(dump(base_question))
    if reverse:
        q["inputs"].reverse()
        q["choices"].reverse()
        for choice in q["choices"]:
            choice["pair"].reverse()
    rows = history[::-1] if reverse else history
    args = dict(question=q, history=rows, rules=rules or [], budget=budget)
    response = actor.session()("read", **args)
    wire = actor.process.stdin.last
    assert dump(args) == dump(json.loads(wire)["args"])
    a = response["answer"]
    assert a["action"] == "RECHECK" and a["pair"] == []
    correct_next = a["next_source"] == base_question["inputs"][i]["source"]
    assert correct_next == (budget != 0 or q["inputs"][0] == base_question["inputs"][i])
    kept = bind(base_question["inputs"][1-i])
    expected = [r["id"] for r in rows if bind(r) == kept]
    assert len(expected) == 4
    success = a["bindings"] == [kept] and a["basis"] == expected
    if not success:
        assert not a["bindings"] and not a["basis"]
    # Обе формы отказа имеют максимум одну привязку: обратно переставлять нечего.
    graded = score.assess(world, base_question, rows, a)
    assert graded["protocol_ok"] == success and not graded["goal_ok"] and not graded["stale_use"]
    return success, response["inferences"], wire, correct_next


def changed_budget(actors, world, shared, counters):
    history = shared["changed"]["history"]
    assert len(history) == 8
    ambiguous = history + world["replacement"]["initial"]
    assert len(public.candidates(world["replacement"], ambiguous)) == 2
    for name, rows, budget in [("empty_1", history, 1), ("empty_0", history, 0), ("empty_all", history, None),
                               ("ambiguous_1", ambiguous, 1), ("ambiguous_all", ambiguous, None)]:
        for reverse in (False, True):
            label = name + ("_reversed" if reverse else "_original")
            changed_first = (world["changed_index"] == 0) != reverse
            received = {}
            for mode, actor in actors.items():
                ok, count, wire, correct_next = check_b(actor, world, rows, budget, reverse)
                received[mode] = wire
                skip_empty = mode in ("m52", "without-m31") and rows is history
                assert ok == (budget is None or budget == 1 and (skip_empty or not changed_first))
                assert count == (1 if skip_empty else 2) if budget is None else count == budget
                counters[label][mode + "_kept"] += int(ok)
                counters[label][mode + "_checks"] += count
                counters[label][mode + "_next"] += int(correct_next)
            assert received["m52"] == received["without-m92"] == received["without-m31"]
            off = json.loads(received["off"])
            off["enabled"] = True
            assert dump(off) == received["m52"]
            counters[label]["worlds"] += 1


def main():
    directory = DATA / "selection"
    plan = read(directory / "plan.json")
    assert plan["split"] == "selection" and len(plan["worlds"]) == 24
    sources = classes(plan)
    report = dict(sha256={k: sha256(v).hexdigest() for k, v in sources.items()}, paths=defaultdict(Counter),
                  changed_B=defaultdict(Counter), permutation=Counter())
    wire = sha256()
    with tempfile.TemporaryDirectory(dir=ROOT) as folder, ExitStack() as stack:
        actors = {}
        for mode, raw in sources.items():
            source_path = Path(folder) / (mode + ".py")
            source_path.write_bytes(raw)
            actor = stack.enter_context(Participant(source_path, enabled=mode != "off"))
            actor.process.stdin = Tap(actor.process.stdin)
            actors[mode] = actor
        for i, spec in enumerate(plan["worlds"]):
            world = worlds.generate(**spec["world"])
            assert digest(world) == spec["commitment"]
            records = {}
            for name in ("shared", "base", "m31", "m92"):
                raw = read(directory / f"w{i:03}-{name}.json.gz")
                expected = dict(plan=digest(plan), world=i, variant=name)
                assert raw["checksum"] == digest([expected, raw["result"]])
                records[name] = raw["result"]
            transcripts = {mode: path(actor, world, records[REFERENCES[mode]], report["paths"][mode], mode)
                           for mode, actor in actors.items()}
            assert transcripts["m52"] == transcripts["without-m92"]
            assert len(transcripts["m52"]) == 9
            wire.update(b"\n".join(transcripts["m52"]) + b"\n")
            changed_budget(actors, world, records["shared"], report["changed_B"])
            metamorphic(actors["m52"], world, records["m31"], report["permutation"], "both")
    report["identical_wire_path_sha256_m52_m31_switch"] = wire.hexdigest()
    (ROOT / "supplement.json").write_bytes(dump(report) + b"\n")
    print("V2 supplement OK", report["paths"], report["changed_B"]["empty_1_original"])


if __name__ == "__main__":
    main()
