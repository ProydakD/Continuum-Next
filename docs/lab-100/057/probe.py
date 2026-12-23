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
    from test_global_memory import git
    original = git(case.exp, "rev-parse", "HEAD")
    local = case.open(case.exp)

    def state():
        view = local.context(task_id=case.control, workspace=case.ws, for_use=True, version=original)
        return view["matches"][0]["claims"][0]["action"], case.action(local, case.control)

    print("initial", state())
    for scope in ("branch:experiment", "checkout"):
        store = case.open(case.exp, review_scope=scope)
        plan = store.impact(**args)
        store.impact(**args, confirm=plan["digest"])
        print(scope, state())
        git(case.exp, "commit", "--allow-empty", "-m", "advance")
        print("next", state())
finally:
    case.doCleanups()
