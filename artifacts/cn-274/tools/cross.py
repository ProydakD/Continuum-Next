"""Полные страницы и матрица переключений. Только временные синтетические БД."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cursor_274 as fixture


def check(ok, label):
    if not ok:
        raise ValueError(label)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def state(db):
    con = sqlite3.connect(db.path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        ddl = con.execute("SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name").fetchall()
        schema = [con.execute("pragma " + k).fetchone()[0] for k in ("user_version", "schema_version")]
        check(con.execute("pragma integrity_check").fetchall() == [("ok",)], "integrity")
        check(not con.execute("pragma foreign_key_check").fetchall(), "foreign keys")
        return dict(ddl=sha(canonical(ddl)), schema=schema, audit=db.audit(),
                    dump=sha("\n".join(con.iterdump()).encode()))
    finally:
        con.close()


async def collect(root, builds, stable):
    from continuum_next import Store

    policy = fixture.create(root, stable)
    db = Store(root / "profile.db", actor="operator", strict=True)
    initial = state(db)
    query = dict(task_id=policy["task_id"], policy=policy, objective="note_rank",
                 version="v2", conditions="bench", compare_history=True)
    modes = ("store", "cli", "mcp")
    start = {}
    responses = {}
    for mode in modes:
        for name, path in builds.items():
            first = (await fixture.batch(root, path, mode, query, {"initial": {}}))["initial"]
            start.setdefault(name, {})[mode] = first
            check(first == start[name]["store"], f"first {name} {mode}")
            check(0 < first["next_offset"] == len(first["ranked"]) and not first["verified"], "boundary")
    for mode in modes:
        for dst, path in builds.items():
            # Все три первых ответа побайтно равны в каноническом JSON.
            # Запросы продолжения дедуплицированы по (источник сборки, смещение).
            req = {}
            for src in builds:
                p = start[src]["store"]
                req[src] = dict(snapshot=p["snapshot"], offset=p["next_offset"])
                req[src + ".zero"] = dict(snapshot=p["snapshot"], offset=0)
            req["restart"] = {}
            answer = await fixture.batch(root, path, mode, query, req)
            responses.setdefault(dst, {})[mode] = answer
            check(answer == responses[dst]["store"], f"second {dst} {mode}")
            check(answer["restart"] == start[dst][mode], "restart")
            check(state(db) == initial, "read mutated profile")
    matrix, sizes = [], []
    for dst in builds:
        order = fixture.expected(dst, stable)
        first = start[dst]["store"]
        second = responses[dst]["store"][dst]
        check(fixture.ids(first) + fixture.ids(second) == order, "rank ordering")
        check(second["next_offset"] is None and second["offset"] == first["next_offset"], "offset")
        check(second["snapshot"] == first["snapshot"], "stamp")
        check([first["recommended"], second["recommended"]] == [order[0]] * 2, "leader")
        for group, n in first["totals"].items():
            parent = "history_effect" if group in first["history_effect"] else None
            check(sum(len((p[parent] if parent else p)[group]) for p in (first, second)) == n, "totals")
        sizes.extend(len(canonical(p)) for p in (first, second))
        for src in builds:
            for inbound in modes:
                for outbound in modes:
                    page = start[src][inbound]
                    a = responses[dst][outbound]
                    cross = (dst in fixture.PIN) != (src in fixture.PIN)
                    if cross:
                        check(a[src] == a[src + ".zero"] == {"error": fixture.ERROR}, "accepted foreign cursor")
                        check(first["snapshot"] != page["snapshot"], "collision")
                        result = dict(rejected=True, at_zero=True, restart=True)
                    else:
                        check(a[src] == second and a[src + ".zero"] == first, "unexpected disagreement")
                        result = fixture.measure(page, a[src], order)
                        if dst != src and src in fixture.PIN:
                            missing = "scan.a%03d" % (page["next_offset"] - 1 - int(stable))
                            pair = (["scan.b"], [missing])
                            check((result["duplicates"], result["missing"]) ==
                                  (pair if src == "272" else pair[::-1]), "wrong old failure")
                        else:
                            check(result["unique"] == result["rows"] == len(order), "lost row")
                    matrix.append(dict(src=src, dst=dst, inbound=inbound, outbound=outbound, **result))
    check(max(sizes) <= 24576, "page size")
    for name in set(builds) - set(fixture.PIN):
        for a, b in [(start[name]["store"], start["273"]["store"]),
                     (responses[name]["store"][name], responses["273"]["store"]["273"])]:
            check(a != b and dict(a, snapshot=b["snapshot"]) == b, "2.7.3 data or order changed")
    old, new = (fixture.expected(n, stable) for n in ("272", "273"))
    return dict(request=query, state_before=initial, state_after=state(db), first=start, replies=responses,
                matrix=matrix, max_bytes=max(sizes),
                first_different_rank_zero_based=next(i for i, (x, y) in enumerate(zip(old, new)) if x != y),
                transitions=dict(Counter("denied" if t["rejected"] else "legacy_loss" if t["missing"]
                                         else "complete" for t in matrix)))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    check(bool(args.source) == bool(args.wheel), "need both builds, or neither")
    builds = {}
    for name, pin in fixture.PIN.items():
        p = args.repo.resolve() / f"artifacts/cn-{name}/accepted/wheel/continuum_next-2.7.{name[-1]}-py3-none-any.whl"
        check(sha(p.read_bytes()) == pin, "old wheel mismatch")
        builds[name] = p
    if args.source:
        builds.update(source=args.source.resolve(), wheel=args.wheel.resolve())
    sys.path.insert(0, str(builds["272"]))
    args.out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        meta = {n: fixture.identity(p, root) for n, p in builds.items()}
        for name, row in meta.items():
            check(row["version"] == "2.7." + (name[-1] if name in fixture.PIN else "4"), "build")
        for case in ("moved", "stable"):
            (root / case).mkdir()
            data = await collect(root / case, builds, case == "stable")
            path = args.out / (case + ".json")
            path.write_bytes(canonical(dict(builds=meta, **data)) + b"\n")
            print(json.dumps(dict(case=case, transitions=data["transitions"], max_bytes=data["max_bytes"],
                                  sha256=sha(path.read_bytes()))), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
