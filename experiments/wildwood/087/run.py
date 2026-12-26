"""Минимальное дерево бинарных проб известных модулей."""
from importlib.util import module_from_spec, spec_from_file_location
from itertools import combinations
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import TARGET, measurement, packet, policy
from test_273_pairs import TARGET as SCOPE, current, fact, link, packet as paired, plan, reading

REVS = ("81cf4bb6958ddf4a486e9e413508d943795e192f", "6d36dfa9293d495aede29a0e634b3e2f33cb194d",
        "f61f5d34e91d71d1543741b20d8e60582f91e470", "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e")


def module(name, rev, work):
    path = Path(work) / f"{name}_{rev}.py"
    path.write_bytes(subprocess.check_output(["git", "show", f"{rev}:continuum_next/{name}.py"]))
    spec = spec_from_file_location("continuum_next." + path.stem, path)
    loaded = module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def observe(recommend):
    def voice(extra):
        events = measurement("b", "hit")
        if extra:
            events += [measurement("b", "miss", hit=False, conditions="stage")[0]]
        past = packet("past", events)
        result = recommend(packet(), history=[past], objective="note_rank", policy=policy("past"), **TARGET)
        return result["observations"][0]["used"]

    attempts = reading("scan.b", "b", "yes") + reading("alias", "a", "no")
    attempts.append(fact("extra", "a", "contradicts", conditions="stage"))
    past = paired("past", [plan("scan.b", "B"), plan("alias", "B")], attempts)
    bindings = [link(key, "scan.b", "main") for key in ("now", "past")]
    mapping = dict(workspace="lab", task_id="now", scope="service", bindings=bindings, **SCOPE)
    rows = recommend(current(), history=[past], objective="note_rank", policy=mapping, **SCOPE)
    return dict(voice=voice(True), neutral=voice(False),
                dispute=any(r["reason"] == "conflicting_observations" for r in rows["observations"]),
                current_cursor=recommend(packet(), history=[], **TARGET)["snapshot"] == stamp)


def tree(keys):
    if len(keys) == 1:
        return 0, keys[0]
    options = []
    for field in answers[1]:
        groups = [[k for k in keys if answers[k][field] == b] for b in (False, True)]
        if all(groups):
            sub = [tree(group) for group in groups]
            options.append((1 + max(d for d, _ in sub), (field, [node for _, node in sub])))
    return min(options, default=(99, "ambiguous"))


with tempfile.TemporaryDirectory() as work:
    modules = [module("planning", rev, work) for rev in REVS]
    for m, rev in zip(modules, REVS):
        m.planning_history = module("planning_history", rev, work)
    stamp = modules[-1].recommend(packet(), history=[], **TARGET)["snapshot"]
    answers = {i: observe(m.recommend) for i, m in enumerate(modules, 1)}
    depth, root = tree(list(answers))
    fixed = min((n for n in range(1, 5) for subset in combinations(answers[1], n)
                 if len({tuple(row[k] for k in subset) for row in answers.values()}) == 4), default=None)
    modules[-1].planning_history = modules[0].planning_history
    hybrid = observe(modules[-1].recommend)
    guess = root
    while isinstance(guess, tuple):
        field, children = guess
        guess = children[hybrid[field]]
    print(json.dumps(dict(answers=answers, depth=depth, tree=root, fixed=fixed, hybrid=hybrid,
                          classified_as=guess, exact_match=hybrid in answers.values())))
