import json
import subprocess


def example(name):
    return json.loads(subprocess.check_output(["git", "show", "e80a19d:examples/" + name + ".json"]))

from pathlib import Path
import tempfile
from continuum_next import Store
from continuum_next.ledger import canonical
from continuum_next.compact import compact_context, expand_context


def timeline(path):
    store = Store(path, actor="author")
    task = store.create_task("Урок", "Объяснить сверку", "Открыть пример")["id"]
    store.claim_task(task, expected_revision=1)
    first = example("initial") + [dict(kind="claim", id="format", text="Колонки на месте"),
                                  dict(kind="evidence", id="header", text="Проверены колонки",
                                       source="registry", stance="supports", claim="format")]
    drift, = example("challenge")
    edits = [first, [drift], [dict(kind="withdraw", target="drift", reason="Другой стенд")],
             [dict(drift, id="repeat")], [dict(kind="withdraw", target="header", reason="Новая схема")],
             [dict(kind="withdraw", target="repeat", reason="Уточнение")]]
    frames = {}
    for previous, edit in enumerate(edits, 2):
        store.checkpoint_task(task, "Далее", "Новая редакция", expected_revision=previous,
                              release=False, entries=edit)
        reader = Store(path, actor="reader")
        context = reader.context(task_id=task)
        assert expand_context(compact_context(context)) == context
        view = reader.handoff(task)
        frames[previous + 1] = {c["id"]: c["state"] for c in view["claims"]}
    return frames


def measure(frames):
    size = {"whole": 0, "letter": 0, "blind": 0}
    controls = {k: dict(valid=0, wrong_source=0, wrong_state=0, abstained=0)
                for k in ("blind", "old_values", "letter")}
    for revision, expected in list(frames.items())[1:]:
        before = frames[revision - 1]
        delta = {k: v for k, v in expected.items() if before[k] != v}
        changes = {k: [before[k], v] for k, v in delta.items()}
        for name, message in [("whole", [revision, expected]), ("letter", [revision - 1, revision, changes]),
                              ("blind", [revision, delta])]:
            size[name] += len(canonical(message).encode())
        for source, current in frames.items():
            if source >= revision:
                continue
            matches = all(current[k] == old for k, (old, _) in changes.items())
            linked = source == revision - 1
            for key, accepted in [("blind", True), ("old_values", matches), ("letter", matches and linked)]:
                stats = controls[key]
                if not accepted:
                    stats["abstained"] += 1
                    continue
                stats["wrong_source"] += not linked
                stats["wrong_state"] += (current | delta) != expected
                stats["valid"] += linked and (current | delta) == expected
    return dict(bytes=size, controls=controls, frames=frames)


with tempfile.TemporaryDirectory() as work:
    print(json.dumps(measure(timeline(Path(work) / "notes.db"))))
