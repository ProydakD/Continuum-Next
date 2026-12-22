"""Воспроизводим конкуренцию за один SQLite-файл без обращения к рабочему профилю."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic
from unittest.mock import patch

from continuum_next import Store


def measure(staged=False):
    with tempfile.TemporaryDirectory() as work:
        db = Path(work) / "database.sqlite3"
        source = Store(db, actor="indexer")
        source.create_task("Исходная", "Поиск", "Проверка")
        source.create_task("Сосед", "Общая база", "Дополнение", "other")
        before = source.audit()
        original = source._packet
        results = {}

        def writer():
            started = monotonic()
            call = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "continuum_next",
                                   "--db", str(db), "--actor", "other", "--workspace", "other",
                                   "new", "Вторая", "--objective", "Проверка", "--next", "Дальше"],
                                  capture_output=True, encoding="utf-8", timeout=40)
            return {"exit": call.returncode, "stderr": call.stderr.strip(),
                    "seconds": round(monotonic() - started, 3)}

        def pause(*args):
            reader = Store(db, create=False)
            results["reader_ok"] = reader.audit() == before
            results["during"] = writer()
            results["events_during"] = reader.audit("other")["events"]
            return original(*args)

        with patch.object(source, "_packet", side_effect=pause):
            source.rebuild_index(staged=staged)
        results["after"] = writer()
        results["events_after"] = source.audit("other")["events"]
        results["same_anchor"] = source.audit() == before
        return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    print(json.dumps(measure(parser.parse_args().staged), ensure_ascii=False))
