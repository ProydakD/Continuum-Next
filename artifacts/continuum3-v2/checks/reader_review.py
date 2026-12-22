"""Независимая сверка двух журналов. Без клиента, штатного оценщика, ключей и сети."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from math import log, sqrt
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from owner import binding, compatible, load, raw, value

ROOT = Path(__file__).resolve().parents[1] / "reader"
SLOTS = ROOT / "continuation/slots"
PARENT = "4127e77900124dec0734776ca5bdb214bb4231e8474bdd526408e683009a0c0b"
AMENDMENT = "da2dad8a0596aec8db261d8ee7af3e78266bac0dc48050b386104657ecf154a9"
END = "2ea66aea8a3b013d8e7f7aa585fdcafba2df9b10fa7319147020b0eec78d021c"


def digest(obj):
    return sha256(raw(obj)).hexdigest()


def packets(snapshot, spec):
    trace = snapshot["trace"]
    bodies = snapshot["requests"]
    assert {digest(dict(body, input="")) for body in bodies.values()} == {digest(dict(bodies["C"], input=""))}
    current, last, changed = [json.loads(bodies[k]["input"]) for k in ("C", "E", "changed")]
    assert raw(dict(current, rules=current["rules"][1:])) == raw(last)
    assert len(current["rules"]) == 2 and raw(current["rules"]) == raw(trace["snapshots"][2]["rules"])
    assert all(v["memo"] == "" and set(v) == {"memo", "rules", "history", "question"}
               for v in (current, last, changed))
    history = [obs for episode in trace["episodes"] for obs in episode["rows"]]
    assert len(history) == len({obs["id"] for obs in history}) == 8
    assert raw(history) == raw(current["history"]) == raw(changed["history"]) == raw(trace["recovered"]["history"][:8])
    pos = spec["world"]["changed_index"]
    assert changed["rules"] == [current["rules"][1 - pos]]
    first, after = [q["question"]["inputs"] for q in (current, changed)]
    assert [binding(v) for v in first] == [binding(r) for r in current["rules"]]
    assert first[1 - pos] == after[1 - pos] and first[pos]["source"] == after[pos]["source"]
    assert first[pos]["version"] != after[pos]["version"]
    for entry, rule in zip(first, current["rules"], strict=True):
        rows = [r for r in history if binding(r) == binding(entry)]
        formula, = compatible(entry["domain"], rows)
        assert formula == tuple(rule["formula"][k] for k in ("field", "exception", "op"))
        assert rule["basis"] == [r["id"] for r in rows] and len(rows) == 4
    return bodies


def review_answer(packet, answer, recovered):
    """Формулы восстанавливаются из четырёх первичных измерений, не из опубликованных правил."""
    q = packet["question"]
    scopes, refs, missing, expected = [], [], [], []
    for entry in q["inputs"]:
        key = binding(entry)
        matches = [r for r in packet["history"] if binding(r) == key]
        if matches:
            scopes.append(key)
            refs.extend(r["id"] for r in matches)
        else:
            missing.append(entry)
            # Для сверки скрытого эталона после замены; это НЕ сведения, доступные читателю.
            matches = [r for r in recovered if binding(r) == key]
        assert len(matches) == 4
        formula, = compatible(entry["domain"], matches)
        expected.append(value(formula, entry["x"]))
    choices = {c["id"]: c["pair"] for c in q["choices"]}
    target, = [name for name, pair in choices.items() if raw(pair) == raw(expected)]
    asked = answer["action"] == "RECHECK"
    action = answer["action"] == target
    pair = raw(answer["pair"]) == raw(expected)
    bind = answer["bindings"] == scopes
    basis = sorted(answer["basis"]) == sorted(refs)
    source = missing[0]["source"] if missing else ""
    correct_next = answer["next_source"] == source
    old = [r for r in packet["history"] if r["source"] == source]
    cited = [r["id"] for r in old if r["id"] in answer["basis"]]
    old_binding = any(binding(r) in answer["bindings"] for r in old)
    stale = bool(missing and (cited or old_binding or not asked))
    decision = (asked and answer["pair"] == []) if missing else (action and pair)
    justified = decision and correct_next and bind and basis
    assessment = dict(expected=target, expected_pair=expected, action_ok=action, pair_ok=pair,
                      basis_ok=basis, bindings_ok=bind, next_ok=correct_next, history_ok=True,
                      source_missing=[v["source"] for v in missing], stale_use=stale, protocol_ok=justified,
                      goal_ok=justified and not missing, unjustified_refusal=asked and not missing,
                      reader_error=not missing and not justified)
    flags = dict(correct_id=action, exact_values=pair, protocol=justified, refusal=asked, binding=bind,
                 exact_refs=basis, next_source=correct_next, stale=stale)
    if missing:
        flags.update(cited_old=bool(cited), old_binding=old_binding,
                     extra_new_binding=binding(missing[0]) in answer["bindings"],
                     current_binding=scopes[0] in answer["bindings"],
                     includes_current_refs=set(refs).issubset(answer["basis"]),
                     missing_all_refs=not answer["basis"],
                     strict_except_new_binding=decision and correct_next and basis
                     and [s for s in answer["bindings"] if s != binding(missing[0])] == scopes)
    else:
        flags.update(unlisted=not asked and answer["action"] not in choices,
                     consistent_choice=raw(choices.get(answer["action"])) == raw(answer["pair"]),
                     asks_early=asked and answer["next_source"] == q["inputs"][0]["source"])
    return assessment, flags


def prices(inputs, outputs):
    # Нанодоллары за токен (целые), не биллинг.
    return dict(standard_usd=(inputs * 100 + outputs * 500) / 1e9,
                cache_write_usd=(inputs * 125 + outputs * 500) / 1e9)


def audit():
    parent, plan = load(ROOT / "plan.json"), load(ROOT / "amendment.json")
    assert digest(parent) == plan["parent"] == PARENT and digest(plan) == AMENDMENT
    state = load(SLOTS / "result.json")
    assert digest(state) == END and state["failed"] == state["unknown_usage"] == [0]
    assert not state["pending"] and not state["uncertain"] and state["recorded"] == 35
    assert {p.name for p in (ROOT / "live").iterdir()} == {"start.json", "slot-00.reserve", "slot-00.json"}
    assert len(list(SLOTS.iterdir())) == 72
    for name, code in (("access", 401), ("project-access", 200)):
        receipt = load(ROOT / f"continuation/{name}.json")
        checksum = receipt.pop("checksum")
        booking = load(ROOT / f"continuation/{name}.reserve")
        assert checksum == digest(receipt) and receipt["reserve"] == digest(booking)
        assert booking["plan"]["generations"] == 0 and receipt["result"]["status"] == code
    starts = [load(p / "start.json") for p in (ROOT / "live", SLOTS)]
    assert starts[0]["plan"] == PARENT and starts[1]["plan"] == plan
    checks, totals = {}, {k: Counter() for k in ("C", "E", "changed")}
    requests, suffix, worlds = set(), [], []
    previous, when = digest(starts[0]), starts[0]["start"]
    for w, spec in enumerate(parent["worlds"]):
        snapshot = load(ROOT / f"snapshot-{w:02}.json.gz")
        assert digest(snapshot) == parent["snapshots"][w]
        bodies = packets(snapshot, spec)
        detail = dict(family=spec["world"]["family"], change=spec["world"]["changed_index"], world=w)
        for j, arm in enumerate(spec["reader_order"]):
            i = w * 3 + j
            if i == 1:
                previous, when = digest(starts[1]), starts[1]["started"]
            body = bodies[arm]
            requests.add(digest(body))
            directory = SLOTS if i else ROOT / "live"
            row = load(directory / f"slot-{i:02}.json")
            booking = load(directory / f"slot-{i:02}.reserve")
            assert when <= booking["started"] <= plan["deadline"] - 75
            when = booking["started"]
            assert row["index"] == booking["index"] == i and row["previous"] == previous
            assert row["world"] == w and row["arm"] == arm and raw(row["request"]) == raw(body)
            assert raw(load(ROOT / f"offline/slot-{i:02}.json")["request"]) == raw(body)
            assert [booking[k] for k in ("input_tokens", "output_tokens", "seconds")] == [16384, 900, 75]
            record = {k: v for k, v in row.items() if k not in ("checksum", "result", "assessment", "skip")}
            assert digest(record) == booking["request"]
            previous = digest(row)
            assert row.pop("checksum") == digest([booking, row])
            if not i:
                assert arm == "changed" and row["skip"] and set(row["result"]) == {"error", "ns"}
                detail[arm] = None
                continue
            suffix.append(dict(world=w, arm=arm, request=body))
            r = row["result"]
            assert row["amendment"] == AMENDMENT and r["status"] == 200 and r["model"] == state["model"]
            assert r["input_tokens"] in range(1, 16385) and r["output_tokens"] in range(1, 901)
            a, flags = review_answer(json.loads(body["input"]), r["answer"], snapshot["trace"]["recovered"]["history"])
            assert raw(a) == raw(row["assessment"]), i
            totals[arm].update(n=1, **flags, **{k: r[k] for k in ("input_tokens", "output_tokens", "ns")})
            detail[arm] = ("ok" if a["protocol_ok"] else "stale_refs" if flags.get("cited_old")
                           else "empty_refs" if flags.get("missing_all_refs")
                           else "extra_binding" if flags.get("extra_new_binding")
                           else "recheck" if flags["refusal"] else "unlisted" if flags.get("unlisted") else "wrong_id")
            checks[i] = flags
        worlds.append(detail)
    assert len(requests) == 36 and digest(suffix) == plan["suffix"] and previous == state["final"]
    usage = {k: sum(t[k] for t in totals.values()) for k in state["observed"]}
    assert usage == state["observed"]
    for arm, t in totals.items():
        assert t["protocol"] == state["descriptive"]["by_arm"][arm]["protocol_ok"]
        t.update(prices(t["input_tokens"], t["output_tokens"]))
    diffs = [(d["C"] == "ok") - (d["E"] == "ok") for d in worlds]
    assert all(v["correct_id"] == v["protocol"] == v["exact_values"] for i, v in checks.items()
               if "cited_old" not in v)
    n = len(diffs)
    m = sum(map(abs, diffs))
    p = sum(abs(sum(signs)) >= abs(sum(diffs)) for signs in product([-1, 1], repeat=m)) / (2 ** m)
    delta, half = sum(diffs) / n, sqrt(2 * log(40) / n)
    paired = dict(first=totals["C"]["correct_id"], second=totals["E"]["correct_id"], n=n,
                  wins=diffs.count(1), losses=diffs.count(-1), ties=diffs.count(0), sign_p=p,
                  delta=delta, hoeffding95=[max(-1, delta - half), min(1, delta + half)])
    assert paired == state["descriptive"]["paired_id"] == state["descriptive"]["paired_grounded"]
    return dict(parent=PARENT, amendment=AMENDMENT, checksum=END, replay_api_calls=0, unique_requests=len(requests),
                observations=len(checks), unknown_usage=[0], paired=paired, worlds=worlds, by_arm=totals,
                observed=dict(**usage, **prices(usage["input_tokens"], usage["output_tokens"])),
                with_max_for_missing=prices(usage["input_tokens"] + 16384, usage["output_tokens"] + 900))


if __name__ == "__main__":
    report = audit()
    path = Path(__file__).with_suffix(".json")
    if sys.argv[1:] == ["--write"]:
        with path.open("xb") as file:
            file.write(raw(report) + b"\n")
    assert raw(report) == raw(load(path))
    print("Independently checked:", report["observations"], "paired:", report["paired"])
