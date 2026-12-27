"""Независимые снимки вызовов тестов; данные остаются в процессе."""
import json
from pathlib import Path
import sys
import unittest
import zlib

from continuum_next import planning
from continuum_next.ledger import canonical

SESSIONS = (
    "270_planning.MethodHistory", "270_planning.DirectConfirmation",
    "271_history.ObservationTransfer", "271_identity.MethodIdentity",
    "272_history.HistoricalEvidence", "273_pairs.AliasBoundaries",
    "274_cursor.CursorContract",
)


def collect():
    sys.path.insert(0, str(Path("tests").resolve()))
    sessions = {}
    seen = set()

    def record(frame, event, result):
        if event != "return" or frame.f_code is not planning.recommend.__code__ or not isinstance(result, dict):
            return
        names = frame.f_code.co_varnames[:frame.f_code.co_argcount + frame.f_code.co_kwonlyargcount]
        values = frame.f_locals
        key = canonical({name: values[name] for name in names})
        if key not in seen and len(rows) < 8:
            rows.append((json.loads(key), json.loads(canonical(result))))
            seen.add(key)

    for name in SESSIONS:
        rows = sessions[name] = []
        suite = unittest.defaultTestLoader.loadTestsFromName("test_" + name)
        outcome = unittest.TestResult()
        sys.setprofile(record)
        try:
            suite.run(outcome)
        finally:
            sys.setprofile(None)
        assert outcome.wasSuccessful(), (outcome.failures, outcome.errors)
    return sessions


def archive(samples, dictionary):
    size = len(dictionary)
    errors = 0
    for sample in samples:
        encoder = zlib.compressobj(zdict=dictionary)
        block = encoder.compress(sample) + encoder.flush()
        size += len(block)
        decoder = zlib.decompressobj(zdict=dictionary)
        errors += decoder.decompress(block) + decoder.flush() != sample
    return dict(bytes=size, errors=errors)


if __name__ == "__main__":
    source = collect()
    old, new = [], []
    for name, rows in source.items():
        dest = old if name < "272" else new
        dest.extend(canonical(report).encode() for _, report in rows)
    print(json.dumps(dict(samples={name: len(rows) for name, rows in source.items()},
                          plain=archive(new, b""), last=archive(new, old[-1][-32768:]),
                          city=archive(new, b"".join(old)[-32768:]))))
