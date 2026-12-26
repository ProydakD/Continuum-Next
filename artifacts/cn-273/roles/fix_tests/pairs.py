"""Подробный пересчёт независимого эталона и первый контрпример версии."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="Дерево исходников либо распакованный wheel")
    parser.add_argument("--tests", type=Path, default=Path("tests"), help="Каталог с обоими test_273*.py")
    args = parser.parse_args()
    repo = args.repo.resolve(strict=True)
    tests = args.tests.resolve(strict=True)
    sys.path[:0] = [str(repo), str(tests)]
    import continuum_next
    import test_273_history
    import test_273_pairs

    files = {continuum_next: repo / "continuum_next/__init__.py",
             test_273_history: tests / "test_273_history.py", test_273_pairs: tests / "test_273_pairs.py"}
    for module, path in files.items():
        if Path(module.__file__).resolve() != path.resolve():
            raise RuntimeError(f"Импортирована другая копия модуля: {module.__file__}")
    report = dict(version=continuum_next.__version__, first=None, groups={}, checks=0, failed=0,
                  inputs={str(p): sha256(p.read_bytes()).hexdigest() for p in files.values()})
    for case, expected, actual in test_273_pairs.comparisons():
        row = report["groups"].setdefault(case[0], dict(checks=0, failed=0, observations=0, stats=0, choices=0))
        row["checks"] += 1
        report["checks"] += 1
        if expected != actual:
            row["failed"] += 1
            row["observations"] += expected[0] != actual[0]
            row["stats"] += expected[1] != actual[1]
            row["choices"] += expected[2] != actual[2]
            report["failed"] += 1
            report["first"] = report["first"] or dict(case=case, expected=expected, actual=actual)
    report["ok"] = report["checks"] == 2520 and report["failed"] == 0
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
