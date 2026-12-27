import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tempfile import TemporaryDirectory

from continuum_next import Store


def trial(mutate):
    with TemporaryDirectory() as root:
        store = Store(Path(root) / "journal.db", strict=True)
        key = store.create_task("trial", "inspect", "open", version="app")["id"]
        store.claim_task(key, expected_revision=1)
        entries = []
        for name in "abc":
            entries.append(dict(kind="claim", id=name, text=name,
                                requires=["a"] if name == "c" else []))
            entries.append(dict(kind="evidence", id="obs." + name, claim=name,
                                stance="supports", conditions="prod", text="OK",
                                source=name, sha256="0" * 64))
        store.checkpoint_task(key, "read", "more", expected_revision=2, entries=entries, release=False)
        scope = dict(version="app", conditions="prod")

        def available():
            return {r["claim"] for r in store.brief(key, **scope)["decisions"]}

        original = available()
        frames = []
        for step, value in enumerate(("1", "0")):
            if mutate:
                store.verify_source(key, "obs.a", conditions="prod", sha256=value * 64,
                                    expected_revision=3 + step, reason="sample")
            rows = store.context(task_id=key, for_use=True, **scope)["matches"][0]["claims"]
            target = original & {row["id"] for row in rows if row["action"] == "use"}
            screens = dict(frozen=original, blackout=set() if mutate else original,
                           overlay=original & available())
            frames.append(dict(target=sorted(target), errors={
                mode: len(ids ^ target) for mode, ids in screens.items()}))
        return dict(original=sorted(original), frames=frames)


print(json.dumps(dict(change=trial(True), steady=trial(False))))
