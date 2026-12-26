from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from continuum_next import ConflictError


def observe(ex, root, lost_fact, lost_attempt, changed):
    uid, prior, policy = ex.prepare(root)
    db = ex.journal(root)
    ex.record(db, prior, 3, ex.calibration(root))
    rev = ex.record(db, uid, 3, ex.measure(root, "north") + ex.measure(root, "south"))
    proof, trial = ex.measure(root, "west")
    rev = ex.record(db, uid, rev, [proof, trial])
    for removed, event in [(lost_attempt, trial), (lost_fact, proof)]:
        if removed:
            rev = ex.record(db, uid, rev, [dict(kind="withdraw", target=event["id"], reason="retire")])
    if changed:
        (root / "west").write_bytes(b"0")
    result = db.recommend(uid, direct_confirmation=True, policy=policy, objective="note_rank", **ex.TARGET)
    try:
        done = db.finish_task(uid, "Measured", conclusions=["west"], expected_revision=rev, **ex.TARGET)
        delivered = done["completion"] == "verified"
    except ConflictError:
        delivered = False
    return (delivered, result["reason"] == "already_confirmed"), result["reason"]


def run(root):
    # В разреженной копии примера нет. Импортируем локальный пример фиксированной ревизии.
    path = root / "planning_session.py"
    path.write_bytes(subprocess.check_output(["git", "show", "e80a19d:examples/planning_session.py"]))
    sys.path.insert(0, str(root))
    import planning_session as ex

    cases = {}
    for lost, canceled, drift in product([False, True], repeat=3):
        mask = f"{int(lost)}{int(canceled)}{int(drift)}"
        observed, reason = observe(ex, root / mask, lost, canceled, drift)
        live = not (lost or drift)
        cases[mask] = dict(observed=observed, reason=reason,
                           one_bit_impossible=observed[0] != observed[1],
                           presence_error=observed != (not lost, not canceled),
                           ticket_error=observed != (live, live and not canceled))
    return dict(cases=cases, **{key: sum(case[key] for case in cases.values())
                              for key in ["one_bit_impossible", "presence_error", "ticket_error"]})


with tempfile.TemporaryDirectory() as work:
    print(json.dumps(run(Path(work))))
