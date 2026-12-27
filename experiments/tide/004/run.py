import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.store import ConflictError


def pause(store, release, renewals=0):
    key = store.create_task("Probe", "Measure", "Continue")["id"]
    store.claim_task(key, expected_revision=1)
    for i in range(renewals):
        store.renew_lease(key, expected_revision=2+i)
    store.checkpoint_task(key, "Continue", "Measured", expected_revision=2+renewals, release=release)
    return key


def sample(writer, reader, release, renewals):
    key = pause(writer, release, renewals)
    task = reader.get_task(key)
    events = reader.changes(task_id=key)["events"]
    try:
        reader.claim_task(key, expected_revision=task["revision"])
        ok = True
    except ConflictError:
        ok = False
    return tuple(e["action"] for e in events[-2:]), task["status"], ok


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        pair = [Store(Path(d) / "lab.db", actor=a) for a in ("first", "second")]
        train, test = [[sample(*pair, release, i) for release in (False, True)] for i in (0, 1)]
        print(json.dumps(dict(train=train, test=test,
                              collisions=test[0][0] == test[1][0] and test[0][2] != test[1][2],
                              status_hits=sum(dict((s, y) for _, s, y in train)[s] == ok
                                              for _, s, ok in test))))
