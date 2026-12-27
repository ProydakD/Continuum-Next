import json
from pathlib import Path
from tempfile import TemporaryDirectory

import shutil
import struct


def test(root, step):
    source, copy, plain = [root / name for name in ("source", "copy", "plain")]
    heads = {}
    with source.open("wb") as stream, plain.open("wb") as control:
        for i in range(512):
            key = i % step
            row = struct.pack(">II8s", key, i, b"review")
            offset = stream.tell()
            stream.write(row + struct.pack(">i", heads.get(key, -1)))
            heads[key] = offset
            control.write(row)

    shutil.copyfile(source, copy)
    raw = plain.read_bytes()
    expected = [v for k, v, _ in struct.iter_unpack(">II8s", raw) if k == 0][::-1]
    pos = heads[0]
    history = []
    volume = 0
    with copy.open("rb") as stream:
        while pos >= 0:
            stream.seek(pos)
            record = stream.read(20)
            volume += len(record)
            k, version, _, previous = struct.unpack(">II8si", record)
            assert k == 0 and previous < pos
            history.append(version)
            pos = previous
    assert history == expected
    return dict(control_bytes=len(raw), file_bytes=copy.stat().st_size,
                read_bytes=volume, seeks=len(history), versions=len(expected))


with TemporaryDirectory() as folder:
    print(json.dumps({n: test(Path(folder), n) for n in (32, 1)}))
