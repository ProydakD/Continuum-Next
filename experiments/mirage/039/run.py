import json
from pathlib import Path
from tempfile import TemporaryDirectory

from struct import pack, unpack


def compare(root, start, width):
    old = bytes(range(256)) * 16
    new = old[:start] + b"!" * width + old[start + width:]
    live, pocket, a, b = [root / name for name in ("live", "pocket", "a", "b")]
    control = a.write_bytes(old) + b.write_bytes(new)
    live.write_bytes(old)
    for i in range(10):
        control += live.write_bytes((a if i % 2 else b).read_bytes())
        assert live.read_bytes() == (old if i % 2 else new)

    def toggle(cut=False):
        encoded = pocket.read_bytes()
        offset, = unpack(">I", encoded[:4])
        with live.open("r+b") as output:
            output.seek(offset)
            replaced = output.read(len(encoded) - 4)
            output.seek(offset)
            size = output.write(encoded[4:])
        if not cut:
            size += pocket.write_bytes(encoded[:4] + replaced)
        return size

    size = pocket.write_bytes(pack(">I", start) + new[start:start + width])
    exact = 0
    for i in range(10):
        size += toggle()
        exact += live.read_bytes() == (old if i % 2 else new)
    toggle(cut=True)
    toggle()
    return dict(control=control, exchange=size, exact=exact,
                restored_after_cut=live.read_bytes() == old)


with TemporaryDirectory() as folder:
    root = Path(folder)
    print(json.dumps(dict(local=compare(root, 128, 16), full=compare(root, 0, 4096))))
