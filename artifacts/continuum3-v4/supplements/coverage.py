"""Посчитать объединение успешных имён тестов ядра, а не число запусков."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platforms import ROOT, CANDIDATE, results


def targeted(prefix):
    logs = ROOT / "logs"
    text = (logs / (prefix + ".stderr")).read_text(encoding="utf-8")
    tests = re.findall(r"^test\S+ \(([^)]+)\) \.\.\. ok$", text, flags=re.MULTILINE)
    if (int((logs / (prefix + ".exit")).read_bytes()) or
            len(tests) != 15 or len(set(tests)) != 15 or "skipped" in text):
        raise ValueError(f"{prefix}: expected 15 successful tests")
    return set(tests)


def main():
    windows = results(CANDIDATE / "logs", "final-full")
    linux = results(ROOT / "logs", "ubuntu-full-optional")
    isolated = targeted("interop-fixture-tests")
    if isolated != targeted("interop-offline") or not isolated <= windows.keys() or windows.keys() != linux.keys():
        raise ValueError("unmatched test names")
    win = {name for name, state in windows.items() if state == "ok"}
    wsl = {name for name, state in linux.items() if state == "ok"}
    covered = win | wsl | isolated
    print(json.dumps({"distinct_tests": len(windows), "windows_full": len(win), "linux_full": len(wsl),
                      "intersection_full": len(win & wsl), "union_full": len(win | wsl),
                      "windows_wheel_interop": len(isolated), "additional": sorted(isolated - win - wsl),
                      "union_with_targeted": len(covered), "unverified": sorted(windows.keys() - covered)},
                     sort_keys=True, indent=2))
    if covered != set(windows):
        raise ValueError("some tests have no passing run")


if __name__ == "__main__":
    main()
