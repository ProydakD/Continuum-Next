import json
import sys
import textwrap
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.display import watch_notice


def lines(repeat):
    for i in range(1, 13):
        notice = watch_notice(dict(states={"changed": i, "missing": 0 if repeat else i + 1},
                                   pending=True, affected_tasks=i, restorations=i % 3))
        for line in notice.splitlines():
            yield from textwrap.wrap(line, width=48)


def play(repeat):
    transitions = list(pairwise(lines(repeat)))
    result = dict(total=len(transitions))
    for label, region in [("head", slice(2)), ("tail", slice(-2, None))]:
        sheet = defaultdict(set)
        cues = []
        for before, after in transitions:
            cue = tuple(before.split()[region])
            sheet[cue].add(after)
            cues.append(cue)
        result[label] = dict(resolved=sum(len(sheet[c]) == 1 for c in cues),
                             distinct=len(sheet), collisions=sum(len(v) > 1 for v in sheet.values()))
    return result


print(json.dumps(dict(normal=play(False), same_ending=play(True))))
