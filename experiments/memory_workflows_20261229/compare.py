"""Сравнить способы исправления трактовки одного файла в изолированных профилях."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


CONTENT = b'{"quantity":"12"}'
OBSERVATION = dict(source="contract.json", conditions="local", project_version="v1",
                   sha256_hex=sha256(CONTENT).hexdigest(), observation='quantity = "12"')
ORIGINAL = dict(title="quantity", text="Значение — число", **OBSERVATION)
FIXED = {**ORIGINAL, "text": "Значение — строка"}
REASON = "Перепутаны тип поля и содержимое строки"


def profile(root, filename="contract.json", content=CONTENT):
    home = root / "profile"
    project = root / "orders"
    project.mkdir()
    (project / "package.json").write_text("{}", encoding="utf-8")
    (project / filename).write_bytes(content)
    identity = resolve_project(project, home).identity
    binding = home / "bindings"
    binding.mkdir(parents=True)
    watch = {"workspace": "project", "sources": [
        dict(kind="file", path=filename, source=filename, conditions="local")
    ]}
    raw = json.dumps(watch).encode()
    (binding / (identity + ".watch.json")).write_bytes(raw)
    settings = dict(schema=1, workspace=watch["workspace"], watch_sha256=sha256(raw).hexdigest())
    (binding / (identity + ".json")).write_text(json.dumps(settings), encoding="utf-8")
    return ProjectStore(resolve_project(project, home), strict=True)


def manual(store, original):
    task = original["task_id"]
    opened = store.reopen_task(task, REASON, "Исправить тип", store.scope, expected_revision=original["revision"])
    claimed = store.claim_task(task, store.scope, expected_revision=opened["revision"])
    entries = [
        dict(kind="withdraw", target="note", reason=REASON),
        dict(kind="claim", id="fixed", text=FIXED["text"]),
        dict(kind="evidence", id="new", claim="fixed", stance="supports", text=FIXED["observation"],
             source=FIXED["source"], conditions=FIXED["conditions"], project_version=FIXED["project_version"],
             sha256=FIXED["sha256_hex"]),
    ]
    store.finish_task(task, "Исправлено", store.scope, expected_revision=claimed["revision"],
                      entries=entries, conclusions=["fixed"])


def outcomes(store):
    result = store.recall("quantity", version="v1", conditions="local", require_match=True, require_origin=True)
    claims = [row for card in result["current"]["matches"] for row in card["claims"]]
    return dict(wrong=sum(row.get("text") == ORIGINAL["text"] for row in claims if row["action"] == "use"),
                right=sum(row.get("text") == FIXED["text"] for row in claims if row["action"] == "use"),
                excluded=sum(row["action"] == "exclude" for row in claims))


def compare(mode):
    with TemporaryDirectory() as work:
        store = profile(Path(work).resolve())
        original = store.remember(**ORIGINAL)
        if mode == "add":
            store.remember(**FIXED)
        elif mode == "manual":
            manual(store, original)
        else:
            store.correct_note(original["task_id"], expected_revision=original["revision"], reason=REASON, **FIXED)
        after = outcomes(store)
        saved = store.audit(store.scope)["events"]
        store.remember(**ORIGINAL)
        store.remember(**FIXED)
        return dict(after=after, events=saved, after_retries=outcomes(store),
                    extra_events=store.audit(store.scope)["events"] - saved)


if __name__ == "__main__":
    modes = ["add", "manual"]
    if hasattr(ProjectStore, "correct_note"):
        modes.append("correct")
    for mode in modes:
        print(mode, json.dumps(compare(mode), sort_keys=True))
