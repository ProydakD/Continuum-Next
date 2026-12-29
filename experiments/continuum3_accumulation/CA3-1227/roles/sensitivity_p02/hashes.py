"""Опись переносимой части. Закрытое содержимое связано отдельными регистрациями."""
from hashlib import sha256
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent


def inventory():
    out=[]
    for path in sorted(ROOT.iterdir()):
        if path.name=="SHA256SUMS":
            continue
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Unexpected directory/link {path.name}")
        raw=path.read_bytes()
        if path.suffix not in (".py",".md",".json",".jsonl"):
            raise ValueError(f"Unexpected extension {path.name}")
        if (not raw.endswith(b"\n") or b"\r" in raw or raw.startswith(b"\xef\xbb\xbf")
            or "\0" in raw.decode("utf8")):
            raise ValueError(f"Bad text format {path.name}")
        if path.suffix==".py":
            compile(raw,str(path),"exec")
        out.append(f"{sha256(raw).hexdigest()}  {path.name}\n")
    return "".join(out).encode()


if __name__=="__main__":
    sums=ROOT/"SHA256SUMS"
    expected=inventory()
    if sys.argv[1:]==["--create"]:
        with sums.open("xb") as f:
            f.write(expected)
    if sums.read_bytes()!=expected:
        raise ValueError("File set or digest mismatch")
    print("verified",len(expected.splitlines()),"files; SHA256SUMS",sha256(expected).hexdigest())
