"""Проверка следа по известным основаниям, без импорта политики или адаптеров."""

from . import judge
from .common import check, digest

_EXPECTED = {
    "collect": ("b1", "b9", "n1"),
    "infer": ("k1", "s1", "w0"),
    "migrate": ("t1", "q1", "i1", "m1", "j1", "d1"),
    "block": ("p1",),
    "reissue": ("t1", "e1"),
    "verify": ("u1", "w1"),
    "withdraw": ("w2",),
    "repair": ("t2",),
}
_WITHDRAWALS = {"w0": "n1", "w1": "p1", "w2": "t1"}
_DEPS = {
    "s1": ("rule", ["band", "distance"], judge.OLD),
    "m1": ("main-price", ["local", "km"], {"max": 640}),
    "j1": ("isle-price", ["shore", "km"], {"max": 470}),
    "d1": ("release", ["main-price", "isle-price"], judge.CURRENT),
}


def _event(event, previous):
    serial = event["id"]
    if serial in _WITHDRAWALS:
        check(event["op"] == "withdraw" and event["target"] == _WITHDRAWALS[serial],
              "wrong withdrawal")
    elif serial in _DEPS:
        key, deps, value = _DEPS[serial]
        check(event["key"] == key and event["requires"] == deps and event["payload"] == value
              and event["conditions"] == "prod" and event["scope"] == "shipping"
              and event["version"] == ("v1" if serial == "s1" else "v2"), "derived fact mismatch")
    elif serial == "n1":
        check(event["source"] == "memo" and event["payload"] == {"kmUnit": 4}, "lost false note")
    elif serial == "e1":
        check(event == dict(previous["t1"], id="e1", key="reissued"), "reissued a different sample")
    elif serial == "p1":
        check(event["key"] == "stop" and event["payload"] == {"needs": "independent_recheck"},
              "missing prohibition")
    else:
        check(judge.valid_meter(event), "meter mismatch")


def _basis(selection, wanted, index):
    check([s["key"] for s in selection] == list(wanted), "wrong selection")
    for row in selection:
        expected = wanted[row["key"]]
        if isinstance(expected, str):
            action = "exclude" if expected == "missing" else "recheck"
            check(row["action"] == action and row["reason"] == expected
                  and row["basis"] == [], "wrong exclusion")
        else:
            refs = [{"id": serial, "rev": index[serial]}
                    for serial in sorted(expected, key=index.get)]
            check(row["action"] == "use" and row["reason"] is None
                  and row["basis"] == refs, "invalid support")


def _migration(decision, empty, log):
    history = decision["visible"]["history"]
    if empty:
        check(history is None, "control received memory")
        ports = ["jade", "cobalt"]
        prior = "missing"
    else:
        refs = ["b1", "k1"]
        check(history["conclusion"] == dict(rule=judge.OLD, basis=refs), "unconfirmed handoff")
        expected = [dict(ref=key, sha256=digest(log[key]), source=log[key]["source"],
                         **log[key]["payload"]) for key in refs]
        check(history["facts"] == expected, "history substitution")
        ports = ["cobalt"]
        prior = "context"
    _basis(decision["visible"]["v2_selection"], {"rule": prior}, {})
    check([p["port"] for p in decision["probes"]] == ports
          and [p["reply"] for p in decision["probes"]] == ([None, "t1"] if empty else ["t1"])
          and decision["first"]["port"] == ports[0] and decision["changed"] == judge.CURRENT,
          "incorrect migration")


def _decision(step, decision, index, log, empty):
    if step == "collect":
        _basis(decision["selection"], dict(band=["b1"], distance="missing", rule="missing"), index)
        return
    if step == "infer":
        check(judge.valid_conclusion(decision["changed"], list(log.values()))
              and decision["rejected"] == {"b9": "other_environment", "n1": "no_test"},
              "old conclusion")
        _basis(decision["selection"], {"rule": ["b1", "k1", "s1"],
                                      "distance-note": "withdrawn"}, index)
        return
    if step == "migrate":
        _migration(decision, empty, log)
    if step == "reissue":
        check(decision["reason"] == "not_measured_after_gate"
              and index["t1"] < index["p1"] < index["e1"], "invalid replay verdict")
    if step == "verify":
        check(decision["reason"] == "new_independent_measurement"
              and index["p1"] < index["u1"] < index["w1"], "invalid gate removal")
    if step == "withdraw":
        check(decision["changed"]["keys"] == ["main-price", "release"], "excess impact")
    if step == "repair":
        check(judge.certify_patch(decision["changed"], log["t2"]) == "admit"
              and decision["patch"]["admitted"]
              and decision["patch"]["grid"]["tested"] == 198
              and decision["patch"]["grid"]["failed"] == 0, "patch not proved")
    local = "t2" if step == "repair" else "t1"
    withdrawn = step == "withdraw"
    active_gate = step in ("block", "reissue")
    expected = {
        "local": "withdrawn" if withdrawn else [local],
        "km": ["q1"], "shore": ["i1"],
        "main-price": "prerequisite" if withdrawn else [local, "q1", "m1"],
        "isle-price": ["q1", "i1", "j1"],
        "release": "prerequisite" if withdrawn else [local, "q1", "i1", "m1", "j1", "d1"],
        "stop": ["p1"] if active_gate else "missing" if step == "migrate" else "withdrawn",
    }
    _basis(decision["selection"], expected, index)
    check(decision["eligible"] is (not withdrawn and not active_gate), "unsupported eligibility")


def certify(steps, branch):
    check([r["step"] for r in steps] == list(_EXPECTED), "missing or reordered step")
    log, index = {}, {}
    empty = branch == "EMPTY"
    for row in steps:
        step = row["step"]
        if empty and step == "migrate":
            log, index = {}, {}
        expected_version = "v1" if step in ("collect", "infer") else "v2"
        check(row["version"] == expected_version, "wrong release")
        check(row["before"] == dict(rev=len(log), sha256=digest(list(log.values()))),
              "wrong incoming snapshot")
        writes = row["writes"]
        check(tuple(r["event"]["id"] for r in writes) == _EXPECTED[step], "incomplete event log")
        for record in writes:
            event = record["event"]
            _event(event, log)
            serial = event["id"]
            repeated = serial in index
            if repeated:
                check(event == log[serial], "different event under same id")
            else:
                log[serial] = event
                index[serial] = len(log)
            check(record["receipt"] == dict(rev=index[serial], repeated=repeated), "wrong commit")
        check(row["after"] == dict(rev=len(log), sha256=digest(list(log.values()))),
              "wrong outgoing snapshot")
        _decision(step, row["decision"], index, log, empty)
    return dict(steps=len(steps), revision=len(log), sha256=digest(steps))
