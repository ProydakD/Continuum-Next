"""Формат закрытого входа и публичная предрегистрация P4."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import platform
import random
import re
import subprocess

HERE = Path(__file__).parent
STRATEGIES = ("S0", "N1")
METHODS = ("a", "b")
TIMEOUT = 10
SEED = 27401


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode("utf-8")).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(encode(value) + "\n", encoding="utf-8", newline="\n")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def files_at(folder):
    """Фиксированные имена: не интерпретировать команды или пути из описания опыта."""
    names = {path.name for path in folder.iterdir()}
    required = {"source.mts", "test.mts"}
    require(required <= names <= required | {"helper.mts"}, "unexpected module set")
    result = {}
    for name in sorted(names):
        path = folder / name
        require(path.is_file() and not path.is_symlink() and path.resolve() == path, "invalid module")
        result[name] = path.read_bytes()
    return result


def snapshot(files):
    return digest({name: sha256(body).hexdigest() for name, body in files.items()})


@dataclass(frozen=True)
class Case:
    folder: Path
    fingerprint: str
    expected: tuple[bool, ...]


def screened_case(folder, proof):
    fingerprint = snapshot(files_at(folder))
    raw, clean = proof["raw"], proof["clean"]
    require(fingerprint == proof["snapshot"], "changed snapshot")
    require(all(isinstance(row, list) and all(type(v) is bool for v in row) for row in (raw, clean))
            and raw == clean and len(clean) >= 2, "failed equivalence screen")
    return Case(folder, fingerprint, tuple(clean))


def inspect_panel(root):
    root = root.resolve()
    index = read(root / "index.json")
    require(index["runner"] == sha256((HERE / "runner.mjs").read_bytes()).hexdigest(), "changed runner")
    panels, inputs = [], {}
    for num, family in enumerate(index["families"], 1):
        key = f"f{num:02d}"
        cases, previous, safe = [], None, 0
        pairs = family["pairs"]
        for number, pair in enumerate(pairs, 1):
            folder = root / key / f"t{number:02d}"
            before, after = [screened_case(folder / stage, pair[stage]) for stage in ("before", "after")]
            old, new = files_at(before.folder), files_at(after.folder)
            source, replacement = old.pop("source.mts"), new.pop("source.mts")
            require(source != replacement and old == new and len(before.expected) == len(after.expected)
                    and all(after.expected), "unqualified transition")
            require(previous in (None, source), "broken chronological chain")
            previous = replacement
            if all(before.expected):
                safe += 1  # Не назначать повтор неизменившегося основания.
            else:
                cases.append(before)
            cases.append(after)
        require(cases and len(cases) <= 129 and len({case.fingerprint for case in cases}) == len(cases),
                "empty, duplicate or oversized panel")
        inputs[key] = cases
        excluded, initial = family["excluded"], family["excluded_initial"]
        require(type(excluded) is int and excluded >= 0, "invalid exclusion count")
        require(type(initial) is int and initial in (0, 1), "invalid excluded baseline count")
        panels.append(dict(family=key, safe=safe, changed=len(pairs) - safe,
                           excluded=excluded, excluded_initial=initial,
                           steps=[dict(snapshot=c.fingerprint, count=len(c.expected)) for c in cases]))
    require(panels, "empty panel")
    preparation = {k: index[k] for k in ("preparation_ns", "preparation_calls")}
    require(all(type(v) is int and v >= 0 for v in preparation.values()), "invalid preparation")
    preparation["screen_digest"] = digest(index)
    return panels, inputs, preparation


def versions():
    import continuum_next

    def sources(folder):
        return snapshot({f.name: f.read_bytes() for f in folder.iterdir() if f.suffix in {".py", ".mjs"}})

    node = subprocess.check_output(["node", "--version"], text=True, timeout=TIMEOUT).strip()
    require(re.fullmatch(r"v24\.\d+\.\d+", node), "Node 24 required")
    return dict(python=platform.python_version(), node=node, adapter=sources(HERE),
                package=sources(Path(continuum_next.__file__).parent))


def assignments(plan):
    rng = random.Random(plan["seed"])
    for panel in plan["panels"]:
        family = panel["family"]
        for step, item in enumerate(panel["steps"], 1):
            order = list(STRATEGIES)
            rng.shuffle(order)
            for strategy in order:
                yield dict(id=f"{family}-{step:03d}-{strategy}", family=family, step=step, repeat=1,
                           strategy=strategy, history="shared", **item)


def register(root, out, candidate):
    require(re.fullmatch("[a-f0-9]{64}", candidate), "expected candidate SHA-256")
    panels, _, prep = inspect_panel(root)
    plan = dict(series="P4", project="local01", version=1, seed=SEED, candidate=candidate,
                versions=versions(), panels=panels, **prep, reader="program", model=None, effort=None,
                primary="N1-S0; selected slice agrees with full suite / all assignments",
                policy="a=floor(n/2) first tests, b=rest; cost=tests; hit=assertion failure",
                chronology="only previous measured full suites within a family; one immutable panel",
                inference="one project, descriptive pairs only; no confirmation or generalization",
                break_even="from first prefix with cumulative N1 time < S0 and matches >= S0, "
                           "same one-off preparation for both; track through end. Tokens unavailable.",
                counters="perf_counter_ns; input file bytes; process and Store calls; no model, tariff or human",
                limits=dict(probes=1, risk=0, timeout_seconds=TIMEOUT, cost="ceil(n/2)", judge=1),
                stop="all assignments; stop before propagating an unconfirmed pair",
                ties="product tie-break; methods ordered a,b",
                command="node --permission --allow-fs-read=. test.mts [a|b|all]")
    jobs = list(assignments(plan))
    out.mkdir(parents=True, exist_ok=False)
    write(out / "plan.json", plan)
    write(out / "assignments.json", jobs)
    write(out / "manifest.json", dict(plan=digest(plan), assignments=digest(jobs), size=len(jobs)))
    for name in ("trials", "judges"):
        (out / f"{name}.jsonl").touch()


def registered(out):
    plan, jobs, manifest = (read(out / f"{name}.json") for name in ("plan", "assignments", "manifest"))
    require(manifest == dict(plan=digest(plan), assignments=digest(jobs), size=len(jobs))
            and jobs == list(assignments(plan)), "changed registration")
    return plan, jobs, manifest
