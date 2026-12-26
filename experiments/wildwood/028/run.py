import json
import subprocess


def example(name):
    return json.loads(subprocess.check_output(["git", "show", "e80a19d:examples/" + name + ".json"]))

from copy import deepcopy
from pathlib import Path
import re
from continuum_next.ledger import Ledger
from continuum_next.planning import recommend


def scenes(plan, pair, check):
    ledger = Ledger()
    ledger.publish(plan, "editor", 2)
    answers = []
    for i, batch in enumerate((pair, [check]), 3):
        try:
            ledger.publish(batch, "reviewer", i)
            packet = ledger.packet(dict(workspace="lab", id="lesson", revision=i, head="draft"))
            answer = recommend(packet, version="v1", conditions="export-16")
            answers.append([answer["recommended"], len(answer["remaining_hypotheses"])])
        except ValueError:
            break
    return answers


def run():
    doc = Path("docs/planning.md").read_text(encoding="utf-8").split("## Если источник изменился")[1]
    pair = json.loads(re.search(r"```json\s*(.*?)```", doc, re.S)[1])
    check = json.loads(re.search(r'`(\{"kind":"verification".*?\})`', doc)[1])
    plan = example("plan")
    variants = [
        ("base", True, {}, {}),
        ("caption", True, {"text": "Пересчёт"}, {}),
        ("order", True, {"hypotheses": pair[1]["hypotheses"][::-1]}, {}),
        ("outcome", False, {"outcome": "complete"}, {}),
        ("subset", False, {"hypotheses": ["filter", "input"]}, {}),
        ("missing_link", False, {"evidence_id": None}, {}),
        ("same_revision", False, {}, {"version": pair[0]["version"]}),
        ("absent_record", False, {}, {"target": "other"}),
    ]
    failures = {k: [] for k in ("syntax", "literal", "first", "both", "both_bound")}
    observed = {}
    desired = [["compare", 2], ["trace", 5]]
    for name, valid, change, update in variants:
        edited = deepcopy(pair)
        for key, value in change.items():
            if value is None:
                del edited[1][key]
            else:
                edited[1][key] = value
        verification = check | update
        outcome = scenes(plan, edited, verification)
        observed[name] = outcome
        criteria = dict(syntax=json.loads(json.dumps(edited)) == edited,
                        literal=edited == pair and verification == check,
                        first=outcome[:1] == desired[:1], both=outcome == desired,
                        both_bound=outcome == desired and edited[1].get("evidence_id") == verification["target"])
        for criterion, passed in criteria.items():
            if passed != valid:
                failures[criterion].append(name)
    return dict(observed=observed, failures=failures)


print(json.dumps(run()))
