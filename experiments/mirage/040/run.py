import json
from pathlib import Path
from tempfile import TemporaryDirectory


def replay(folder, period):
    archive = folder / "archive"
    buckets = folder / "calendar"
    buckets.mkdir()
    rows = [dict(task=i % 11, note=f"trial {i}", expires=i % period + 1) for i in range(96)]
    with archive.open("wb") as stream:
        for row in rows:
            encoded = json.dumps(row).encode() + b"\n"
            stream.write(encoded)
            with (buckets / str(row["expires"])).open("ab") as page:
                page.write(encoded)

    def survivors(file):
        return [json.loads(line) for line in file.read_bytes().splitlines()]

    assert archive.stat().st_size == sum(file.stat().st_size for file in buckets.iterdir())
    rewrites = deletes = verified = 0
    for day in range(1, period + 1):
        kept = [row for row in survivors(archive) if row["expires"] > day]
        rewrites += archive.write_bytes(b"".join(json.dumps(r).encode() + b"\n" for r in kept))
        (buckets / str(day)).unlink()
        deletes += 1
        actual = [r for page in buckets.iterdir() for r in survivors(page)]
        by_note = lambda r: r["note"]
        assert sorted(actual, key=by_note) == sorted(survivors(archive), key=by_note)
        verified += 1
    return dict(control_rewritten=rewrites, unlinks=deletes, days_verified=verified)


results = {}
for period in (6, 96):
    with TemporaryDirectory() as folder:
        results[period] = replay(Path(folder), period)
print(json.dumps(results))
