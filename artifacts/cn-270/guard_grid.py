"""Перебор сочетаний лимитов и оснований P2 после первичной приёмки.
Фабрики журналов из регрессии. На каждом входе проверяется только совет.
"""
from collections import Counter
import hashlib
from itertools import product
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "MODIFIED_FILE.zip"), str(HERE.parents[1] / "tests")]
from continuum_next import __file__ as product_file
from test_270_planning import PRIVATE, canonical, choose, measurement, packet, policy, withdraw


def scenarios():
    a, b = [measurement(method, key, hit=False) for method, key in zip("ab", "12")]
    failed = measurement("c", "3", status="failed")
    retry = dict(retry_failed=["try-3"])
    normal = packet("now", a, b)
    yield "ready", True, normal, {}
    yield "retry", True, packet("now", b, a, failed), retry
    yield "unrequested_retry", False, packet("now", b, a, failed), {}
    yield "second_failure", False, packet("now", a, b, failed, measurement("c", "4", status="failed")), retry
    yield "unknown", False, packet("now", a, b, measurement("c", "3", status="inconclusive")), {}
    yield "no_evidence", False, packet("now", a, measurement("b", "2", hit=False, evidence=False)), {}
    yield "withdrawn", False, packet("now", b, a, [withdraw("obs-1")]), {}
    yield "no_plan", False, packet("now", b, a, [withdraw("read-c")]), {}
    yield "counter", False, packet("now", b, a, measurement("a", "4")), {}
    yield "confirmed", False, packet("now", a, b, measurement("c", "3")), {}
    yield "profile", False, dict(normal, profile_issue="delivery_profile_changed"), {}
    yield "other_scope", False, normal, dict(policy=dict(policy(), scope="elsewhere"))
    for name, mapping in (("absent", []), ("duplicate", policy()["confirmations"] * 2),
                          ("wrong_outcome", [dict(experiment="read-c", hypothesis="c", outcome="y")])):
        yield name, False, normal, dict(policy=dict(policy(), confirmations=mapping))


def main():
    assert "MODIFIED_FILE.zip" in product_file
    inputs = HERE.parents[1] / "tests/test_270_planning.py"
    manifest = json.loads((HERE / "candidate270.snapshot.json").read_bytes())
    assert hashlib.sha256(inputs.read_bytes()).hexdigest() == manifest["files"]["tests/test_270_planning.py"]
    cases, reasons, failures = {}, Counter(), []
    for label, valid, current, extra in scenarios():
        snapshot = canonical([current, extra])
        count = expected = advised = 0
        for seconds, cost, risk, method, enabled, compare in product(
                (None, 0, 3, 4, 5), (None, 0, 1, 2, 3), (None, 0, 1, 2),
                ("score", "one_probe", "note_rank"), (False, True), (False, True)):
            limits = (seconds, cost, risk)
            affordable = all(cap is None or required <= cap for cap, required in zip(limits, (4, 2, 1)))
            want = valid and enabled and affordable
            result = choose(current, objective=method, direct_confirmation=enabled, compare_history=compare,
                            max_seconds=seconds, max_cost=cost, max_risk=risk, **extra)
            count += 1
            advised += result["recommended"] is not None
            expected += want
            reasons[result["reason"]] += 1
            ok = result["recommended"] == ("read-c" if want else None)
            ok &= (result["reason"] == "direct_observation_required") == want
            ok &= [r["id"] for r in result["ranked"]] == (["read-c"] if want else [])
            ok &= result["verified"] is False and "completion" not in result
            ok &= not want or (result.get("target"), result.get("required_outcome")) == ("c", "x")
            ok &= not compare or affordable or result["history_effect"]["without_attempts"] is None
            ok &= PRIVATE not in canonical(result) and canonical([current, extra]) == snapshot
            if not ok:
                failures.append([label, *limits, method, enabled, compare, result["recommended"], result["reason"]])
        cases[label] = dict(tested=count, expected=expected, advised=advised)
    print(json.dumps(dict(snapshot=manifest["sha256"], cases=cases, reasons=reasons, total=sum(reasons.values()),
                          differences=len(failures), examples=failures[:5]), indent=2, sort_keys=True))
    return 1 if failures else 0


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    raise SystemExit(main())
