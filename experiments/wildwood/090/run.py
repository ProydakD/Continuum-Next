"""Перенос одного контрпримера между проекциями из открытой лаборатории."""
from collections import Counter
from dataclasses import replace
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def load(directory):
    rev = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"
    path = Path(directory) / "cases.py"
    path.write_bytes(subprocess.check_output(["git", "show", f"{rev}:experiments/cn_sessions/cases.py"]))
    spec = spec_from_file_location("laboratory_cases", path)
    cases = module_from_spec(spec)
    spec.loader.exec_module(cases)
    return cases


def candidates(public):
    for args, _ in public:
        for i, sequence in enumerate(args):
            if isinstance(sequence, list) and len(sequence) > 1:
                for j in range(len(sequence)):
                    shorter = sequence[:j] + sequence[j+1:]
                    yield args[:i] + (shorter,) + args[i+1:]


def projection(case, actions, args):
    single = replace(case, public=((args, None),))
    return {key: single.check(key)[0]["actual"] for key in actions}


def breadth(outputs):
    return max(Counter(json.dumps(v, sort_keys=True) for v in outputs.values()).values())


def audit(catalog, case):
    # Подбор вопроса не использует expected из контрольной части.
    public = replace(case, hidden=())
    viable = [key for key in public.patches() if catalog.passes(public.check(key))]
    options = [(args, projection(public, viable, args)) for args in candidates(public.public)]
    selected = {"none": viable}
    questions = {}
    for label, pairs in (("first", options[:1]), ("minimax", sorted(options, key=lambda x: breadth(x[1])))):
        if not pairs or breadth(pairs[0][1]) == len(viable):
            selected[label] = viable
            continue
        args, outcomes = pairs[0]
        answer = catalog.reference(case.family, args)
        questions[label] = dict(args=args, answer=answer)
        selected[label] = [key for key in viable if outcomes[key] == answer]

    good = {key for key in viable if catalog.passes(case.check(key, hidden=True))}
    scores = {label: dict(remaining=len(keys), wrong=len(set(keys) - good),
                          good_lost=len(good - set(keys))) for label, keys in selected.items()}
    return dict(candidates=len(options), questions=questions, scores=scores)


with TemporaryDirectory() as work:
    cases = load(work)
    print(json.dumps({c.family: audit(cases, c) for c in cases.evaluation()}))
