import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

def trail(packet, key):
    claims = lab.claims(packet)
    rows = []
    for dep in claims[key]["blocked_by"]:
        rows.append(f'{key} ← {dep}: {claims[dep]["state"]}')
        for e in packet["evidence"]:
            if e["claim"] == dep and e["applicability"] == "stale" and e["verification"]:
                rows.append(f'  {e["source"]}: {e["verification"]["reason"]}')
    return "\n".join(rows)


def span(text, markers):
    positions = [i for i in range(len(text)) if text.startswith(tuple(markers), i)]
    widths = []
    for start in positions:
        ends = [text.find(m, start) for m in markers]
        if min(ends) >= 0:
            widths.append(max(i + len(m) for i, m in zip(ends, markers)) - start)
    return min(widths, default=None)


if __name__ == "__main__":
    failed, recovered = lab.history()[3:5]
    markers = ["sla", "clock", "bench:first", "Проверка 5"]
    line = trail(failed, "sla")
    print(json.dumps(dict(line=line, length=len(line), matched=span(line, markers),
                          html_window=span(lab.report(failed), markers), after=trail(recovered, "sla"))))
