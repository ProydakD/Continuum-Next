"""Назначения, сертификация, выдача ровно одного оплаченного измерения."""

from collections import defaultdict

from .ledger import SCHEMA, Index, digest, read, require, rows, sibling, store, unique, write
from .policy import ARMS, BASES


def trial_id(row, split):
    return digest([SCHEMA, "II", split, row["project"], row["case"], row["visible"]])


def assignment(row, split):
    return dict(schema=SCHEMA, study="II", split=split, trial=trial_id(row, split),
                project=row["project"], case=row["case"], visible=row["visible"],
                branches=list(ARMS))


def inputs(path, split):
    index = {}
    for row in rows(path):
        unique(index, trial_id(row, split), row)
    return index


def certified(index):
    # Полный факторный план проверяется на целых проектах; межпроектных
    # ограничений, кроме уникальности (project, case), в II нет.
    oracle = sibling("oracle")
    projects = defaultdict(dict)
    seen = set()
    for trial, row in index.items():
        key = row["project"], row["case"]
        require(key not in seen, "duplicate task")
        seen.add(key)
        projects[row["project"]][trial] = row
    for group in projects.values():
        for trial, proof in zip(group, oracle.certify_many("II", group.values()), strict=True):
            require(proof["row_sha256"] == digest(group[trial]), "misbound certificate")
            yield dict(trial=trial, proof=proof)


def assign(path, out, split, freeze=None, public=None):
    baseline, stamp = None, None
    if split == "final":
        require(freeze is not None, "freeze.json from check required")
        frozen = read(freeze)
        stamp = digest(frozen)
        baseline = frozen["baseline"]
        require(frozen["split"] == "check" and frozen["study"] == "II"
                and frozen["projects"] >= 32 and baseline in BASES, "not a check winner")
        from .analysis import winner
        require(baseline == winner(frozen["selection"]), "invalid frozen baseline")
    else:
        require(freeze is None, "not final")
    index = inputs(path, split)
    roster = sorted({row["project"] for row in index.values()})
    out.mkdir(parents=True)
    public = public or out / "public"
    public.mkdir(parents=True)
    private = out / "private"
    private.mkdir()
    proofs = store(private / "certificates.jsonl", certified(index))
    jobs = store(public / "assignments.jsonl", (assignment(row, split) for row in index.values()))
    write(out / "roster.json", roster)
    manifest = dict(schema=SCHEMA, study="II", split=split, baseline=baseline,
                    projects=len(roster), freeze_sha256=stamp, roster_sha256=digest(roster),
                    assignments=jobs, certificates=proofs, branches=list(ARMS))
    write(out / "manifest.json", manifest)
    return manifest


def original(path, out, jobs):
    manifest = read(out / "manifest.json")
    split = manifest["split"]
    index = inputs(path, split)
    require(jobs.keys.keys() == index.keys() and jobs.lock == manifest["assignments"], "inputs")
    require(manifest["certificates"] == read(out / "private/certificates.lock"), "proof lock")
    roster = sorted({row["project"] for row in index.values()})
    require(roster == read(out / "roster.json") and digest(roster) == manifest["roster_sha256"],
            "roster")
    for trial, row in index.items():
        require(jobs.stamps[trial] == digest(assignment(row, split)), "changed assignment")
    return index


def reveal(trial, row, plans):
    require(plans["trial"] == trial and set(plans["arms"]) == set(ARMS), "plan mismatch")
    instruments = {p["id"]: p for p in row["visible"]["probes"]}
    commitment = digest(plans)
    arms = {}
    for arm in ARMS:
        plan = plans["arms"][arm]
        selected = plan.get("probe")
        if selected is None:
            arms[arm] = None
            continue
        require(selected in instruments, "unavailable probe")
        probe = instruments[selected]
        arms[arm] = dict(id=digest([trial, arm, commitment, selected]), probe=selected,
                         kind=probe["kind"], cost=probe["cost"], origin=probe["origin"],
                         value=row["private"]["outcomes"][selected])
    return dict(trial=trial, plans_sha256=commitment, arms=arms)


def observe(path, out, public=None):
    public = public or out / "public"
    with (Index(public / "assignments.jsonl") as jobs, Index(public / "plans.jsonl") as plans,
          Index(out / "private/certificates.jsonl") as certs):
        jobs.match(plans, certs)
        index = original(path, out, jobs)

        def readings():
            for trial, row in index.items():
                require(certs[trial]["proof"]["row_sha256"] == digest(row), "changed input")
                request = plans[trial]
                require(request["assignment_sha256"] == jobs.stamps[trial], "changed job")
                yield reveal(trial, row, request)

        return store(public / "readings.jsonl", readings())
