"""Сертификация и закрытие списка назначений до первой пробы."""

from datetime import datetime, timezone
import json

from ..oracle import certify_many
from .policy import BASELINES, BRANCHES
from .records import archive, digest, projects, require, write


def winner(standings):
    return min(BASELINES, key=lambda p: (-standings[p]["share"], standings[p]["price"], p))


def validate_freeze(frozen):
    require(frozen["split"] == "check" and frozen["n_projects"] >= 32 and
            frozen["branches"] == list(BRANCHES) and
            frozen["order"] == ["-share", "price", "name"] and
            set(frozen["candidates"]) == set(BASELINES), "несовместимая фиксация")
    for tally in frozen["candidates"].values():
        require(tally["n"] == 8*frozen["n_projects"] and
                tally["share"] == tally["proved"]/tally["n"] and
                tally["price"] == tally["paid"]/tally["n"], "нарушен баланс check")
    require(frozen["baseline"] == winner(frozen["candidates"]), "подмена победителя check")


def partition(rows):
    certificates = certify_many("IV", rows)
    views, assigned = {}, []
    for row, certificate in zip(rows, certificates, strict=True):
        visible = row["visible"]
        view = digest(visible)
        views[view] = dict(view=view, visible=visible)
        assigned.append(dict(project=row["project"], case=row["case"], view=view,
                             row_sha256=certificate["row_sha256"], proof=digest(certificate)))
    return assigned, certificates, list(views.values())


def assign(path, out, split, freeze=None):
    require((split == "final") == bool(freeze), "для final нужен freeze с check")
    frozen = None
    if freeze:
        frozen = json.loads(freeze.read_bytes())
        validate_freeze(frozen)
    out.mkdir(parents=True, exist_ok=True)
    total = n = 0
    with (archive(out, "assignments") as assignments,
          archive(out, "certificates") as certs, archive(out, "views") as views):
        for project, rows in projects(path):
            assigned, proofs, public = partition(rows)
            assignments(project, assigned)
            certs(project, proofs)
            views(project, public)
            total += len(rows)
            n += 1
    manifest = dict(study="IV", split=split, model="program", n_projects=n, cases=total,
                    branches=list(BRANCHES), assignments=total * len(BRANCHES), frozen=frozen,
                    completed_utc=datetime.now(timezone.utc).isoformat(),
                    hashes={k: digest(json.loads((out / (k + ".sha256.json")).read_bytes()))
                            for k in ("assignments", "certificates", "views")})
    write(out / "assignment.json", manifest)
    write(out / "roster.json", sorted(json.loads((out / "assignments.sha256.json").read_bytes())))
    return {k: v for k, v in manifest.items() if k != "frozen"}
