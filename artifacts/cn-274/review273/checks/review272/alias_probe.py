"""Public Store test for changes in conflict handling between bound and unbound plans."""
import argparse
import json
from pathlib import Path
import tempfile
import sys

TARGET = {"version": "v2", "conditions": "bench"}


def plan(key, text, cost):
    return dict(kind="experiment", id=key, text=text, cost=cost, seconds=1, risk=0,
                hypotheses=["a", "b"], outcomes=[dict(id="yes", excludes=["a"]),
                                                 dict(id="no", excludes=["b"])], **TARGET)


def start(db, key):
    task = db.create_task(key, "Locate fault", "Measure", version="v2",
                          required_conclusions=["b"])["id"]
    db.claim_task(task, expected_revision=1)
    entries = [dict(kind="claim", id=h, text=h, scope="service") for h in ("a", "b")]
    entries.extend([plan("scan.a", "test A", 1), plan("scan.b", "test B", 2)])
    if key == "past":
        entries.append(plan("alias", "test B", 2))
    db.checkpoint_task(task, "Measure", "Plans", expected_revision=2, release=False, entries=entries)
    return task


def positive(claim, key, experiment, outcome):
    proof = dict(kind="evidence", id="proof."+key, text=claim, claim=claim, source="source."+key,
                 stance="supports", version="meter1", project_version="v2", conditions="bench")
    trial = dict(kind="attempt", id="trial."+key, text="Reading", experiment=experiment,
                 source=proof["source"], status="observed", hypotheses=["a", "b"], cost=2, seconds=1,
                 evidence_id=proof["id"], result="read", outcome=outcome, retry_when="next", **TARGET)
    return [proof, trial]


def negative(claim, conditions):
    return dict(kind="evidence", id="extra."+claim, text="Independent counterexample", claim=claim,
                source="independent."+claim, stance="contradicts", version="meter1",
                project_version="v2", conditions=conditions)


def run(db, extra_b, conditions):
    current, past = start(db, "current"), start(db, "past")
    binding = lambda task, experiment: dict(task_id=task, experiment=experiment, method="read.b",
                                           hit=["yes"], miss=["no"])
    policy = dict(workspace="lab", task_id=current, scope="service", **TARGET,
                  bindings=[binding(task, "scan.b") for task in (current, past)])

    def write(rev, entries):
        db.checkpoint_task(past, "Next", "Reading", expected_revision=rev, release=False, entries=entries)

    def capture(mapping=policy):
        answer = db.recommend(current, policy=mapping, objective="note_rank", compare_history=True, **TARGET)
        return dict(recommended=answer["recommended"], reason=answer["reason"], warnings=answer["warnings"],
                    estimates={r["id"]: r["estimate"] for r in answer["ranked"]},
                    observations={r["attempt"]: [r["reason"], r["used"]] for r in answer["observations"]})

    write(3, positive("b", "1", "scan.b", "yes") + positive("a", "2", "alias", "no")
          + ([negative("b", "stage")] if extra_b else []))
    before = capture()
    write(4, [negative("a", conditions)])
    after = capture()
    with_binding = capture(dict(policy, bindings=[*policy["bindings"], binding(past, "alias")]))
    write(5, [dict(kind="withdraw", target="extra.a", reason="revoke")])
    restored = capture()
    db.audit()
    return dict(extra_b=extra_b, added_conditions=conditions, before=before, after=after,
                after_if_alias_bound=with_binding, restored=restored)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    args = parser.parse_args()
    root = args.repo.resolve(strict=True)
    sys.path.insert(0, str(root))
    import continuum_next
    assert Path(continuum_next.__file__).resolve() == root / "continuum_next/__init__.py"
    results = []
    for extra_b in (False, True):
        for conditions in ("stage", "bench"):
            with tempfile.TemporaryDirectory() as work:
                db = continuum_next.Store(Path(work) / "probe.db", actor="reviewer", strict=True)
                results.append(run(db, extra_b, conditions))
    print(json.dumps(dict(version=continuum_next.__version__, cases=results), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
