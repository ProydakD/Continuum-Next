"""Экзамен на цепочках в Store; ответы моделей при повторе не генерируются."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import Store
from exam import HERE, forms


def measure_chain(root, switches):
    sources = []
    entries = []
    for name, watched, complete, requires in [
        ("A", switches[0], switches[1], []), ("B", switches[2], switches[3], ["A"])
    ]:
        path = root / (name + ".txt")
        path.write_bytes(name.encode())
        if watched == "1":
            sources.append(dict(kind="file", path=path.name, source=name, conditions="test"))
        entries += [
            dict(kind="claim", id=name, requires=requires, complete_basis=complete == "1", text=name),
            dict(kind="evidence", id="obs" + name, claim=name, text=name, source=name,
                 stance="supports", conditions="test", sha256=sha256(path.read_bytes()).hexdigest()),
        ]
    watch = root / "watch.json"
    watch.write_text(json.dumps(dict(workspace="lab", sources=sources)), encoding="utf-8")
    db = Store(root / "state.db", actor="exam", watch=watch if sources else None)
    key = db.create_task("chain", "read B", "check", version="a")["id"]
    db.claim_task(key, expected_revision=1)
    db.checkpoint_task(key, "read", "recorded", expected_revision=2, entries=entries)
    for move in "01":
        context = db.context(task_id=key, strict=True, for_use=True, conditions="test",
                             version="a" if move == "0" else "b")
        claim, = [c for c in context["matches"][0]["claims"] if c["id"] == "B"]
        yield switches + move, int(claim["action"] == "use")


def truth():
    results = {}
    for value in range(16):
        with TemporaryDirectory() as work:
            results.update(measure_chain(Path(work), f"{value:04b}"))
    return results


def main():
    actual = truth()
    responses = json.loads((HERE / "responses.json").read_text("utf-8"))
    scores = {}
    for name, card, codes in forms():
        assert card == (HERE / f"{name}.txt").read_text("utf-8")
        answer = responses[name]
        assert len(answer) == 32 and set(answer) <= set("01")
        errors = [k for k, bit in zip(codes, answer) if int(bit) != actual[k]]
        scores[name] = dict(errors=len(errors), false_use=sum(1 - actual[k] for k in errors), cases=errors)
    totals = {g: {m: sum(r[m] for name, r in scores.items() if name.startswith(g))
                  for m in ("errors", "false_use")} for g in ("x", "y")}
    totals["constant_errors"] = 4 * min(sum(actual.values()), 32 - sum(actual.values()))
    return dict(totals=totals, scores=scores, actual=actual)


if __name__ == "__main__":
    print(json.dumps(main()))
