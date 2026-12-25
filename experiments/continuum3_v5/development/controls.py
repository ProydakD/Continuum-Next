"""Dev VI: передача собственных наблюдений в новую сессию, не статистическая выборка."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import memory, sql
from .experiment import save
from .history import digest, retrieve
from .session import request


def run():
    report = {}
    base = dict(op="put", source="visible-test", version="r4", scope="alpha",
                conditions="history", source_version="meter-1")
    fact = dict(base, key="fee", id="a", payload=dict(at="2026-01-01", text="test: 0 -> zero"))
    rev = dict(op="withdraw", id="rev", target="a", reason="superseded")
    other = dict(fact, scope="beta", id="b")
    stale = dict(fact, version="r3", id="c")
    next_fact = dict(fact, id="a2", source_version="meter-2",
                     payload=dict(at="2026-01-02", text="test: 0 -> explicit zero"))
    task = dict(requirement="Check zero conversion", files={"fee.js": "module.exports = x => x"},
                editable=["fee.js"])
    for name, cls in (("FULL", memory.Journal), ("SQL", sql.Journal)):
        histories = {}
        for order, extras in (("AB", [other, stale]), ("BA", [stale, other])):
            with TemporaryDirectory() as folder:
                db = Path(folder) / "control.sqlite"
                chain = []
                for item, expected in ((None, []), (fact, [fact]), (extras[0], [fact]),
                                       (extras[1], [fact]), (rev, []), (next_fact, [next_fact])):
                    if item:
                        with cls(db) as book:
                            book.apply(item)
                    with cls(db) as book:
                        rows, details = retrieve(book, "alpha", "r4", name, task["requirement"])
                        if rows != [r["payload"] for r in expected] or not book.query(dict(op="audit"))["ok"]:
                            raise ValueError("foreign, stale or revoked input leaked")
                    history = [dict(date=r["at"], change=r["text"]) for r in rows]
                    body = request(task, history, "gpt-6.3-astra")
                    chain.append(dict(step=item and item["id"], available=[r["id"] for r in expected],
                                      rev=details["rev"], read=details["selection"], request=digest(body)))
                histories[order] = chain
        report[name] = histories
    projected = [[r["request"] for r in sequence] for orders in report.values() for sequence in orders.values()]
    if any(h != projected[0] for h in projected):
        raise ValueError("wrapper or irrelevant-event difference")
    return dict(observed=report, calls=0, identical_projections=True, origins=0,
                scope="synthetic filtered replay, reopen per event; no quality inference")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    result = run()
    save(cli.parse_args().out, result)
    print(json.dumps({"digest": digest(result), "identical_projections": result["identical_projections"]}))
