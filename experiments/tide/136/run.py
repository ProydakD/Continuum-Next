import json
from importlib import import_module

m = import_module("experiments.tide.131.run")
t = import_module("experiments.tide.132.run")
p = import_module("experiments.tide.133.run")
from test_applicability import chain, proof


def fixture():
    return [chain(), [proof("cal", "A", "prod")], [dict(kind="withdraw", target="cal", reason="x")]]


def observe(batches, version="v1", queries=({},)):
    with m.TemporaryDirectory() as tmp:
        path = m.Path(tmp) / "lab.db"
        uid = m.Store(path, actor="start").create_task("demo", "test", "step", version=version)["id"]
        target = batches[0][2]["id"]
        for i, batch in enumerate(batches):
            store = m.Store(path, actor=f"a{i}")
            store.claim_task(uid, expected_revision=1 + 2*i)
            store.checkpoint_task(uid, "step", "done", expected_revision=2 + 2*i,
                                  entries=batch, release=True)
            result = []
            for query in queries:
                packet = store.context(task_id=uid, for_use=True, **query)
                row, = [c for c in packet["matches"][0]["claims"] if c["id"] == target]
                result.append(row["action"])
            yield result


if __name__ == "__main__":
    sample = fixture()
    twin = p.project(sample)
    print(json.dumps(dict(states=m.replay(sample), clone=m.replay(twin),
                          actions=list(observe(sample)), projected=list(observe(twin)))))
