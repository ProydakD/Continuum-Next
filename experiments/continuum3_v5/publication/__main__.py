"""Офлайн-проверка Transfer5. Никогда не обращается к провайдерам и рабочим профилям."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import lzma

from . import audit, roster, routes


def detailed_checks(data):
    from .details import calculate

    results = {}
    for study in ("I", "II", "III", "IV", "V"):
        raw = calculate(data, study)
        expected = audit.read(data / "tables/descriptive" / (study + ".json"))
        audit.require(audit.same(raw, expected), f"secondary estimate mismatch: {study}")
        results[study] = "ok"
    return results


def validate_streams(data):
    manifest = audit.read(data / "runs/II/events.json")
    h = sha256()
    total = 0
    for name, info in sorted(manifest["parts"].items()):
        path = data / "runs/II" / name
        audit.require(path.resolve().is_relative_to((data / "runs/II").resolve()),
                      "unexpected evidence path")
        n = 0
        with lzma.open(path, "rb") as stream:
            while chunk := stream.read(1024 * 1024):
                h.update(chunk)
                n += chunk.count(b"\n")
        audit.require(n == info["rows"], f"row count mismatch: {name}")
        total += n
    sealed = audit.read(data / "assignments/locks/II-outcomes.json")
    audit.require(h.hexdigest() == manifest["sha256"] == sealed["artifacts"]["events.jsonl"],
                  "changed evidence log")
    route_hashes = {}
    with TemporaryDirectory() as tmp:
        for folder in ("checks", "runs"):
            path = data / folder / "IV"
            dest = Path(tmp) / (folder + ".zip")
            routes.convert(path / "compact.zip", path / "runs.sha256.json", dest, expand=True)
            route_hashes[folder] = audit.sha(dest)
    # ZIP-обёртка может различаться между версиями zlib, обязательны хеши всех строк.
    return dict(II_rows=total, III_assignments=roster.verify(data / "assignments/III"),
                IV_restored_zip_hashes=route_hashes)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify", "recount", "deep"), nargs="?", default="verify")
    parser.add_argument("--data", type=Path, default=Path("artifacts/continuum3-v5"))
    parser.add_argument("--original-prereg", type=Path,
                        help="Дополнительно сверить с локальной закрытой prereg.json без печати её полей")
    args = parser.parse_args()
    base = args.data.resolve()
    result = {"files": audit.verify_data(base)}
    sealed = audit.preregistration(base, args.original_prereg)
    result["protocol"] = sealed["protocol"]
    for study in ("III", "VI"):
        bound = audit.read(base / "assignments/locks" / (study + "-assignments.json"))
        result[study] = dict(planned=bound["prepared"] if study == "III" else bound["assignments"],
                             live_at_lock=bound.get("sent", bound.get("sent_at_lock")))
    if args.command in ("recount", "deep"):
        result["usage"] = audit.accounting(base, sealed)
        result["final"] = audit.panels(base, sealed)
    if (base / "continuation/VI").is_dir():
        from .vi_final import verify, verify_activity
        if args.command == "verify":
            result["VI"]["continuation"] = verify_activity(base)
        else:
            from .vi_trace import crosscheck
            extra = verify(base)
            result["VI"]["continuation"] = extra["activity"]
            result["VI"]["usage_added"] = extra["usage"]["VI_final"]
            result["VI"]["estimates"] = extra["estimates"]
            result["VI"]["trace_differences"] = crosscheck(base)
            if extra["activity"]["complete"]:
                result["final"]["VI"] = extra["estimates"]["primary"]
            result["usage_at_first_pause"] = result["usage"]
            result["usage"] = extra["usage"]["cumulative"]
    if args.command == "deep":
        result["round_trip"] = validate_streams(base)
        result["supplement"] = detailed_checks(base)
    print(json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False))


if __name__ == "__main__":
    main()
