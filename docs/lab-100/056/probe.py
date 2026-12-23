from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0, str(Path("tests").resolve()))
from test_review_scope import WorktreeReview
from continuum_next import ConflictError

case = WorktreeReview()
case.setUp()
try:
    args = dict(workspace=case.ws, source="other", conditions="local", reason="new",
                sha256=sha256(case.changed).hexdigest())
    for mode in ("checkout", "release:lab:" + "1" * 64, "project"):
        a, b = [case.open(p, review_scope=mode) for p in (case.exp, case.main)]
        plan = a.impact(**args)
        assert plan["digest"] != b.impact(**args)["digest"]
        for stage in ("before", "after"):
            try:
                b.impact(**args, confirm=plan["digest"])
            except ConflictError:
                print(mode.split(":")[0], stage, "conflict")
            else:
                raise AssertionError("unexpected transfer")
            print(a.impact(**args, confirm=plan["digest"])["status"])
finally:
    case.doCleanups()
