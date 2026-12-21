"""Параллельное открытие пустой базы: каждый участник создаёт отдельную задачу."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_next import Store

participants = 8
rounds = 10


def append(index):
    start.wait(timeout=10)
    return Store(db).create_task(str(index), "test", "next")["id"]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".") as scratch, ThreadPoolExecutor(max_workers=participants) as pool:
        for i in range(rounds):
            db = Path(scratch) / f"{i}.sqlite3"
            start = threading.Barrier(participants)
            created = set(pool.map(append, range(participants)))
            repo = Store(db)
            observed = {task["id"] for task in repo.bootstrap()["tasks"]}
            if len(created) != participants or observed != created or repo.audit()["events"] != participants:
                raise RuntimeError(f"round {i}: lost tasks")
    print(f"cold start: {participants * rounds}/{participants * rounds} separate connections, all tasks readable")
