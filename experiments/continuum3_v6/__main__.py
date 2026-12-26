"""Воспроизведение открытой части Transfer6; запись только в новый каталог."""
import argparse
from datetime import datetime, UTC
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "artifacts/continuum3-v6"
WHEEL = ROOT / "artifacts/cn-273/accepted/wheel/continuum_next-2.7.3-py3-none-any.whl"
PILOTS = ("worlds", "oracle", "corpus", "stats", "sql", "memory", "transport", "provenance",
          "migrations", "js_judge", "sessions", "retrieval", "adviser", "journey", "performance")
SERIES = ("I", "II", "III", "IV", "V", "VI")


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, record):
    path.write_bytes((json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())


def check_files(base, files):
    if not files:
        raise ValueError(f"Нет файлов в манифесте: {base}")
    for name, digest in files.items():
        path = (base / name).resolve()
        if not path.is_relative_to(base.resolve()) or sha(path) != digest:
            raise ValueError(f"Изменён вход: {name}")
    return len(files)


def validate(kit):
    registration = read(ART / "registration.json")
    if registration["protocol"] != "continuum.transfer/6" or registration["owner_hold"] is not True:
        raise ValueError("Регистрация не поддерживается")
    if registration["budget_usd"] != 10 or registration["wheel_sha256"] != sha(WHEEL):
        raise ValueError("Другая сборка или бюджет")
    return dict(registration_sha256=sha(ART / "registration.json"),
                inputs=check_files(ROOT, registration["files"]), kit=check_files(kit, registration["kit"]))


def decision(registration_hash):
    record = read(ART / "roles/prereg_review/decision.json")
    if record["registration_sha256"] != registration_hash or set(record["series"]) != set(SERIES):
        raise ValueError("Решение принято по другому срезу")
    for key in SERIES:
        if record["series"][key]["admit"] is not False:
            raise ValueError(f"{key}: требуется отдельный запуск координатора с запечатанными входами")
    return record["series"]


def command(label, args, folder):
    cmd = [sys.executable, "-B", "-X", "utf8", *args]
    print(label, flush=True)
    started = datetime.now(UTC)
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "LANG", "HOME",
                            "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PATHEXT"}}
    env.update(PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1", PIP_NO_INDEX="1")
    proc = subprocess.run(cmd, capture_output=True, cwd=ROOT, env=env)
    for name in ("stdout", "stderr"):
        (folder / f"{label}.{name}").write_bytes(getattr(proc, name))
    save(folder / f"{label}.json", dict(utc=started.isoformat(), argv=cmd, exit=proc.returncode,
                                       end=datetime.now(UTC).isoformat()))
    return proc.returncode


def pilot(roles, out, kit):
    failures = []
    for role in roles:
        spec = ART / "roles" / role / "commands.json"
        commands = read(spec)
        if not commands:
            raise ValueError(f"{role}: нет команды")
        for i, template in enumerate(commands):
            args = [arg.format(out=out / role, kit=kit, wheel=WHEEL, root=ROOT) for arg in template]
            module = (len(args) > 1 and args[0] == "-m" and
                      (args[1] == "unittest" or args[1].startswith("experiments.continuum3_v6.")
                       or args[1] in {"tests_transfer6.test_retrieval_iv", "tests_transfer6.test_retrieval_inputs"}))
            panel = len(args) > 2 and args[:2] == ["-I", "-S"] and Path(args[2]).resolve() == kit / "tools/panel.py"
            if not module and not panel:
                raise ValueError(f"{role}: expected a registered experiment or panel")
            status = command(f"{role}-{i + 1}", args, out)
            if status:
                failures.append([role, i + 1, status])
                break
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("validate", "pilot", "freeze", "run", "replay", "report"))
    parser.add_argument("--offline", action="store_true", required=True)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--ready", action="store_true")
    parser.add_argument("--role", choices=PILOTS, action="append")
    parser.add_argument("--kit", type=Path, default=ROOT / ".work/CN273-T6")
    parser.add_argument("--out", type=Path, help="Новый каталог. По умолчанию временная директория.")
    args = parser.parse_args()
    kit = args.kit.resolve()
    out = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix="transfer6-"))
    if args.out:
        out.mkdir(parents=True)
    log = dict(protocol="continuum.transfer/6", action=args.action, utc=datetime.now(UTC).isoformat(),
               owner_hold=True, external_requests=0, output=str(out), exit=0)
    try:
        log.update(validate(kit))
        if args.action == "validate":
            log["exit"] = command("kit", ["-I", "-S", str(kit / "verify_bundle.py")], out)
        elif args.action == "pilot":
            if bool(args.role) == args.all:
                parser.error("Нужен --all или --role")
            log["failures"] = pilot(args.role or PILOTS, out, kit)
            log["exit"] = int(bool(log["failures"]))
        elif args.action == "freeze":
            if not args.all:
                parser.error("Нужен --all")
            # Не заменять регистрацию после раскрытия. Экспортируется её точная копия.
            (out / "registration.json").write_bytes((ART / "registration.json").read_bytes())
            log["snapshot_files"] = check_files(ART, read(ART / "snapshot.json")["files"])
            (out / "snapshot.json").write_bytes((ART / "snapshot.json").read_bytes())
        elif args.action == "run":
            if not args.ready:
                parser.error("Нужен --ready")
            log["series"] = decision(log["registration_sha256"])
            log["eligible_final"] = []
        elif args.action == "replay":
            log["snapshot_files"] = check_files(ART, read(ART / "snapshot.json")["files"])
            log["exit"] = command("replay", [str(ART / "roles/replay/replay.py"), "--out",
                                             str(out / "recount")], out)
        elif args.action == "report":
            log["series"] = decision(log["registration_sha256"])
            log["metrics"] = read(ART / "analysis/analysis.json")["metrics"]
            print((ART / "README.md").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError) as error:
        log.update(exit=2, error=str(error))
    save(out / "status.json", log)
    print(json.dumps(log, ensure_ascii=False))
    return log["exit"]


if __name__ == "__main__":
    sys.exit(main())
