"""Открытый профиль журнала M: одинаковые 512 операций, не задания III."""
import json
import platform
import tempfile
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns, process_time_ns

import continuum_next

from .memory import Memory


def _profile(path: Path, mode: str, batch: int) -> list[dict]:
    result = []
    with Memory(path, mode, batch_size=batch) as memory:
        start = 0
        for end in (32, 128, 512):
            wall, cpu = perf_counter_ns(), process_time_ns()
            for step in range(start, end):
                memory.put(f"event.{step}", {"x": [step, 1, 2], "y": step + 3},
                           metadata={"version": 1, "scope": "open", "source": f"test.{step}"})
            memory.flush()
            written, written_cpu = perf_counter_ns(), process_time_ns()
            receipt = memory.audit()
            read, read_cpu = perf_counter_ns(), process_time_ns()
            if memory.keys() != [f"event.{i}" for i in range(end)]:
                raise ValueError("publication order changed")
            result.append(dict(receipt, batch_size=batch, first=start + 1, last=end,
                               write_ms=(written - wall) / 1e6, write_cpu_ms=(written_cpu - cpu) / 1e6,
                               replay_ms=(read - written) / 1e6, replay_cpu_ms=(read_cpu - written_cpu) / 1e6))
            start = end
    return result


def profile() -> dict:
    rows = []
    with tempfile.TemporaryDirectory() as work:
        for mode, batch in (("FULL", 1), ("FULL", 32), ("RULES", 1), ("RULES", 32)):
            rows.extend(_profile(Path(work) / f"{mode}-{batch}", mode, batch))
    for step in (32, 128, 512):
        if len({r["digest"] for r in rows if r["last"] == step}) != 1:
            raise ValueError("different semantic history")
    files = [Path(__file__), Path(__file__).with_name("memory.py"),
             Path(__file__).with_name("memory_journal.py"), Path(continuum_next.store.__file__)]
    return dict(python=platform.python_version(), continuum=continuum_next.__version__,
                sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in files}, rows=rows)


if __name__ == "__main__":
    print(json.dumps(profile(), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")))
