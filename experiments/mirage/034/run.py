import json
from pathlib import Path
from tempfile import TemporaryDirectory


def pack(row):
    size = len(row).to_bytes(2)
    return size + row + size


def frames(raw):
    rows = []
    pos = 0
    while pos + 4 <= len(raw):
        header = raw[pos:pos + 2]
        stop = pos + 2 + int.from_bytes(header)
        if raw[stop:stop + 2] != header:
            break
        rows.append(raw[pos + 2:stop])
        pos = stop + 2
    return rows


def lines(raw):
    return [json.loads(line).encode() for line in raw.split(b"\n")[:-1]]


def test(path, chunks, read):
    path.write_bytes(b"".join(chunks))
    raw = path.read_bytes()
    ends = [sum(map(len, chunks[:i + 1])) for i in range(len(chunks))]
    misses = 0
    for cut in range(len(raw) + 1):
        count = sum(end <= cut for end in ends)
        misses += read(raw[:cut]) != rows[:count]
    path.write_bytes(raw.replace(b"open", b"Open", 1))
    changed = read(path.read_bytes())
    return dict(size=len(raw), cuts=len(raw) + 1, misses=misses,
                silent=changed != rows and len(changed) == len(rows))


rows = [("open\n" * i + "шаг").encode() for i in range(1, 13)]
with TemporaryDirectory() as folder:
    file = Path(folder) / "journal"
    print(json.dumps(dict(
        framed=test(file, list(map(pack, rows)), frames),
        jsonl=test(file, [json.dumps(r.decode(), ensure_ascii=False).encode() + b"\n"
                         for r in rows], lines),
    )))
