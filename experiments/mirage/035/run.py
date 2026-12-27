import json
from pathlib import Path
from tempfile import TemporaryDirectory


def test(root, n):
    flags = [int(i % 3 == 0) + 2 * int(i % 5 == 0) for i in range(n)]
    row, plane = root / "flags", root / "planes"
    width = (n + 7) // 8
    row.write_bytes(bytes(flags))
    plane.write_bytes(b"".join(
        sum(bool(v & mask) << i for i, v in enumerate(flags)).to_bytes(width, "little")
        for mask in (1, 2)
    ))

    def check():
        direct = row.read_bytes()
        bits = plane.read_bytes()
        both = int.from_bytes(bits[:width], "little") & int.from_bytes(bits[width:], "little")
        expected = [i for i, v in enumerate(flags) if v == 3]
        assert [i for i, v in enumerate(direct) if v == 3] == expected
        assert [i for i in range(n) if both >> i & 1] == expected
        return dict(row=len(direct), plane=len(bits), matches=len(expected))

    before = check()
    i = n - 1
    flags[i] ^= 3
    with row.open("r+b") as output:
        output.seek(i)
        output.write(bytes([flags[i]]))
    writes = 0
    with plane.open("r+b") as output:
        for pos in (i // 8, width + i // 8):
            output.seek(pos)
            value = output.read(1)[0] ^ (1 << (i % 8))
            output.seek(pos)
            writes += output.write(bytes([value]))
    return dict(before=before, after=check(), plane_update_bytes=writes)


with TemporaryDirectory() as folder:
    print(json.dumps({n: test(Path(folder), n) for n in (1, 13, 4096)}))
