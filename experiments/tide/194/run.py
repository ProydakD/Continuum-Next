import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store


def dispute():
    with TemporaryDirectory() as folder:
        s = Store(Path(folder) / "lab.db", actor="writer")
        key = s.create_task("Часы", "SLA", "Замер")["id"]
        s.claim_task(key, expected_revision=1)
        for rev, name in enumerate(["initial", "challenge"], 2):
            s.checkpoint_task(key, "Сверить", name, entries=lab.example(name),
                              release=False, expected_revision=rev)
        return [s.handoff(key, revision=r) for r in (3, 4)]


def court(packet, key):
    rows = [f'{key}: {lab.claims(packet)[key]["state"]}']
    for e in packet["evidence"]:
        if e["claim"] == key:
            rows.append(f'{e["stance"]} [{e.get("applicability", "?")}] {e["source"]}: {e["text"]}')
    return "\n".join(rows)


if __name__ == "__main__":
    before, after = dispute()
    line = court(after, "clock")
    markers = [e[k] for e in [lab.example("initial")[1], lab.example("challenge")[0]]
               for k in ("source", "text")]
    span = import_module("experiments.tide.192.run").span
    print(json.dumps(dict(row=line, chars=len(line), matched=span(line, markers),
                          prior=court(before, "clock").count("contradicts"),
                          html_window=span(lab.report(after), markers)), ensure_ascii=False))
