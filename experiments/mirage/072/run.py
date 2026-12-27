import json
from itertools import product


def schedule(periods, mode):
    load = [0] * 60
    for i, p in enumerate(periods):
        if mode == "forecast":
            phase = min(range(p), key=lambda r: (sum(load[r:12:p]), r))
        elif mode == "rotate":
            phase = i % p
        else:
            phase = 0
        for t in range(phase, len(load), p):
            load[t] += 1
    future = load[12:]
    return sum(max(0, n-1) for n in future), max(future), sum(future)


def series(options):
    results = {}
    for mode in ("sync", "rotate", "forecast"):
        traces = [schedule(ps, mode) for ps in product(options, repeat=5)]
        results[mode] = dict(cases=len(traces), surplus=sum(t[0] for t in traces),
                             worst=max(t[1] for t in traces), starts=sum(t[2] for t in traces))
    return results


print(json.dumps(dict(aligned=series([3, 4, 6]), crossing=series([5, 7, 11]))))
