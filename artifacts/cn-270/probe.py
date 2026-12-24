"""Одинаковый вход для клиентских архивов 2.6.1 и 2.7.0 (вне дерева)."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from continuum_next import __version__, ConflictError, Store, planning

scope = dict(version="v1", conditions="bench")
keys = ["a", "b", "c"]


def start(db, required=None):
    task = db.create_task("Meter", "test", "measure", version="v1", required_conclusions=required)["id"]
    db.claim_task(task, expected_revision=1)
    rows = [dict(kind="claim", id=k, text="channel " + k, scope="meters") for k in keys]
    for i, k in enumerate(keys):
        rows.append(dict(kind="experiment", id="read." + k, text="check " + k, hypotheses=keys,
                         seconds=2, cost=i, risk=0, **scope, outcomes=[
                             dict(id="yes", excludes=[j for j in keys if k != j]), dict(id="no", excludes=[k])]))
    db.checkpoint_task(task, "measure", "start", expected_revision=2, release=False, entries=rows)
    return task


def sample(key, raw):
    hit = int(raw) == 1
    result = "yes" if hit else "no"
    return [dict(kind="evidence", id="e." + key, claim=key, text="sample", conditions="bench",
                 source=key, sha256=sha256(raw).hexdigest(),
                 stance="supports" if hit else "contradicts", project_version="v1"),
            dict(kind="attempt", id="t." + key, hypotheses=keys, seconds=2, cost=0, source=key,
                 text="test", status="observed", experiment="read." + key, result=result, outcome=result,
                 retry_when="changed", evidence_id="e." + key, **scope)]


with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    db = Store(root / "test.db", actor="operator")
    uid, prior = start(db, ["c"]), start(db)
    policy = dict(workspace="lab", task_id=uid, scope="meters", **scope, bindings=[
        dict(task_id=task, experiment="read." + k, method="meter." + k, hit=["yes"], miss=["no"])
        for task in (uid, prior) for k in keys],
        confirmations=[dict(experiment="read.c", outcome="yes", hypothesis="c")])
    result = dict(version=__version__)
    options = dict(objective="note_rank", policy=policy, **scope)

    def advise(**kwargs):
        if not hasattr(db, "recommend"):
            return {"reason": "unsupported", "recommended": None}
        return db.recommend(uid, **options, **kwargs)

    result["cold"] = advise()["recommended"]
    db.checkpoint_task(prior, "continue", "history", expected_revision=3, entries=sample("b", b"1"))
    result["note_rank"] = advise()["recommended"]
    db.checkpoint_task(uid, "inspect", "two negatives", expected_revision=3, release=False,
                       entries=sample("a", b"0") + sample("b", b"0"))
    before = db.audit()
    result["score"] = planning.recommend(db.handoff(uid), **scope)["recommended"]
    # Тот же источник b высказался против собственного предыдущего измерения.
    # Разрешаем пересмотр явно, а не изменением порядка чтения или идентификатора.
    result["same_source"] = advise(direct_confirmation=True)["reason"]
    assert db.audit() == before
    db.claim_task(prior, expected_revision=4)
    db.checkpoint_task(prior, "recheck", "review", expected_revision=5,
                       entries=[dict(kind="withdraw", target="t.b", reason="conflict")])
    before = db.audit()
    decision = advise(direct_confirmation=True, max_cost=2)
    result["direct_confirmation"] = [decision["reason"], decision["recommended"], decision.get("verified")]
    result["limited"] = advise(direct_confirmation=True, max_cost=1)["reason"]
    assert db.audit() == before
    try:
        db.finish_task(uid, "test", expected_revision=4, conclusions=["c"], **scope)
    except ConflictError:
        result["premature"] = "blocked"
    else:
        raise AssertionError("missing observation")
    assert db.audit() == before
    db.checkpoint_task(uid, "close", "observed", expected_revision=4, entries=sample("c", b"1"), release=False)
    result["after_proof"] = advise(direct_confirmation=True)["reason"]
    result["completion"] = db.finish_task(uid, "test", expected_revision=5,
                                          conclusions=["c"], **scope)["completion"]
    result["events"] = db.audit()["events"]
    if hasattr(db, "recommend"):
        assert result["same_source"] == "source_conflict"
        assert result["direct_confirmation"] == ["direct_observation_required", "read.c", False]
        assert result["after_proof"] == "already_confirmed" and result["limited"] == "max_cost"
    print(json.dumps(result, sort_keys=True))
