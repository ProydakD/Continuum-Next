"""Физический размер индексов на неизменённых копиях БД после закрытия."""
from contextlib import closing
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sqlite3
from statistics import median
import sys
import tempfile
from zipfile import ZipFile


def stats(archive_path, expected):
    with archive_path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("wrong engine archive")
    rows = []
    cuts = {"own-512": "FULL"} | {f"prefix-{n}": f"{n}/FULL" for n in (32, 64, 128, 256, 512)}
    with tempfile.TemporaryDirectory() as work, ZipFile(archive_path) as z:
        names = set(z.namelist())
        for project in range(24):
            for cut, directory in cuts.items():
                entry = f"trials/III/{project}/journals/{directory}/ledger.sqlite3"
                sidecars = {ext: z.getinfo(entry+ext).file_size for ext in ("-wal", "-journal", "-shm")
                            if entry+ext in names}
                if sidecars.get("-wal", 0) or sidecars.get("-journal", 0):
                    raise ValueError("sidecar present; a single immutable file is not a snapshot")
                blob = z.read(entry)
                path = Path(work) / f"{project}-{cut}.sqlite3"
                path.write_bytes(blob)
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                    db.execute("PRAGMA query_only=ON")
                    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                        raise ValueError(entry)
                    page = db.execute("PRAGMA page_size").fetchone()[0]
                    unused = db.execute("PRAGMA freelist_count").fetchone()[0] * page
                    sizes = dict(db.execute("SELECT name,sum(pgsize) FROM dbstat GROUP BY name"))
                    indices = {n: sizes[n] for n, in db.execute(
                        "SELECT name FROM sqlite_schema WHERE type='index' AND rootpage>0")}
                    if not indices or unused + sum(sizes.values()) != len(blob):
                        raise ValueError("unaccounted page or missing index")
                    rows.append(dict(project=project, cut=cut, member=entry, sha256=sha256(blob).hexdigest(),
                                     db_bytes=len(blob), sidecars=sidecars, page_bytes=page, free_bytes=unused, indices=indices,
                                     index_bytes=sum(indices.values())))
    medians = {c: {stat: median(x[stat] for x in rows if x["cut"] == c)
                   for stat in ("db_bytes", "index_bytes", "free_bytes")} for c in cuts}
    return dict(sqlite=sqlite3.sqlite_version, archive=expected, medians=medians, measurements=rows)


if __name__ == "__main__":
    print(json.dumps(stats(Path(sys.argv[1]), sys.argv[2]), sort_keys=True))
