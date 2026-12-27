import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.applicability import observation_target

from functools import partial
from inspect import Parameter, signature
from itertools import product


def draft(options):
    return partial(observation_target, {"version": "v1"}, {"id": "c"},
                   {"source": "a", "conditions": "dev"}, {}, **options)


def missing(fn):
    return [p.name for p in signature(fn).parameters.values()
            if p.default is Parameter.empty]


options = dict(version="v1", conditions="dev", strict=False, legacy_selection=False)
scores = dict(cases=0, baseline_errors=0, signature_errors=0, executable=0, completed=0)
for flags in product((False, True), repeat=len(options)):
    provided = {k: options[k] for k, keep in zip(options, flags) if keep}
    fn = draft(provided)
    gaps = missing(fn)
    try:
        fn()
    except TypeError as error:
        if "required keyword-only" not in str(error):
            raise
        ready = False
    else:
        ready = True
    scores["cases"] += 1
    scores["executable"] += ready
    scores["baseline_errors"] += (provided == options) != ready
    scores["signature_errors"] += (not gaps) != ready
    scores["completed"] += fn(**{k: options[k] for k in gaps}) == (("dev", "v1"), None)

wrong = draft(dict(options, conditions="prod"))
print(json.dumps({"scores": scores, "wrong_environment": {"gaps": missing(wrong),
                                                        "result": wrong()}}))
