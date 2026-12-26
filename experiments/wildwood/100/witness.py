"""Опыт 100: инструмент живёт только в отдельном процессе клиента."""
from contextlib import redirect_stdout, ExitStack
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

FIELDS = ("recommended", "ranked", "snapshot", "next_offset", "observations",
          "attempts", "warnings", "remaining_hypotheses")


class Book(dict):
    """Только адресные чтения верхнего уровня. Копии, C-код и обход не отслеживаются."""
    def __init__(self, value, reads):
        super().__init__(value)
        self.reads = reads

    def __getitem__(self, key):
        self.reads.add(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        self.reads.add(key)
        return super().get(key, default)

    def __contains__(self, key):
        self.reads.add(key)
        return super().__contains__(key)


def exercise(script, drop=None, instrument=False):
    from continuum_next import planning
    from continuum_next.ledger import canonical
    import test_270_planning as fixture

    requests = []
    watched = set()
    original = planning.recommend

    def observe(*args, **kwargs):
        requests.append(sha256(canonical([args, kwargs]).encode()).hexdigest())
        page = original(*args, **kwargs)
        if drop is not None:
            page = {k: v for k, v in page.items() if k != drop}
        return Book(page, watched) if instrument else page

    output = StringIO()
    result = failure = None
    with ExitStack() as stack:
        stack.enter_context(patch.object(planning, "recommend", observe))
        stack.enter_context(patch.object(fixture, "recommend", observe))
        stack.enter_context(redirect_stdout(output))
        try:
            runpy.run_path(script, run_name="__main__")
        except (KeyError, AssertionError, IndexError, TypeError, ValueError) as exc:
            if drop is None:
                raise
            failure = type(exc).__name__
        else:
            result = json.loads(output.getvalue())
    return result, requests, failure, watched


def investigate(script, training):
    baseline, calls, _, _ = exercise(script)
    result, observed, _, reads = exercise(script, instrument=True)
    if not calls or result != baseline or calls != observed:
        raise RuntimeError("регистрация не прозрачна")
    outcomes = {}
    if not training:
        for field in FIELDS:
            other, route, failed, _ = exercise(script, drop=field)
            outcomes[field] = (failed or ("route" if calls != route else
                                          "result" if other != baseline else "same"))
    return dict(baseline=baseline, calls=len(calls), read=sorted(reads), outcomes=outcomes)


if __name__ == "__main__":
    sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "tests")]
    print(json.dumps(investigate(sys.argv[1], sys.argv[2] == "cards")))
