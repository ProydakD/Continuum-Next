"""python -B scripts/check_tide170.py REPO — воспроизведение Tide 170 на доверенной копии."""
import json
import sys
from collections import Counter
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

REV = "c853099725d0c320210fe4efa4dac33869977eb6"
INPUTS = "a82ad59dee74c41f189d6661cd4da959d53ce4ead33b8cb5e5144de72a67ae80"
LIMIT = 2048


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def check(root):
    # Проверяем снимок входов даже в архиве без истории Git. Допускаем CRLF.
    files = sorted((root / "continuum_next").glob("*.py"))
    files += [root / "experiments" / rel for rel in
              ("__init__.py", "tide/161/run.py", "tide/170/run.py", "tide/170/result.json")]
    digest = sha256()
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    if digest.hexdigest() != INPUTS:
        raise ValueError(f"Входные файлы расходятся с {REV}: {digest.hexdigest()}")
    reference = json.loads(files[-1].read_bytes())
    sys.path.insert(0, str(root))
    tide = import_module("experiments.tide.170.run")
    from continuum_next.compact import compact_context, expand_context

    cases, groups = {}, []
    with TemporaryDirectory() as work:
        db = Path(work) / "demo.db"
        demo = tide.impact_scenario(db)
        reader = tide.lab.Store(db, actor="Dana")
        for key in ("task_id", "control_id"):
            obj = reader.context(task_id=demo[key], for_use=True)
            original = canonical(obj)
            header = dict(obj)
            cards = header.pop("matches")
            groups.append({c["task_id"] for c in cards})
            packets = {
                "compact": canonical(compact_context(obj)),
                "template": canonical(tide.lab.encode(obj)),
                "worlds": canonical([header, len(cards), tide.fold(cards)]),
            }
            restored, count, tree = json.loads(packets["worlds"])
            restored["matches"] = [tide.unfold(tree, i) for i in range(count)]
            exact = {
                "compact": canonical(expand_context(json.loads(packets["compact"]))) == original,
                "template": canonical(tide.lab.decode(json.loads(packets["template"]))) == original,
                "worlds": canonical(restored) == original,
            }
            actions = [(c["task_id"], r["id"], r["action"])
                       for c in restored["matches"] for r in c["claims"]]
            uses = sorted((task, claim) for task, claim, a in actions if a == "use")
            expected = [(demo["control_id"], c) for c in ("client", "schema")] if key == "control_id" else []
            sizes = {name: len(blob) for name, blob in packets.items()}
            row = dict(sizes, cards=count, actions=dict(Counter(a for _, _, a in actions)),
                       loss=int(not exact["worlds"]))
            baseline = min(sizes["compact"], sizes["template"])
            cases[key] = dict(
                measured=row, native_bytes=len(original), exact=exact,
                matches_reference=row == reference[key] == tide.measure(json.loads(original)),
                use_on_expected_claims=uses == expected,
                saved_vs_best_pct=round(100 * (baseline - sizes["worlds"]) / baseline, 2),
                plan_gain_met=5 * sizes["worlds"] <= 4 * baseline,
                within_limit=sizes["worlds"] <= LIMIT, excess_bytes=max(0, sizes["worlds"] - LIMIT),
            )
    # Успешное воспроизведение не означает прохождение порога 2048.
    shared = len(groups[0] & groups[1])
    ok = shared == 4 and all(c["matches_reference"] and c["use_on_expected_claims"]
                            and all(c["exact"].values()) and c["plan_gain_met"] for c in cases.values())
    # Отдельные пробы исходного прототипа вне критериев 170.
    boundaries = {}
    for name, items in [
        ("empty_matches", []),
        ("missing_null", [{}, {"x": None}]),
        ("lists", [{"a":[1]}, {"a":[1,2]}]),
        ("bool_int", [{"b": False}, {"b": 0}]),
        ("rare_action", [{"a":"recheck"}]*9 + [{"a":"use"}]),
    ]:
        try:
            tree = json.loads(canonical(tide.fold(items)))
            rebuilt = [tide.unfold(tree, i) for i in range(len(items))]
            boundaries[name] = "exact" if canonical(rebuilt) == canonical(items) else "different"
        except Exception as exc:
            boundaries[name] = type(exc).__name__
    return dict(ok=ok, revision=REV, inputs_sha256=INPUTS, limit_bytes=LIMIT,
                additional_probes=boundaries,
                shared_tasks=shared, cases=cases)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    try:
        if len(sys.argv) != 2:
            raise ValueError("python -B scripts/check_tide170.py REPO")
        report = check(Path(sys.argv[1]).resolve(strict=True))
    except Exception as exc:
        report = dict(ok=False, error=f"{type(exc).__name__}: {exc}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["ok"] else 1)
