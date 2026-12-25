"""Координатор. Корень ответов не вложен в корень назначений."""
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import time

from . import pilot
from .design import LIMITS, MODEL, SEEDS, design, require_pinned
from .evidence import digest, file_hash, read, require, save, wire
from .worlds import generate


def _utc():
    return datetime.now(timezone.utc).isoformat()


def allocate(plan):
    return [(d, i) for d, n in plan["sizes"].items() for i in range(n)]


def _path(root, d, i):
    return root / d / f"{i}.json"


def pair(root, vault, item):
    d, i = item["direction"], item["index"]
    public, private = _path(root / "inputs", d, i), _path(vault, d, i)
    require(file_hash(public) == item["public"] and file_hash(private) == item["private"], "changed input or truth")
    trial = read(public)
    require(trial["direction"] == d and trial["project"] == item["project"], "wrong input")
    return trial, read(private)


def _paths(root, vault):
    root, vault = root.resolve(), vault.resolve()
    require(not root.is_relative_to(vault) and not vault.is_relative_to(root), "use disjoint directories")


def prepare(root, vault, phase, pin=None, seed=None):
    _paths(root, vault)
    plan = design(phase)
    if phase == "final":
        require(pin == digest(plan) and type(seed) is int and seed > 0 and seed not in SEEDS.values(),
                "pin code and choose a fresh private seed")
    else:
        seed = SEEDS[phase]
    root.mkdir(parents=True, exist_ok=False)
    vault.mkdir(parents=True, exist_ok=False)
    save(root / "prereg.json", plan)
    save(vault / "seed.json", dict(seed=seed, phase=phase, prereg=digest(plan)))
    entries, panel = [], []
    start = _utc()
    for d, i in allocate(plan):
        public, private = generate(d, phase, seed, i)
        lhs, rhs = _path(root / "inputs", d, i), _path(vault, d, i)
        save(lhs, public)
        save(rhs, private)
        entries.append(dict(direction=d, index=i, project=public["project"], family=public.get("family"),
                            public=file_hash(lhs), private=file_hash(rhs)))
        if d == "II":
            panel.append((public, private))
    api = pilot.prepare(root / "pilot", panel, MODEL, phase=phase)
    estimate = api["estimate"]
    require(set(estimate) == set(LIMITS) and all(estimate[k] <= v for k, v in LIMITS.items()),
            "pilot exceeds approved maximum")
    index = dict(prereg=digest(plan), seed_commitment=file_hash(vault / "seed.json"),
                 plan_sha256=api["plan_sha256"], projects=entries, prepared=start, finished=_utc())
    check_index(index, plan)
    save(root / "assignments.json", index)
    save(vault / "anchor.json", dict(assignments=digest(index), prereg=digest(plan)))
    return dict(prepared=len(entries), prereg=digest(plan), assignments=digest(index),
                plan_sha256=index["plan_sha256"], estimate=estimate)


def check_index(index, plan):
    rows = index["projects"]
    require(index["prereg"] == digest(plan), "wrong preregistration")
    require([(r["direction"], r["index"]) for r in rows] == allocate(plan), "lost or duplicate assignment")
    require(len({r["project"] for r in rows}) == len(rows), "duplicate project")


def load(root, vault):
    _paths(root, vault)
    index, plan = read(root / "assignments.json"), read(root / "prereg.json")
    require_pinned(plan)
    check_index(index, plan)
    require(read(vault / "anchor.json") == dict(assignments=digest(index), prereg=digest(plan))
            and index["seed_commitment"] == file_hash(vault / "seed.json"), "assignment anchor")
    return index, plan


def panel(root, vault, index):
    return [pair(root, vault, e) for e in index["projects"] if e["direction"] == "II"]


def verify(root, vault):
    from . import judge
    index, plan = load(root, vault)
    seed = read(vault / "seed.json")["seed"]
    for entry in index["projects"]:
        d, i = entry["direction"], entry["index"]
        public, private = pair(root, vault, entry)
        require(wire((public, private)) == wire(generate(d, plan["phase"], seed, i)), "world drift")
        if d != "II":
            getattr(judge, "audit_" + d.lower())(public, private)
    audit = pilot.audit(root / "pilot", panel(root, vault, index), index["plan_sha256"])
    return dict(assignments=digest(index), projects=len(index["projects"]), pilot=audit)


def location(root, item):
    return root / "trials" / item["direction"] / str(item["index"])


def primary_files(path):
    # Журналы движка во вложенных каталогах остаются как диагностика.
    # Автономны только первичные записи и контрольные суммы верхнего уровня.
    return {f.name: file_hash(f) for f in path.iterdir() if f.is_file() and f.name != "done.json"}


def completed(root, item):
    dest = location(root, item)
    if not dest.exists():
        return False
    done = read(dest / "done.json")
    require(done["input"] == digest(item) and done["files"] == primary_files(dest), "corrupted trial")
    return True


def _worker(root, vault, item):
    from . import synthesis, trajectory, adaptation, transfer
    from .trajectory import _peak_rss
    runners = {"I": synthesis, "III": trajectory, "IV": adaptation, "V": transfer}
    public, private = pair(root, vault, item)
    final = location(root, item)
    final.parent.mkdir(parents=True, exist_ok=True)
    # При прерывании прежний временный каталог сохраняется; его отчёт не смешивается с новым.
    work = Path(tempfile.mkdtemp(prefix=final.name + "-pending-", dir=final.parent))
    started = _utc()
    wall, cpu = time.perf_counter_ns(), time.process_time_ns()
    result = runners[item["direction"]].run_project(public, private, work)
    save(work / "result.json", result)
    save(work / "usage.json", dict(
        start=started, finish=_utc(), wall_ns=time.perf_counter_ns()-wall,
        cpu_ns=time.process_time_ns()-cpu, process_peak_bytes=_peak_rss(),
        bytes=sum(f.stat().st_size for f in work.rglob("*") if f.is_file()), tokens=None,
        requests=0, usd=None, input=digest(item)))
    save(work / "done.json", dict(input=digest(item), files=primary_files(work)))
    work.rename(final)
    return item["direction"], item["index"]


def status(root, vault):
    index, plan = load(root, vault)
    counts = {}
    for item in index["projects"]:
        d = item["direction"]
        if d != "II":
            counts[d] = counts.get(d, 0) + int(completed(root, item))
    return dict(phase=plan["phase"], targets=plan["sizes"], local=counts,
                unfinished=[p.name for p in (root / "trials").glob("*/*-pending-*")],
                model=pilot.status(root / "pilot"))


def execute(root, vault, jobs, take=None, resume=False):
    index, _ = load(root, vault)
    trials = root / "trials"
    trials.mkdir(exist_ok=resume)
    require(1 <= jobs <= 12 and (take is None or take >= 0), "invalid execution bounds")
    todo = [e for e in index["projects"] if e["direction"] != "II" and not completed(root, e)]
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(_worker, root, vault, item) for item in todo[:take]]
        for number, future in enumerate(as_completed(futures), 1):
            d, i = future.result()
            print(f"{number}/{len(futures)} {d}:{i} sealed", flush=True)
    return status(root, vault)


def _recheck(root, vault, item):
    from . import synthesis, trajectory_metrics, adaptation, transfer_report
    work, d = location(root, item), item["direction"]
    require(completed(root, item), "missing trial")
    public, private = pair(root, vault, item)
    if d == "I":
        result = synthesis.recount(work, public, private)
    elif d == "III":
        result = trajectory_metrics.recount(work, public, private)
    elif d == "IV":
        result = adaptation.recount(work)
    else:
        result = transfer_report.replay(work)
    require(wire(result) == wire(read(work / "result.json")), "offline score changed")
    return file_hash(work / "done.json")


def recount(root, vault, out, jobs):
    index, plan = load(root, vault)
    out.mkdir(parents=True, exist_ok=False)
    items = [e for e in index["projects"] if e["direction"] != "II"]
    require(1 <= jobs <= 12, "invalid jobs")
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        checkpoints = [pool.submit(_recheck, root, vault, item) for item in items]
        hashes = {item["project"]: future.result() for item, future in zip(items, checkpoints, strict=True)}
    score = pilot.score(root / "pilot", panel(root, vault, index), index["plan_sha256"])
    save(out / "pilot.json", score)
    save(out / "audit.json", dict(phase=plan["phase"], assignments=digest(index), trials=hashes,
                                  score=digest(score), receipt_head=score["status"]["head"]))
    return dict(trials=len(hashes), pilot=score["status"], verified=file_hash(out / "audit.json"))
