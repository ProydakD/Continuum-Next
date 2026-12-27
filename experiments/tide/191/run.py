import json
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.report import render_report


def example(name):
    return json.loads(Path("examples", name + ".json").read_bytes())


def history():
    # Сокращённый сценарий tests/test_report.py: меняется основание часов.
    with TemporaryDirectory() as folder:
        s = Store(Path(folder) / "lab.db", actor="writer")
        key = s.create_task("Стенд", "Оценить SLA", "Замер", version="v1")["id"]
        s.claim_task(key, expected_revision=1)
        entries = example("initial")
        entries[1].update(sha256="a" * 64, conditions="локально")
        s.checkpoint_task(key, "Сверить", "Замер", entries=entries, expected_revision=2)
        reader = Store(s.path, actor="reader")
        reader.claim_task(key, expected_revision=3)
        for rev, digest in enumerate("aba", 4):
            reader.verify_source(key, "ping", conditions="локально", reason=f"Проверка {rev}",
                                 expected_revision=rev, sha256=digest * 64)
        reader.finish_task(key, "Сверка завершена", conclusions=["sla"], expected_revision=7)
        return [s.handoff(key, revision=r) for r in range(3, 9)]


class Body(HTMLParser):
    def handle_data(self, data):
        self.words.append(data)


def report(packet):
    parser = Body()
    parser.words = []
    parser.feed(render_report(packet).split("<body>", 1)[1])
    return " ".join(" ".join(parser.words).split())


def claims(p):
    return {c["id"]: c for c in p["claims"]}


def pulse(packets, key):
    states = []
    for p in packets:
        state = claims(p).get(key, {}).get("state", "?")
        if not states or states[-1][1] != state:
            states.append((p["task"]["revision"], state))
    return key + ": " + " → ".join(f"r{r} {s}" for r, s in states)


if __name__ == "__main__":
    packets = history()
    row = pulse(packets, "sla")
    print(json.dumps(dict(row=row, chars=len(row), final_mentions=report(packets[-1]).count("needs_revalidation"))))
