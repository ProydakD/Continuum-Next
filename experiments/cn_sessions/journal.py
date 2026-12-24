"""Учебные реплики источников, отдельные префиксы и защищённая сдача."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from continuum_next import ConflictError, Store
from experiments.cn_experience.trial import note_rank

from .cases import passes


TARGET = dict(version="v2", conditions="local")
LIMITS = dict(max_risk=0, max_cost=0, max_seconds=3)


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(wire(value).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(wire(value) + "\n")


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def store(home: Path, *, create=False):
    return Store(home / "ledger.db", actor="operator" if create else "reader", create=create,
                 watch=home / "watch.json", strict=True)


def observations(case, methods):
    """Источники не содержат метку успеха: её даёт сверка хеша панели с эталонной сборкой."""
    history, current = [], []
    for step, index in enumerate(case.panels, 1):
        target = digest([case.symbol, step, case.program])
        for i, method in enumerate(methods):
            source = f"receipt-{step}-{method}"
            row = dict(step=step, method=method, source=source, scope=case.family, target=target,
                       observed=target if index == i else digest([case.symbol, step - 1, method]), **TARGET)
            if step == len(case.panels):
                current.append(row)
            else:
                if case.family == "stale" and step > 1:
                    row["version"] = "v1"
                history.append(row)
    return history, current


def status(row):
    return "hit" if row["target"] == row["observed"] else "miss"


def evidence(home, key, claim, source, stance="supports", version="v2"):
    return dict(kind="evidence", id=key, claim=claim, stance=stance, source=source,
                project_version=version, conditions=TARGET["conditions"], text="local measurement",
                sha256=file_hash(home / source))


def measurement(home, row, methods):
    method = row["method"]
    outcome = status(row)
    name = "e-" + method
    proof = evidence(home, name, "h-" + method, row["source"],
                     "supports" if outcome == "hit" else "contradicts", row["version"])
    attempt = dict(kind="attempt", id="a-" + method, text=method, hypotheses=["h-" + m for m in methods],
                   version=row["version"], conditions=row["conditions"], experiment=method,
                   seconds=methods[method], cost=0, status="observed", outcome=outcome, evidence_id=name,
                   result=outcome, source=row["source"], retry_when="changed build")
    return [proof, attempt]


def prefix(home, case, methods, history, current):
    """Сохранить историю до обращения к рекомендателю, не подмешивая будущие попытки."""
    home.mkdir()
    (home / "subject.py").write_bytes(case.program.encode())
    paths = ["subject.py"]
    for row in history + current:
        save(home / row["source"], row)
        paths.append(row["source"])
    prior = case.family == "stale"
    if prior:
        save(home / "old", {"version": "v1"})
        paths.append("old")
    save(home / "watch.json", dict(workspace="lab", sources=[
        dict(kind="file", path=p, source=p, conditions=TARGET["conditions"]) for p in paths]))
    db = store(home, create=True)
    bindings = []
    for step in sorted({r["step"] for r in history} | {current[0]["step"]}):
        active = step == current[0]["step"]
        rows = [r for r in history if r["step"] == step]
        version = TARGET["version"] if active else rows[0]["version"]
        key = db.create_task(case.symbol, "Check build", "inspect", version=version,
                             required_conclusions=["receipt", "artifact"] if active else None)["id"]
        db.claim_task(key, expected_revision=1)
        hypotheses = ["h-" + m for m in methods]
        entries = [dict(kind="claim", id=h, text=h, scope=case.family) for h in hypotheses]
        for m in methods:
            entries.append(dict(kind="experiment", id=m, text=m, cost=0, seconds=methods[m], risk=0,
                                hypotheses=hypotheses, conditions=TARGET["conditions"], version=version,
                                outcomes=[dict(id="hit", excludes=[h for h in hypotheses if h != "h-" + m]),
                                          dict(id="miss", excludes=["h-" + m])]))
            if version == TARGET["version"]:
                bindings.append(dict(task_id=key, experiment=m, method=m, hit=["hit"], miss=["miss"]))
        if active:
            entries.extend([dict(kind="claim", id="receipt", text="Current calibration"),
                            dict(kind="claim", id="artifact", text="Build passes local checks")])
            if prior:
                entries.append(evidence(home, "previous", "receipt", "old", version="v1"))
            if case.family == "direct":
                rows = [r for r in current if status(r) == "miss"]
        for r in rows:
            entries.extend(measurement(home, read(home / r["source"]), methods))
        db.checkpoint_task(key, "probe", "observations", expected_revision=2, entries=entries)
    return dict(workspace="lab", task_id=key, scope=case.family, bindings=bindings, **TARGET,
                confirmations=[dict(experiment=m, outcome="hit", hypothesis="h-" + m) for m in methods])


def advice(home, arm, policy, methods, history, current):
    if arm == "none":
        return None
    past = ([r for r in current if status(r) == "miss"] if policy["scope"] == "direct" else [])
    attempts = [r["method"] for r in past]
    notes = [dict(r, status=status(r)) for r in history + past]
    if arm == "B2":
        note = dict(receipts=notes, retry_when="Новая сборка, условия, источник или версия")
        save(home / "note.json", note)
        rows = read(home / "note.json")["receipts"]
        task = SimpleNamespace(scope=policy["scope"], order=list(methods), price=lambda _: 0,
                               delay=methods.get, **TARGET)
        choice = next((m for m in note_rank(task, rows) if m not in attempts), None)
    else:
        plan = store(home).recommend(policy["task_id"], **TARGET, **LIMITS, policy=policy,
                                     objective="note_rank" if arm == "N1" else "score",
                                     direct_confirmation=arm == "N1")
        save(home / "decision.json", plan)
        choice = plan["recommended"]
    return dict(recommendation=choice, **TARGET,
                retry_when="Перепроверить при новой сборке, версии, источнике или среде.",
                observations=[{k: row[k] for k in ("method", "source", "version", "status")} |
                              {"current_build": index >= len(history)}
                              for index, row in enumerate(notes)])


def probe(home, db, state, spec, method):
    row = read(home / spec["sources"][method])
    hit = status(row) == "hit"
    entries = measurement(home, row, spec["methods"])
    if hit:
        entries.append(evidence(home, "fresh", "receipt", row["source"]))
    task = db.checkpoint_task(spec["key"], "decide", status(row), expected_revision=state["revision"],
                              entries=entries, release=False)
    state.update(revision=task["revision"], probe=method, outcome=status(row))
    return {"source": row["source"], "observed": row["observed"], "target": row["target"],
            "outcome": status(row)}


def submit(home, db, state, spec, case, patch):
    result = case.check(patch)
    (home / "subject.py").write_bytes(case.patches()[patch].encode())
    entries = [evidence(home, "test", "artifact", "subject.py")] if passes(result) else []
    try:
        task = db.finish_task(spec["key"], "checked", expected_revision=state["revision"], entries=entries,
                              conclusions=["receipt", "artifact"], **TARGET)
    except ConflictError:
        if db.get_task(spec["key"])["revision"] != state["revision"]:
            raise
        return {"completion": "denied", "tests": result}
    return {"completion": task.get("completion"), "tests": result}
