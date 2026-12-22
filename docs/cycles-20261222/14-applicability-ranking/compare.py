"""Синтетическое сравнение отборов из одной пары на последнем шаге ранжирования."""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from continuum_next import Store
from tools.benchmark_search import _record


def trial(store, case):
    title = "Quartz"
    old, _ = _record(store, "fixture:old", title, "Проверка пройдена", case)
    if case == "stale":
        new, _ = _record(store, "fixture:new", title, "Повторная проверка", case, changed=True)
    else:
        version = "v2" if case == "version" else "v1"
        new = store.create_task(title, "Сверить основание", "Проверить", case, version=version)["id"]
        if case in ("proposed", "withdrawn", "note"):
            store.claim_task(new, case, expected_revision=1)
            entries = [{"kind": "claim", "id": "warning", "text": "Результат под вопросом"}]
            if case == "withdrawn":
                entries.append({"kind": "withdraw", "target": "warning", "reason": "Ошибка"})
            store.checkpoint_task(new, "Повторить", "Замер надо перепроверить", case,
                                  expected_revision=2, entries=[] if case == "note" else entries)
    options = dict(workspace=case, task_id=new if case == "focus" else None, for_use=True, version="v1")
    cards = store.context(title, **options)["matches"]
    assert len(cards) == 2 and {c["task_id"] for c in cards} == {new, old}
    assert cards[0] == store.context(title, limit=1, **options)["matches"][0]

    def prefer(card):
        return card["relation"] == "focus", card["version_fit"] == "same"

    usable = max(cards, key=lambda c: (*prefer(c), any(row["action"] == "use" for row in c["claims"])))
    nonempty = max(cards, key=lambda c: (*prefer(c), bool(c["claims"])))
    action = next((row["action"] for c in cards if c["task_id"] == new for row in c["claims"]), "empty")
    return [action] + ["new" if top["task_id"] == new else "old" for top in (cards[0], usable, nonempty)]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "study.db", actor="study")
        print("case new_action current use_first nonempty_first")
        for case in ("blank", "proposed", "withdrawn", "stale", "version", "focus", "note"):
            print(case, *trial(store, case))
