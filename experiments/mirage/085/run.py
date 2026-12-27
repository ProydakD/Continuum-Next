import argparse
import contextlib
import io
import itertools
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.cli import parser


def probe(flag, action, values):
    isolated = argparse.ArgumentParser(add_help=False)
    isolated._add_action(action)
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        try:
            ns = isolated.parse_args([flag, *values])
        except SystemExit as exc:
            return ("exit", exc.code)
    return ("value", type(getattr(ns, action.dest)).__name__)


root = parser()
commands = next(a.choices for a in root._actions if isinstance(a, argparse._SubParsersAction))
groups = defaultdict(list)
for name, scope in [("root", root), *commands.items()]:
    for action in scope._actions:
        for flag in action.option_strings:
            if flag.startswith("--") and flag != "--help":
                shape = (type(action), action.nargs, action.type, action.choices)
                signature = tuple(probe(flag, action, args) for args in ([], ["word"]))
                groups[flag].append((name, shape, signature))
pairs = misses = alerts = false = 0
missed_flags = set()
for flag, items in groups.items():
    for (_, a, sa), (_, b, sb) in itertools.combinations(items, 2):
        pairs += 1
        alerts += sa != sb
        false += sa != sb and a == b
        if a != b and sa == sb:
            misses += 1
            missed_flags.add(flag)
print(json.dumps(dict(pairs=pairs, name_misses=alerts-false+misses, probe_misses=misses,
                      alerts=alerts, false=false, missed_flags=sorted(missed_flags))))
