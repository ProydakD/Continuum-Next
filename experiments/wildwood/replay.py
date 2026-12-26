"""Перезапуск локальных опытов Wildwood без изменения снимков."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

LAB = Path(__file__).resolve().parent
ROOT = LAB.parents[1]


def folder(number: int) -> Path:
    if not 1 <= number <= 100:
        raise ValueError(f"Нет цикла {number}")
    return LAB / f"{number:03d}"


def measure(number: int) -> str:
    path = folder(number)
    env = dict(os.environ, PYTHONHASHSEED="17", PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(ROOT))
    child = subprocess.run(
        [sys.executable, "-B", str(path / "run.py")], cwd=ROOT, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=120,
    )
    if child.returncode:
        raise RuntimeError(f"{path.name}: exit {child.returncode}\n{child.stderr}\n{child.stdout}")
    if child.stderr:
        print(child.stderr, file=sys.stderr)
    metrics = json.loads(child.stdout)
    if not isinstance(metrics, dict) or not metrics:
        raise ValueError(f"{path.name}: ожидался непустой объект JSON")
    return json.dumps(metrics, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("numbers", nargs="*", type=int)
    args = parser.parse_args()
    numbers = args.numbers or sorted(int(p.name) for p in LAB.glob("[0-9][0-9][0-9]") if p.is_dir())
    if not numbers:
        parser.error("нет опытов")
    errors = 0
    for number in numbers:
        try:
            expected = (folder(number) / "result.json").read_text(encoding="utf-8")
            actual = measure(number)
            if actual != expected:
                raise ValueError(f"результат расходится; получено:\n{actual[:2000]}")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"{number:03d} ERROR {exc}", file=sys.stderr)
            errors += 1
        else:
            print(f"{number:03d} OK")
    print(f"Совпали {len(numbers) - errors}/{len(numbers)}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
