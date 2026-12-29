"""Повторная запись уже разобранных ошибок читателей. Архив только для чтения."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .compare import profile


ARCHIVE = Path(__file__).resolve().parents[1] / "continuum3_external/field-20261227"
INCIDENTS = ARCHIVE / "derived/transfer/incidents.jsonl"
TARGET = dict(version="field-20261227", conditions="local", require_match=True, require_origin=True)
REASON = "Совпадение результата вызова не подтверждает применимость прежнего основания"


def notes(content):
    mistakes, fixes = [], {}
    digest = sha256(content).hexdigest()
    for row in map(json.loads, content.splitlines()):
        truth, card = row["truth"], row["card"]
        assert row["execution"]["before"] == row["execution"]["after"]
        assert (row["final"]["action"], row["final"]["basis"]) == ("use", "T")
        assert truth["action"] == "recheck" and card["id"] == truth["id"]
        assert len(row["store"]) == 2
        assert all(item["claim"]["action"] == "recheck" and not item["included"] for item in row["store"])
        code, = truth["basis"]
        assert code in ("C", "W")
        key = card["id"]
        base = dict(title=key, source=INCIDENTS.name, sha256_hex=digest,
                    conditions=TARGET["conditions"], project_version=TARGET["version"])
        mistakes.append(dict(**base, text="Можно применить прежний результат",
                             observation=f'{row["session_id"]} · {row["family"]} · результат вызова совпал'))
        fixed = dict(**base, text="Нужна повторная проверка. " + card["basis"][code],
                     observation=f'{row["event"]} · обе записи Store дали recheck, основание {code}')
        previous = fixes.setdefault(key, fixed)
        assert previous == fixed
    assert (len(mistakes), len(fixes)) == (14, 5)
    return mistakes, fixes


def withdraw(store, note):
    key = note["task_id"]
    opened = store.reopen_task(key, REASON, "Отозвать вывод", store.scope, expected_revision=note["revision"])
    claimed = store.claim_task(key, store.scope, expected_revision=opened["revision"])
    entries = [dict(kind="withdraw", target=target, reason=REASON) for target in ("note", "basis")]
    store.finish_task(key, REASON, store.scope, expected_revision=claimed["revision"], entries=entries)


def compare(mode, content):
    mistakes, fixes = notes(content)
    with TemporaryDirectory() as work:
        store = profile(Path(work).resolve(), INCIDENTS.name, content)
        originals = [store.remember(**note) for note in mistakes]
        assert all(note["created"] for note in originals)
        calls = 0
        if mode in ("add", "publish_first"):
            for fix in fixes.values():
                store.remember(**fix)
                calls += 1
        if mode in ("publish_first", "withdraw_first"):
            for note in originals:
                withdraw(store, note)
                calls += 3
        if mode == "withdraw_first":
            for fix in fixes.values():
                store.remember(**fix)
                calls += 1
        if mode == "correct":
            for old, note in zip(originals, mistakes, strict=True):
                store.correct_note(old["task_id"], expected_revision=old["revision"],
                                   reason=REASON, **fixes[note["title"]])
                calls += 1

        audit = store.audit(store.scope)
        for note in [*mistakes, *fixes.values()]:
            repeated = store.remember(**note)
            assert not repeated["created"]
        assert store.audit(store.scope) == audit
        right = wrong = first = links = 0
        for key, fixed in fixes.items():
            opts = dict(query=key, workspace=store.scope, for_use=True, semantic=True, limit=20, **TARGET)
            result = store.context(**opts)
            assert not result["omitted_tasks"] and result == store.context(**opts, full_scan=True)
            live = {card["task_id"]: card["claims"][0]["text"] for card in result["matches"]
                    if card["claims"][0]["action"] == "use"}
            correct = {task for task, text in live.items() if text == fixed["text"]}
            right += len(correct)
            wrong += len(live) - len(correct)
            links += sum(card.get("superseded_by") in correct for card in result["matches"])
            top, = store.recall(key, limit=1, **TARGET)["current"]["matches"]
            first += top["task_id"] in correct
        return dict(calls=calls, events=audit["events"], right=right, wrong=wrong, first=first, links=links)


if __name__ == "__main__":
    content = INCIDENTS.read_bytes()
    for mode in ("add", "publish_first", "withdraw_first", "correct"):
        print(mode, json.dumps(compare(mode, content), sort_keys=True))
