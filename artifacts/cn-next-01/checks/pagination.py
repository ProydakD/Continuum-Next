"""Сверка публичных страниц bootstrap на общем журнале 2.5.0. Только временные БД."""
from __future__ import annotations

from collections import Counter
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
from uuid import UUID

FIXED = 1_700_000_000


def digest(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def populate(store_class, db):
    handles = [store_class(db, actor=actor) for actor in ("reader", "other")]
    for number in range(20):
        store = handles[number % 2]
        workspace = "secondary" if number % 4 == 0 else "lab"
        task = store.create_task("Meter " + str(number), "Датчик", "Inspect", workspace)["id"]
        state = number % 7
        if not state:
            continue
        store.claim_task(task, workspace, lease_seconds=60 if state == 1 else 600, expected_revision=1)
        if state in (3, 4):
            store.checkpoint_task(task, "Continue", "Marker", workspace, expected_revision=2, release=state == 3)
        if state in (5, 6):
            entries = [dict(kind="claim", id="p", text="Use source"),
                       dict(kind="evidence", id="o", claim="p", text="Measured", source="meter.js",
                            stance="supports", conditions="local", version="a")]
            store.finish_task(task, "Future", workspace, entries=entries, conclusions=["p"], expected_revision=2)
            if state == 6:
                store.reopen_task(task, "New input", "Measure again", workspace, expected_revision=3)
    store = handles[0]
    rule = dict(kind="business", text="Запись", scope="orders", reason="Observed", source="meter.js",
                version="a", conditions="local", expected_revision=0)
    store.publish_rule("orders.live", **rule)
    store.publish_rule("orders.past", **rule)
    store.retire_rule("orders.past", "Do not apply", expected_revision=1)
    changed = dict(source="meter.js", conditions="local", version="b", reason="New source")
    store.impact(**changed, confirm=store.impact(**changed)["digest"])


def measure(store_class, db):
    store = store_class(db, actor="reader", create=False)
    results, actions = [], {}
    for workspace in ("lab", "secondary"):
        head = store.bootstrap(workspace)["cursor"]
        actions[workspace] = Counter(row["action"] for row in store.changes(workspace=workspace, limit=100)["events"])
        choices = itertools.product((0, head // 2, head), (None, "marker", "ДАТЧИК", "Future", "missing"),
                                    ("open", "all", "available", "mine", "expired"), (1, 4))
        for at, term, kind, size in choices:
            options = dict(at_seq=at, limit=size, query=term, include_done=kind == "all")
            if kind not in ("open", "all"):
                options.update(lease=kind, lease_at=FIXED + 100)
            ids, pages = set(), []
            while True:
                page = store.bootstrap(workspace, **options)
                for task in page["tasks"]:
                    if task["id"] in ids:
                        raise ValueError("duplicate task across pages")
                    ids.add(task["id"])
                pages.append(page)
                if page["before_seq"] is None:
                    break
                options.update(before_seq=page["before_seq"])
            results.append([workspace, at, term, kind, size, len(pages), len(ids), digest(pages)])
    return dict(actions=actions, pages=sum(r[5] for r in results), cases=len(results),
                nonempty=sum(bool(r[6]) for r in results), digest=digest(results), rows=results)


def worker(source, db, create):
    sys.path.insert(0, str(source))
    from continuum_next import Store

    if create:
        sequence = itertools.count(1)
        with patch("continuum_next.store.uuid.uuid4", side_effect=lambda: UUID(int=next(sequence))), \
                patch("continuum_next.store.time.time", return_value=FIXED):
            populate(Store, db)
    with patch("continuum_next.store.time.time", return_value=FIXED + 100):
        print(json.dumps(measure(Store, db)))


def main(snapshots, out):
    expected = None
    profiles = {}
    with tempfile.TemporaryDirectory() as work:
        for label in ("base", "start", "candidate02"):
            source = snapshots / label
            db = Path(work) / (label + ".db")
            if expected:
                shutil.copyfile(Path(work) / "base.db", db)
            command = [sys.executable, "-B", "-I", "-X", "utf8", Path(__file__).resolve(), label, source, db]
            raw = subprocess.check_output(command, cwd=work, timeout=90)
            observed = json.loads(raw)
            print(label, observed["cases"], observed["pages"], observed["digest"], flush=True)
            if expected and observed != expected:
                raise ValueError(f"{label}: different public pages")
            expected = observed
            profiles[label] = observed["digest"]
    with out.open("xb") as stream:
        stream.write((json.dumps(dict(expected, versions=profiles), ensure_ascii=False, indent=2) + "\n").encode())


if __name__ == "__main__":
    if len(sys.argv) == 4:
        worker(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[1] == "base")
    else:
        main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
