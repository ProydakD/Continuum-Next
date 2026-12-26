from collections import defaultdict
import io
import json
import re
import subprocess
from types import FunctionType
import unittest

from continuum_next.suggestions import _summary


def failure(self):
    self.fail("same condition")


def receipt(label, phase):
    events = []

    class Twin(unittest.TestCase):
        def test_case(self):
            pass

    fn = FunctionType(failure.__code__.replace(co_name=label), globals(), label)
    setattr(Twin, phase, fn)
    # Отдельный наблюдатель без вставки лишних фреймов в traceback.
    import sys

    prior = sys.getprofile()

    def observer(frame, event, arg):
        if event == "call" and frame.f_code is fn.__code__:
            events.append(frame.f_back.f_code.co_name)

    stream = io.StringIO()
    try:
        sys.setprofile(observer)
        result = unittest.TextTestRunner(stream=stream).run(Twin("test_case"))
    finally:
        sys.setprofile(prior)
    assert len(result.failures) == 1 and len(events) == 1
    text = re.sub(r"in [\d.]+s", "in 0.001s", stream.getvalue())
    return text, events[0]


def old_values(texts):
    # Ровно тот же старый код; передаём входы через stdin, не в командной строке.
    import sys
    import tempfile
    import zipfile
    raw = subprocess.check_output(["git", "archive", "--format=zip", "fda7cbb72ceabfcb200db6915632c0ef097928f8",
                                   "continuum_next"])
    with tempfile.TemporaryDirectory() as work:
        with zipfile.ZipFile(io.BytesIO(raw)) as snapshot:
            snapshot.extractall(work)
        program = ("import sys,json; sys.path.insert(0,'.'); from continuum_next.suggestions import _summary;"
                   "print(json.dumps([_summary(t).passed for t in json.load(sys.stdin)]))")
        return json.loads(subprocess.check_output([sys.executable, "-IBS", "-c", program],
                                                  cwd=work, input=json.dumps(texts).encode()))


rows = [receipt(label, phase) for label in ("setUp", "test_case", "shared", "tearDown")
        for phase in ("setUp", "test_case", "tearDown")]
roles = defaultdict(set)
for text, observed in rows:
    roles[text].add(observed == "_callTestMethod")
current = [_summary(text).passed for text, _ in rows]
legacy = old_values([text for text, _ in rows])
goal = [False if name == "_callTestMethod" else None for _, name in rows]


def assess(values):
    return dict(exact=sum(v is expected for v, expected in zip(values, goal)),
                false_counter=sum(v is False and expected is None for v, expected in zip(values, goal)),
                missed_counter=sum(v is None and expected is False for v, expected in zip(values, goal)))


quarantine = [None if len(roles[text]) > 1 else answer for (text, _), answer in zip(rows, current)]
phase_key = {(text, method) for text, method in rows}
print(json.dumps(dict(receipts=len(rows), unique_texts=len(roles), unique_with_phase=len(phase_key),
                      collisions=sum(len(value) > 1 for value in roles.values()),
                      legacy=assess(legacy), current=assess(current), quarantine=assess(quarantine),
                      phases=sorted({method for _, method in rows}))))
