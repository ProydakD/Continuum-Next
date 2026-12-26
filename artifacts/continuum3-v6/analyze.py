"""Комбинация только полных контрастов открытого check. Не заменяет независимый пересчёт."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PANELS = ("provenance", "performance", "migrations", "retrieval")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kit", type=Path, default=ROOT / ".work/CN273-T6")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    args_ = ["-m", "experiments.continuum3_v6.stats", "--out", out / "stats", "--families",
             HERE / "roles/stats/families.jsonl"]
    roster, rows = {}, []
    for role in PANELS:
        path = HERE / "roles" / role
        members, values = path / "roster.json", path / "rows.jsonl"
        table = json.loads(members.read_bytes())
        if set(table) & set(roster) or not table:
            raise ValueError(f"{role}: повтор или пустая серия")
        args_ += ["--roster", members, "--rows", values]
        roster.update(table)
        rows.extend(json.loads(row) for row in values.read_bytes().splitlines())
    if set(roster) != {"I", "II", "III", "V"}:
        raise ValueError("Неполная группа автономных серий")
    (out / "roster.json").write_bytes((json.dumps(roster, sort_keys=True) + "\n").encode())
    (out / "rows.jsonl").write_bytes(b"".join((json.dumps(row, sort_keys=True) + "\n").encode() for row in rows))
    panel = ["-I", "-S", args.kit.resolve() / "tools/panel.py", "--roster", out / "roster.json",
             "--rows", out / "rows.jsonl"]
    for name, options in (("stats", args_), ("panel", panel)):
        cmd = [sys.executable, "-B", "-X", "utf8", *map(str, options)]
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True)
        for channel in ("stdout", "stderr"):
            (out / f"{name}.{channel}").write_bytes(getattr(proc, channel))
        (out / f"{name}.json").write_bytes((json.dumps(dict(command=cmd, exit=proc.returncode)) + "\n").encode())
        proc.check_returncode()
    for name in ("analysis.json", "power.json"):
        content = (out / "stats" / name).read_bytes()
        (out / name).write_bytes(content)
        print(name, sha256(content).hexdigest())
    metrics = json.loads((out / "analysis.json").read_bytes())["metrics"]
    for key, m in metrics.items():
        print(key, m["projects"], m["effect"], m["interval"])


if __name__ == "__main__":
    main()
