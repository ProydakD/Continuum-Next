"""Один физический журнал 2.7.2, две версии Store.recommend, одинаковые первые страницы."""
import argparse
from collections import Counter
from contextlib import contextmanager
import hashlib
import inspect
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time


def measure(cn, path, count, now, past):
    calls = Counter()
    statements = Counter()

    class Instrumented(cn.Store):
        @contextmanager
        def _tx(self, **kw):
            with super()._tx(**kw) as conn:
                conn.set_trace_callback(lambda q: statements.update([q.split()[0].upper()]))
                yield conn

    store = Instrumented(path, actor="scale", strict=True)
    bindings = [dict(task_id=t, experiment="scan.b", method="read.b", hit=["yes"], miss=["no"])
                for t in (now, past)]
    target = dict(version="v2", conditions="bench")
    policy = dict(workspace="lab", task_id=now, scope="service", **target, bindings=bindings)

    def ask():
        return store.recommend(now, policy=policy, objective="note_rank", compare_history=True, **target)

    from continuum_next import planning_history as history
    fn = history._separate_signs
    lines, first = inspect.getsourcelines(fn)
    loop = first + next(i for i, line in enumerate(lines) if "for obs in evidence.values():" in line)

    def trace(frame, event, arg):
        if event == "call":
            if frame.f_code is fn.__code__:
                calls["separation_passes"] += 1
                return trace
            if frame.f_code is history._measurement_issue.__code__:
                calls["measurement_checks"] += 1
        elif event == "line" and frame.f_lineno == loop:
            calls["loop_tests"] += 1
        return None

    times = []
    warm = ask()
    for _ in range(3):
        statements.clear()
        start = time.perf_counter_ns()
        reply = ask()
        times.append(time.perf_counter_ns() - start)
        assert reply == warm
    statements.clear()
    sys.settrace(trace)
    try:
        assert ask() == warm
    finally:
        sys.settrace(None)
    assert calls["separation_passes"] == 1 and calls["measurement_checks"] == count
    assert calls["loop_tests"] - 1 == count + 1 and statements["SELECT"] > 0
    chosen = warm["recommended"]
    assert chosen == ("scan.b" if cn.__version__ == "2.7.2" else "scan.a")
    return dict(attempts=count, facts=count + 1, same_signature=count, nanoseconds=times,
                median_ms=statistics.median(times) / 1e6, statements=statements, calls=calls,
                recommended=chosen, version=cn.__version__, module=cn.__file__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--new", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--read", nargs=5)
    opts = parser.parse_args()
    wheel = (opts.base if not opts.read else Path(opts.read[0])).resolve()
    sys.path[:0] = [str(wheel), str(opts.kit.resolve() / "review272")]
    import continuum_next as cn
    import alias_probe
    assert str(cn.__file__).startswith(str(wheel))
    if opts.read:
        _, db, count, now, past = opts.read
        print(json.dumps(measure(cn, Path(db), int(count), now, past)))
        return
    assert cn.__version__ == "2.7.2"
    opts.out.mkdir(parents=True)
    summary = dict(python=sys.version, sqlite=sqlite3.sqlite_version, system=platform.platform(),
                   wheels=[hashlib.sha256(p.read_bytes()).hexdigest() for p in (opts.base, opts.new)], rows=[])
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "scale.db"
        store = cn.Store(path, actor="scale", strict=True)
        now, past = (alias_probe.start(store, name) for name in ("current", "past"))
        rev = 3
        start = 0
        for count in (256, 1024, 4096):
            while start < count:
                rows = [alias_probe.negative("a", "stage")] if not start else []
                for i in range(start, min(start + 28, count)):
                    args = ("a", str(i), "alias", "no") if i % 2 else ("b", str(i), "scan.b", "yes")
                    rows.extend(alias_probe.positive(*args))
                store.checkpoint_task(past, "Next", "Reading", expected_revision=rev, release=False, entries=rows)
                rev += 1
                start = min(start + 28, count)
            for package in (opts.base, opts.new):
                cmd = [sys.executable, "-I", "-B", "-S", "-X", "utf8", *sys.argv, "--read",
                       str(package), str(path), str(count), now, past]
                result = subprocess.run(cmd, capture_output=True)
                name = opts.out / f"{count}-{package.stem}"
                name.with_name(name.name + ".stderr").write_bytes(result.stderr)
                name.with_name(name.name + ".stdout").write_bytes(result.stdout)
                if result.returncode:
                    raise RuntimeError((cmd, result.returncode, result.stderr))
                data = json.loads(result.stdout)
                summary["rows"].append(dict(command=cmd, exit=result.returncode, **data))
                print(data, flush=True)
                (opts.out / "summary.json").write_bytes((json.dumps(summary, indent=2) + "\n").encode())
    assert len({r["statements"]["SELECT"] for r in summary["rows"]}) == 1


if __name__ == "__main__":
    main()
