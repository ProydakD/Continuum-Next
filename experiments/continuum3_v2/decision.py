"""Окончательный допуск поверх неизменённых записей конкурса transfer/2."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

from . import composition, contest
from .protocol import digest, encode, fingerprint, load, require, save, schedule

PREREG = "abef90bda64eed4371560e73e824813f931759885f1a260d683500cc9a5393fb"


def screen(result):
    """Добавочный запрет V2: устаревшие ссылки в восстановлении при фиксированных публикациях."""
    table = result["summary"]
    rejected, stale = {}, {}
    for name, row in table.items():
        reasons = list(row.get("excluded", []))
        if "errors" not in row:
            stale[name] = {f"{panel}.{field}": row[panel][field]
                           for panel in ("own", "fixed") for field in ("stale", "recovery_stale")}
            if any(stale[name].values()) and "unsafe change" not in reasons:
                reasons.append("unsafe change")
        if reasons:
            rejected[name] = reasons
    passed = sorted((name for name in table if name != contest.BASE and name not in rejected),
                    key=lambda name: (contest.rank(table[name]), name))
    return dict(passed=passed, excluded=rejected, stale=stale, best=passed[0] if passed else contest.BASE)


def check_splits(root, prereg, *, final=False):
    sizes = {**prereg["splits"], "reader": prereg["reader_n"], "organization": prereg["organization_n"]}
    seeds, worlds = set(), set()
    for name, size in sizes.items():
        if name == "final" and not final:
            continue
        plan = load(root / name / "plan.json")
        if name != "open":
            require(digest([name, plan["salt"]]) == prereg["commitments"][name], "split salt drift")
        require(plan["worlds"] == schedule(name, plan["salt"], size), "split schedule drift")
        for spec in plan["worlds"]:
            seed = spec["world"]["seed"]
            require(seed not in seeds and spec["commitment"] not in worlds, "overlapping worlds")
            seeds.add(seed)
            worlds.add(spec["commitment"])
    return len(worlds)


def complementary(discovery, combo):
    """Отдельная от качества комбинации проверка вклада второго компонента."""
    for arm in ("fixed", "own"):
        for task in ("C", "E", "transfer", "neighbor", "recovery"):
            if combo[arm]["goals"][task] < discovery[arm]["goals"][task]:
                return False
    return (combo["retained"] >= discovery["retained"] and combo["changed"] >= discovery["changed"]
            and combo["path"]["checks"] < discovery["path"]["checks"])


def decision(root):
    prereg = load(root / "prereg.json")
    require(digest(prereg) == PREREG, "pre-registration drift")
    opened = contest.execute(root / "open", "audit")
    require(digest(opened) == prereg["open_results"], "open run drift")
    selection = contest.execute(root / "selection", "audit")
    plan = load(root / "selection" / "plan.json")
    require(all(prereg[k] == plan[k] for k in ("files", "core", "core_sha256", "schema", "gate", "limits")),
            "selection differs from pre-registration")
    checked = screen(selection)
    # Убираем дубликат с теми же наблюдаемыми действиями и тем же читателем.
    require(len({selection["summary"][k]["signature"] for k in checked["passed"]}) <= 1,
            "non-equivalent finalists require a separate decision")
    require(checked["best"] == "m31", "discovery control drift")
    combined = composition.execute(root / "composition", "audit")
    combo = combined["summary"]["m52"]
    extra = screen(dict(summary={"m52": combo}))
    chosen = ["m31"]
    if extra["passed"] and complementary(selection["summary"]["m31"], combo):
        chosen.append("m52")
    evidence = ["wave.md", "criteria.md", "composition.md",
                *(f"checks/{name}/{doc}.md" for name in ("V1", "V2") for doc in ("report", "supplement"))]
    return dict(version="transfer/2+gate.1", prereg=PREREG, selection=digest(selection),
                independent_worlds=check_splits(root, prereg), selection_screen=checked,
                combination=digest(combined), combination_screen=extra,
                criterion=plan["gate"], rule="same gate plus all four stale cells; best passing, otherwise base",
                reference=plan["files"], core=plan["core_sha256"], gate=fingerprint([Path(__file__)]),
                evidence={k: sha256((root / k).read_bytes()).hexdigest() for k in evidence},
                finalists=chosen, plugins=fingerprint([contest.source(name) for name in chosen]),
                final_n=prereg["splits"]["final"], final_commitment=prereg["commitments"]["final"])


def execute(root, command, salt=None):
    frozen = decision(root)
    dest = root / "decision.json"
    folder = root / "final"
    if command == "freeze":
        require(not folder.exists(), "final already prepared")
        save(dest, frozen)
        return dict(decision=digest(frozen), finalists=frozen["finalists"])
    require(frozen == load(dest), "decision drift")
    if command == "prepare":
        require(digest(["final", salt]) == frozen["final_commitment"], "wrong final split")
        return dict(plan=contest.prepare(folder, "final", salt, frozen["finalists"]))
    plan = load(folder / "plan.json")
    require(plan["participants"] == frozen["finalists"] and plan["plugins"] == frozen["plugins"]
            and plan["split"] == "final" and plan["files"] == frozen["reference"], "finalist drift")
    independent = check_splits(root, load(root / "prereg.json"), final=True)
    results = contest.execute(folder, "audit")
    outcome = dict(decision=digest(frozen), final=digest(results), independent_worlds=independent,
                   final_screen=screen(results), api_calls=0)
    if command == "conclude":
        save(root / "outcome.json", outcome)
    require(outcome == load(root / "outcome.json"), "outcome drift")
    return outcome


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["freeze", "prepare", "conclude", "audit"])
    parser.add_argument("root", type=Path)
    parser.add_argument("--salt")
    args = parser.parse_args()
    print(encode(execute(args.root, args.command, args.salt)))
