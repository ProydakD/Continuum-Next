"""Синтетический подбор бюджета. Запуск из корня: python docs/cycles-20261222/09-compact-study/measure.py."""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from continuum_next import Store
from continuum_next.compact import compact_context, expand_context
from continuum_next.ledger import canonical


def populate(store, profile):
    task = store.create_task(profile, "Проверка полей", "Начать", version="v1")["id"]
    store.claim_task(task, expected_revision=1)
    for batch in range(6):
        entries = []
        for i in range(batch * 8, batch * 8 + 8):
            text = "Сверить поле" if profile != "long" else "Количество по складам. " * 22
            claim = {"kind": "claim", "id": f"c{i}", "text": text}
            if profile == "chain" and i:
                claim["requires"] = [f"c{i - 1}"]
            entries.append(claim)
            if profile in ("checked", "chain"):
                entries.append({"kind": "evidence", "id": f"e{i}", "claim": claim["id"],
                                "stance": "supports", "text": "Поле заполнено", "source": f"column:{i}",
                                "conditions": "test", "version": "v1"})
        store.checkpoint_task(task, "Далее", "Пакет", expected_revision=2 + batch, entries=entries, release=False)
    return task


def measure(store, task, budget):
    results = []
    for quarter in range(4, 17):
        native = store.context(task_id=task, max_bytes=budget * quarter // 4, limit=1)
        packed = compact_context(native)
        assert expand_context(packed) == native
        size = len(canonical(packed).encode())
        assert size <= budget * quarter // 4
        count = len(native["matches"][0]["claims"])
        results.append((count, size))
    best = max(item for item in results if item[1] <= budget)
    return (*results[0], results[4][1], *best)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "study.db", actor="study")
        print("profile budget base_n base_bytes double_bytes best_n best_bytes")
        for profile in ("short", "checked", "chain", "long"):
            task = populate(store, profile)
            for budget in (2048, 4096, 8192):
                print(profile, budget, *measure(store, task, budget))
