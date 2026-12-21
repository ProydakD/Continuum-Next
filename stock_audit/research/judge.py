"""Локальный прогон приёмки. Запускается только в просмотренной копии проекта."""
from hashlib import sha256
import json
from pathlib import Path
import time
import unittest

import test_acceptance


if __name__ == "__main__":
    tests = unittest.defaultTestLoader.loadTestsFromModule(test_acceptance)
    cases = []
    start = time.perf_counter_ns()
    for group in tests:
        for test in group:
            result = unittest.TestResult()
            test.run(result)
            cases.append({"id": test.id(), "passed": result.wasSuccessful() and not result.skipped,
                          "errors": [text for _, text in result.failures + result.errors]})
    report = {"policy": sha256(Path("policy.py").read_bytes()).hexdigest(),
              "tests": sha256(Path("test_acceptance.py").read_bytes()).hexdigest(),
              "elapsed_ns": time.perf_counter_ns() - start, "cases": cases}
    print(json.dumps(report, ensure_ascii=False))
