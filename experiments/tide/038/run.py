import json
from itertools import combinations, product

from continuum_next.applicability import observation_target, project_version


def packets(revision, prerequisite):
    for rule, child, local in product((False, True), repeat=3):
        task = {"version": revision}
        if rule:
            task["rule"] = {"key": "policy"}
        obs = dict(claim=prerequisite if child else "rule", source="file",
                   version="build", conditions="local")
        if local:
            obs["project_version"] = revision
        yield dict(rule=rule, other_claim=child, absent=not local), task, obs


def learn():
    examples = [(f, project_version(task, obs) is None)
                for f, task, obs in packets("r1", "x")]
    for width in range(4):
        for terms in combinations(examples[0][0], width):
            if all(all(f[k] for k in terms) == blocked for f, blocked in examples):
                return terms
    return None


def trial():
    terms = learn()
    scores = {model: dict(fp=0, fn=0) for model in ("general", "never", "learned")}
    for f, task, obs in packets("r2", "new_dependency"):
        _, reason = observation_target(task, {"id": obs["claim"]}, obs, {},
                                       version="r2", conditions="local", strict=True)
        for model, guess in dict(general=True, never=not f["absent"],
                                 learned=terms is not None and not all(f[k] for k in terms)).items():
            if guess != (reason is None):
                scores[model]["fp" if guess else "fn"] += 1
    print(json.dumps(dict(train=8, test=8, terms=terms, scores=scores)))


if __name__ == "__main__":
    trial()
