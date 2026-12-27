import json
from pathlib import Path
from tempfile import TemporaryDirectory
from continuum_next import Store


def example(name):
    return json.loads(Path(f"examples/{name}.json").read_text("utf8"))


def encode(batches):
    names = {}

    def slot(key):
        return names.setdefault(key, len(names))

    def event(row):
        match row["kind"]:
            case "claim":
                return ["c", slot(row["id"]), *map(slot, row.get("requires", []))]
            case "evidence":
                return [{"supports": "+", "contradicts": "-"}[row["stance"]],
                        slot(row["id"]), slot(row["claim"])]
            case "withdraw":
                return ["w", slot(row["target"])]
            case _:
                raise ValueError("unsupported event")

    return [[event(row) for row in batch] for batch in batches]


def decode(recipe):
    def event(op, key, *refs):
        name = f"n{key}"
        if op == "w":
            return dict(kind="withdraw", target=name, reason="x")
        if op == "c":
            return dict(kind="claim", id=name, text="x", requires=[f"n{i}" for i in refs])
        return dict(kind="evidence", id=name, claim=f"n{refs[0]}", source=name, text="x",
                    stance={"+": "supports", "-": "contradicts"}[op])
    return [[event(*row) for row in batch] for batch in recipe]


def replay(batches):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "demo.db"
        uid = Store(path, actor="a").create_task("demo", "test", "step")["id"]
        history = []
        for i, batch in enumerate(batches):
            store = Store(path, actor=f"a{i}")
            store.claim_task(uid, expected_revision=1 + 2*i)
            store.checkpoint_task(uid, "step", "done", expected_revision=2 + 2*i,
                                  entries=batch, release=True)
            history.append({c["id"]: c["state"] for c in store.handoff(uid)["claims"]})
        return history


demo = [example("initial"), example("challenge")]
if __name__ == "__main__":
    recipe = encode(demo)
    original, clone = replay(demo), replay(decode(recipe))
    try:
        replay(demo[-1:])
        standalone = True
    except ValueError:
        standalone = False
    print(json.dumps(dict(recipe=recipe, original=original, clone=clone, standalone=standalone)))
