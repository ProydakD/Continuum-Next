import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store


def attempts():
    with TemporaryDirectory() as folder:
        s = Store(Path(folder) / "lab.db", actor="writer")
        key = s.create_task("Экспорт", "Проверить строки", "Замер", version="v1")["id"]
        s.claim_task(key, expected_revision=1)
        for rev, name in enumerate(["plan", "plan-observation", "plan-failure", "plan-retry"], 2):
            s.checkpoint_task(key, "Сверить", name, entries=lab.example(name),
                              release=False, expected_revision=rev)
        return s.handoff(key)


def tickets(packet):
    return [f'{a["id"]} | {a["version"]} / {a["conditions"]} | {a["result"]} | повтор: {a["retry_when"]}'
            for a in packet["attempts"] if a["status"] == "failed"]


if __name__ == "__main__":
    p = attempts()
    rows = tickets(p)
    retry = lab.example("plan-failure")[0]["retry_when"]
    print(json.dumps(dict(rows=rows, by_retry=[a["id"] for a in p["attempts"] if a.get("retry_when")],
                          preserved=any(retry in r for r in rows), html_mentions=lab.report(p).count(retry)),
                     ensure_ascii=False))
