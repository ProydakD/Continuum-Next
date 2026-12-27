import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.applicability import flag

import traceback


def capture(value, label):
    try:
        flag(value)
    except ValueError as exc:
        before = type(exc), exc.args
        exc.add_note(label)
        assert before == (type(exc), exc.args)
        return exc


def wrap(exc, suppress):
    try:
        raise RuntimeError("outer") from (None if suppress else exc)
    except RuntimeError as outer:
        return outer


labels = ["receipt:001", "receipt:002"]
first, second = [capture(v, label) for v, label in zip((0, None), labels)]
index = {str(exc): tag for exc, tag in zip((first, second), labels)}
result = {"lookup": [index[str(exc)] for exc in (first, second)]}
for mode, error in [
    ("direct", first), ("chain", wrap(first, False)),
    ("group", ExceptionGroup("two", [first, second])),
    ("hidden", wrap(first, True)),
]:
    rendered = "".join(traceback.format_exception(error))
    result[mode] = [rendered.count(tag) for tag in labels]
print(json.dumps(result))
