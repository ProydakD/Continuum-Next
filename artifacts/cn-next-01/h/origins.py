"""Проверка за пределами H1: альтернативы, потерянное происхождение и история."""
import json
from pathlib import Path
import tempfile
import sys


def exercise():
    from continuum_next import ConflictError
    from continuum_next.projects import resolve_project
    from continuum_next.memory import ProjectStore

    root = Path.cwd()
    project = resolve_project(root, root / "isolated-home")
    ws = project.workspace
    writer = ProjectStore(project, actor="w", strict=True)
    reader = ProjectStore(project, actor="r", strict=True, lazy=True)
    scope = dict(version="v1", conditions="local")
    out = {}
    def obs(key, name, rev="v1", cond="local"):
        return dict(kind="evidence", id=key, text="support " + key, claim=name, source=f"unit/{key}.ts",
                    stance="supports", project_version=rev, conditions=cond, version="build1")
    entries = []
    for i, cid in enumerate(["first", "second", "third", "answer"]):
        parents = [["first", "second", "third"][i-1]] if i else []
        entries += [dict(kind="claim", id=cid, requires=parents, text="component " + cid), obs(cid + ".1", cid)]
    entries.extend([obs("first.2", "first"), obs("answer.2", "answer"),
                    obs("first.3", "first", "v2", "other")])
    task = writer.create_task("Results matrix", "Test alternatives", "Verify", workspace=ws,
                              version="v1", required_conclusions=["answer"])
    key = task["id"]
    def append(records):
        now = writer.get_task(key, ws)
        lease = writer.claim_task(key, ws, expected_revision=now["revision"])
        return writer.checkpoint_task(key, "Check", "Progress", ws, expected_revision=lease["revision"],
                                      entries=records)
    append(entries)
    origin = writer.publish_rule("limit", "CANARYVALUE42", ws, kind="constraint", scope="sector",
                                 reason="CANARYEXPLANATION42", source="unit/answer.1.ts",
                                 conditions="local", expected_revision=0, version="build1",
                                 origin_task=key, origin_evidence="answer.1")
    rid = origin["id"]
    def sample():
        return dict(result=reader.context(task_id=key, workspace=ws, for_use=True, **scope),
                    lineage=reader.rule_trace("limit", ws, **scope),
                    recall=reader.recall("CANARYVALUE42", include_archive=False, **scope),
                    rule=reader.project_rules(ws, **scope),
                    active=reader.context(task_id=rid, workspace=ws, for_use=True, **scope),
                    selection=reader.select(rid, ["rule"], ws, **scope),
                    brief=reader.brief(rid, ws, **scope),
                    step=reader.next_step(ws, query="CANARYVALUE42", **scope),
                    history=reader.handoff(rid, ws, revision=1))
    out["initial"] = sample()
    def withdraw(name):
        return append([dict(kind="withdraw", target=name, reason="observation superseded")])
    withdraw("first.1")
    out["alternative"] = sample()
    withdraw("answer.1")
    out["lost_origin"] = sample()
    withdraw("first.2")
    out["version_mix"] = sample()
    now = writer.get_task(key, ws)
    lease = writer.claim_task(key, ws, expected_revision=now["revision"])
    try:
        out["close"] = writer.finish_task(key, "Test", ws, expected_revision=lease["revision"],
                                          conclusions=["answer"], **scope)
    except ConflictError as err:
        out["close"] = dict(conflict=str(err), unchanged=lease == reader.get_task(key, ws))
    return out


if __name__ == "__main__":
    if len(sys.argv) == 1:
        print(json.dumps(exercise()))
    else:
        import shutil
        from audit import HERE, run, stage, version, save, utc
        snapshot = Path(sys.argv[1])
        out = dict(utc=utc(), version=version(snapshot))
        with tempfile.TemporaryDirectory(prefix="cnH-origins-") as directory:
            cwd = Path(directory)
            stage(snapshot, cwd)
            shutil.copyfile(__file__, cwd / "origins.py")
            out["process"] = p = run(cwd, ["origins.py"])
        suffix = "-" + sys.argv[2] if len(sys.argv) > 2 else ""
        save(HERE / (snapshot.name + "-origins" + suffix + ".json"), out)
        print(p["exit"], p["stderr"])
        if p["exit"] == 0:
            for k, item in p["stdout"].items():
                if k != "close":
                    print(k, item["result"]["matches"][0]["claims"][-1]["action"],
                          item["lineage"]["usable_with_origin"], [f for f, v in item.items() if "CANARY" in str(v)])
                else:
                    print(k, item)
