"""Второй разметчик видит лишь состояние свидетельств и результаты двух вызовов."""
from argparse import ArgumentParser

from src.files import ROOT, dump, jsonl, oracle, read, rows, sha

HOME = ROOT / "audit" / "adjudication"
EVIDENCE = ROOT / "raw/oracle/heldout"


def stimuli():
    samples = rows(EVIDENCE / "executions.jsonl")
    probes = {(x["family"], x["event"], x["side"]): x["value"]["items"]
              for x in samples if x["purpose"] == "primary"}
    log = rows(EVIDENCE / "store.jsonl")
    cases, ids = [], {}
    for entry in log:
        if entry["repeat"] != 1:
            continue
        claim = entry["result"]["claim"]
        token = sha(["review-after-closure", entry["id"]])[:7]
        ids[token] = entry["id"]
        pair = [probes[entry["family"], entry["event"], side][entry["spec"]["slot"]]["value"]
                for side in ("before", "after")]
        case = dict(id=token, journal_state=claim["state"],
                    reasons=claim["reasons"], changed_revision=True, old=pair[0], new=pair[1],
                    complete=claim.get("complete_basis", False),
                    evidence=[{k: row.get(k) for k in ("active", "stance", "issue")}
                              for row in claim["evidence"]],
                    withdrawn=any(x["kind"] == "withdraw"
                                  and entry["spec"]["source"] == entry["spec"]["affected"]
                                  for x in entry["result"]["entries"]))
        cases.append(case)
    if len(cases) != len(ids) or len(cases) != 24:
        raise ValueError("Check assignment set")
    return sorted(cases, key=lambda x: x["id"]), ids


def compare():
    cases, ids = stimuli()
    if rows(HOME/"questions.jsonl") != cases or read(HOME/"map.json") != ids:
        raise ValueError("Different blinded questions")
    expected = {x["id"]: x for x in oracle("heldout", "a_key")}
    actual = read(HOME/"reply.json")
    if set(expected) != set(ids.values()) or set(ids) != set(actual):
        raise ValueError("Different assignment coverage")
    result = []
    for token, key in sorted(ids.items()):
        a, t = actual[token], expected[key]
        match = (set(a) == {"action", "basis"} and a["action"] == t["action"]
                 and sorted(a["basis"]) == sorted(t["basis"]))
        result.append(dict(id=token, family=t["family"], event=t["event"], action=a["action"],
                           basis=a["basis"], expected_action=t["action"], expected_basis=t["basis"],
                           match=match))
    return dict(records=result, matched=sum(r["match"] for r in result), n=len(cases),
                reply_sha256=sha(HOME/"reply.json"), questions_sha256=sha(HOME/"questions.jsonl"),
                source="separate adjudicator after final measurements; no change to scoring")


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("op", choices=["prepare", "collect", "verify"])
    mode = p.parse_args().op
    if mode == "prepare":
        inputs, private = stimuli()
        jsonl(HOME/"questions.jsonl", inputs)
        dump(HOME/"map.json", private)
        print(sha(HOME/"questions.jsonl"))
    else:
        analysis = compare()
        if mode == "collect":
            dump(HOME/"agreement.json", analysis)
        if read(HOME/"agreement.json") != analysis:
            raise ValueError("Different adjudication")
        print("Independent action and reasons:", analysis["matched"], "/", analysis["n"])
