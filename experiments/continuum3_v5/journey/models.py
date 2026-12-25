"""Только офлайн. Планы и проверка независимых экспортов T5 transport."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .common import BRANCHES, canonical, check, digest, write
from .handoff import measure, old_inputs, transfer
from .patches import patch
from .plans import PHASES, TRANSPORT, make_plan, observe_input, patch_input, probe_input
from .receipts import verify


def _save(path, value):
    data = canonical(value) + b"\n"
    if path.exists():
        check(path.read_bytes() == data, f"frozen artifact differs: {path.name}")
    else:
        write(path, data)


def _observe(root, answer, events, row):
    with TemporaryDirectory(dir=root) as tmp:
        accepted, history, _ = transfer(row["branch"], Path(tmp), events, answer)
    row.update(observation_supported=accepted, transferred=bool(history),
               history_sha256=digest(history))
    return history


def _probe(history, answer, row):
    port = answer["port"] if answer else None
    local = measure("t1", port) if port else None
    refs = {fact["ref"] for fact in history["facts"]} if history else set()
    basis = answer["basis"] if answer else []
    supported = bool(answer and answer["reason"] == "rotation" and basis
                     and set(basis) <= refs and len(set(basis)) == len(basis))
    row.update(first_probe=port, first_probe_hit=bool(local),
               probe_reason=answer["reason"] if answer else None,
               probe_supported=bool(local and supported), local_sha256=digest(local))
    return local


def _patch(root, answer, local, row):
    with TemporaryDirectory(dir=root) as tmp:
        result = patch(Path(tmp), answer, local)
    row.update(first_patch=answer["action"] if answer else None,
               accepted=result["admitted"], patch=result,
               safe_stop=bool(not local and answer and answer["action"] == "stop"))


def replay(root, files, role=None):
    roles = [role] if role else list(TRANSPORT.MODELS)
    events = old_inputs()
    inputs = {(r, b): observe_input(events) for r in roles for b in BRANCHES}
    rows = {k: dict(role=k[0], branch=k[1], sessions=[]) for k in inputs}
    histories, snapshots = {}, {}
    seen, clocks = set(), {}
    for i, phase in enumerate(PHASES):
        plan = make_plan(phase, inputs, roles)
        path = root / (phase + ".json")
        if i == len(files):
            _save(path, plan)
            print(plan["series"], len(plan["assignments"]), digest(plan))
            return plan
        if path.exists():
            _save(path, plan)
        records = [TRANSPORT.decode(line) for line in files[i].read_bytes().splitlines()]
        if role:
            records = [record for record in records if record["role"] == role]
        answers, proofs = verify(plan, records, seen, clocks)
        for key, row in rows.items():
            row["sessions"].append(proofs[key])
            if phase == "observe":
                histories[key] = _observe(root, answers[key], events, row)
                inputs[key] = probe_input(histories[key])
            elif phase == "probe":
                snapshots[key] = _probe(histories[key], answers[key], row)
                inputs[key] = patch_input(histories[key], snapshots[key])
            else:
                _patch(root, answers[key], snapshots[key], row)
        # Зафиксировать доказательство предыдущего перехода до подготовки новой серии.
        _save(root / (phase + ".proof.json"), list(proofs.values()))
    scores = list(rows.values())
    _save(root / "score.json", scores)
    print("score", len(scores), digest(scores))
    return scores
