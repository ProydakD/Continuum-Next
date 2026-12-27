import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.applicability import project_version

import itertools


def case(rule, claim, version):
    task = {"version": "task"}
    if rule:
        task["rule"] = "policy"
    obs = {"claim": claim}
    if version != "absent":
        obs["project_version"] = version
    return task, obs, project_version(task, obs)


rows = [case(*args) for args in itertools.product(
    (False, True), ("rule", "basis"), ("absent", None, "seen"))]
history = [case(False, "basis", "absent"), case(False, "basis", "seen"),
           case(True, "basis", "absent")]
holdout = [row for row in rows if row not in history]
guards = ["True", "'rule' in t", "o['claim'] != 'rule'",
          "'rule' in t and o['claim'] != 'rule'"]
terms = ["t.get('version')", "o.get('project_version')",
         "o.get('project_version', t.get('version'))",
         "o.get('project_version') or t.get('version')"]


def errors(code, sample):
    return sum(eval(code, {"__builtins__": {}}, {"t": t, "o": o}) != expected
               for t, o, expected in sample)


survivors = {}
for guard, yes, no in itertools.product(guards, terms, terms):
    expression = f"{yes} if {guard} else {no}"
    program = compile(expression, "<local-grammar>", "eval")
    if not errors(program, history):
        survivors[expression] = errors(program, holdout)
print(json.dumps({"holdout": len(holdout), "compatible": survivors,
                  "baseline_errors": errors(terms[0], holdout)}))
