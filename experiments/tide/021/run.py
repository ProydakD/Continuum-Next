import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from continuum_next import ConflictError, Store


@contextmanager
def stage():
    with TemporaryDirectory() as root, patch("continuum_next.store.time.time", return_value=100) as clock:
        db = Path(root) / "stage.db"
        yield Store(db, actor="a"), Store(db, actor="b"), clock


def act(store, key, verb, revision, seconds=600):
    if verb == "take":
        return store.claim_task(key, expected_revision=revision, lease_seconds=seconds)
    if verb == "renew":
        return store.renew_lease(key, revision, seconds)
    if verb == "close":
        return store.finish_task(key, "finished", expected_revision=revision)
    if verb == "open":
        return store.reopen_task(key, "again", "review", expected_revision=revision)
    if verb in ("pass", "keep"):
        return store.checkpoint_task(key, "next", "result", expected_revision=revision,
                                     release=verb == "pass")
    raise ValueError(verb)


def role(task):
    return task["lease_owner"] if task["lease_active"] else "free"


def live(store, key):
    return store.pinned_handoff(key)["task"]


def scene(prefix, script, lessons=None):
    with stage() as (a, b, clock):
        task = a.create_task("Scene", "transfer", "begin")
        key = task["id"]
        for verb in prefix:
            task = act(b if verb == "other" else a, key,
                       "take" if verb == "other" else verb, task["revision"])
        first = task["revision"]
        for step in range(2):
            current = live(a, key)
            cue = role(current)
            verb = script.get(cue) if isinstance(script, dict) else script[step]
            if not verb:
                return False, current["revision"] - first
            if lessons is not None:
                lessons[cue] = verb
            try:
                task = act(a, key, verb, current["revision"])
            except ConflictError:
                return False, current["revision"] - first
            if verb == "pass":
                return role(live(b, key)) == "free", task["revision"] - first


if __name__ == "__main__":
    lessons = {}
    scene([], ["take", "pass"], lessons)
    scene(["take"], ["pass"], lessons)
    prefixes = [["take", "pass"], ["take", "keep"], ["take", "keep", "pass"],
                ["take", "renew", "keep"], ["other"]]
    result = {"lessons": lessons}
    for name, script in [("short", ["pass"]), ("long", ["take", "pass"]), ("cue", lessons)]:
        scores = [scene(prefix, script) for prefix in prefixes]
        result[name] = dict(done=sum(x for x, _ in scores), writes=sum(y for _, y in scores),
                            busy_writes=scores[-1][1])
    print(json.dumps(result))
