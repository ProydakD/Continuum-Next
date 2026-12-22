"""Сравнить добор с обычной проекцией на тех же четырёх профилях. Запуск из корня."""
from pathlib import Path
import runpy
import tempfile

study = runpy.run_path("docs/cycles-20261222/09-compact-study/measure.py")

from continuum_next import Store
from continuum_next.compact import expand_context
from continuum_next.ledger import canonical


def ids(context):
    return {row["id"] for row in context["matches"][0]["claims"]}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "study.db", actor="study")
        print("profile budget base_n fit_n fit_bytes")
        for profile in ("short", "checked", "chain", "long"):
            task = study["populate"](store, profile)
            for budget in (2048, 4096, 8192):
                args = dict(task_id=task, max_bytes=budget, limit=1)
                base = store.context(**args)
                fit = store.context(**args, fit_compact=True)
                assert fit == store.context(**args, fit_compact=True, full_scan=True)
                size = len(canonical(fit).encode())
                assert size <= budget
                before, after = ids(base), ids(expand_context(fit))
                assert before <= after
                print(profile, budget, len(before), len(after), size)
