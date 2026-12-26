"""Перенос двух раздельных обещаний настоящего recommend между релизами."""
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def child():
    sys.path.insert(0, sys.argv[1])
    import continuum_next
    from continuum_next.planning import recommend
    sys.path.insert(0, str(Path.cwd() / "tests"))
    from test_273_pairs import packet, link, current
    from test_273_history import TARGET, reading, plan, fact

    previous = json.load(sys.stdin)
    result = []
    cases = product(("none", "main", "other"), ("stage", "bench", "absent"),
                    (True, False), (False, True))
    for index, (method, env, alias, hit) in enumerate(cases):
        designs = [plan("first", "scan"), plan("alias", "scan" if alias else "other")]
        entries = reading("first", "b", "yes") + reading("alias", "b" if hit else "a", "yes" if hit else "no")
        if env != "absent":
            entries.append(fact("other", "a", "contradicts", conditions=env))
        links = [link("now", "scan.b", "main"), link("past", "first", "main")]
        if method != "none":
            links.append(link("past", "alias", method))
        options = dict(history=[packet("past", designs, entries)], objective="note_rank",
                       policy=dict(workspace="lab", task_id="now", scope="service", bindings=links, **TARGET),
                       compare_history=True, **TARGET)
        now = current()
        report = recommend(now, **options)
        token = previous[index]["token"] if previous else report["snapshot"]
        try:
            recommend(now, **options, offset=1, snapshot=token)
            continued = True
        except ValueError as exc:
            if "snapshot changed" not in str(exc):
                raise
            continued = False
        votes = [[r["used"], r.get("vote")] for r in report["observations"]]
        result.append(dict(token=report["snapshot"], decision=[report["recommended"], votes], continued=continued))
    print(json.dumps([continuum_next.__version__, result]))


def compare(before, after):
    channels = [[a["decision"] == b["decision"], b["continued"]] for a, b in zip(before, after)]
    mask, rest = channels[0], channels[1:]
    return dict(inoculation=mask, cases=len(rest), carry_correct=sum(allows and actual for pair in rest
                for allows, actual in zip(mask, pair)),
                false_carry=sum(allows and not actual for pair in rest for allows, actual in zip(mask, pair)),
                forbid_all_lost=sum(map(sum, rest)), retain_all_wrong=sum(2-sum(pair) for pair in rest),
                cursor_accepted_despite_different_decision=sum(c and not d for d, c in rest))


def test():
    scores = {}
    previous, name = [], None
    with tempfile.TemporaryDirectory() as work:
        for rev in ("6d36dfa", "f61f5d3", "e80a19d"):
            archive = Path(work) / (rev + ".zip")
            subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), rev, "continuum_next"], check=True)
            version, cases = json.loads(subprocess.check_output([sys.executable, "-B", __file__, str(archive)],
                                                                input=json.dumps(previous), encoding="utf-8"))
            if previous:
                scores[name + ">" + version] = compare(previous, cases)
            previous, name = cases, version
    print(json.dumps(scores))


if len(sys.argv) > 1:
    child()
else:
    test()
