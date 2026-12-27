"""Детерминированная локальная сборка (только новый путь). Дата внешнего контейнера нормирована."""
from argparse import ArgumentParser
from pathlib import Path
import re
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

sys.dont_write_bytecode = True
from verify import LIST, ROOT, digest, inventory, manifest

UNEXPECTED = re.compile(
    rb"\bsk-[a-zA-Z0-9_\-]{16,}|\bbearer [a-z0-9_\-\.]{12,}|[A-Z]:[\\/]+users[\\/]+[^\\/\s<>]{2,}|"
    rb"(?:api[_-]?key|password)\s*[=:]\s*['" + b'"' + rb"]?[a-z0-9_\-.]{20,}|"
    rb"\b(?:proj_|resp_|org-)[a-z0-9_\-]{18,}", re.I)
INNER = {"registration/anchors/before-run.zip","audit/technical/trace.zip"}


def screen(name, data):
    if UNEXPECTED.search(data):
        raise ValueError(f"Check private data before packaging: {name}")


def pack(output, seal=False):
    output = output.resolve()
    sidecar = output.with_name(output.name+".sha256")
    if output.is_relative_to(ROOT) or output.exists() or sidecar.exists() or output.suffix!=".zip":
        raise ValueError("Choose a new ZIP path outside the laboratory")
    entries = inventory()
    for name in entries:
        path = ROOT/name
        if name in INNER:
            with ZipFile(path) as nested:
                for component in nested.namelist():
                    if component.endswith(".zip") or Path(component).name.startswith(".env"):
                        raise ValueError(f"Unexpected component: {component}")
                    screen(component,nested.read(component))
        elif name.endswith(".zip"):
            raise ValueError(name)
        else:
            screen(name,path.read_bytes())
    checks = manifest(entries)
    if LIST.exists() and LIST.read_bytes()!=checks:
        raise ValueError("Existing manifest differs; do not overwrite")
    if seal and not LIST.exists():
        with LIST.open("xb") as file:
            file.write(checks)
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output,"x") as archive:
        for name in sorted([*entries, LIST.name]):
            data = checks if name==LIST.name else (ROOT/name).read_bytes()
            info = ZipInfo(name, date_time=(1980,1,1,0,0,0))
            info.create_system=3
            info.external_attr=0o100644 << 16
            archive.writestr(info,data,compress_type=ZIP_DEFLATED,compresslevel=7)
    with ZipFile(output) as archive:
        if archive.testzip() is not None or len(archive.namelist())!=len(entries)+1:
            raise ValueError("Incomplete ZIP")
    result = f"{digest(output)}  {output.name}\n"
    with sidecar.open("xb") as file:
        file.write(result.encode())
    print(len(entries),"hashed files + SHA256SUMS;",output.stat().st_size,"bytes")
    print(result,end="")


if __name__=="__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--seal",action="store_true",help="also create SHA256SUMS in the source directory once")
    args = cli.parse_args()
    pack(args.archive,args.seal)
