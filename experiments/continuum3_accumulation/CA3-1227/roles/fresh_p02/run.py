"""Запуск зарегистрированной авторской матрицы. Требует отдельного окна Docker."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fresh


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def execute(version):
    if (fresh.HERE / "CURRENT").read_text("ascii").strip() != version:
        raise RuntimeError("Not the active registration")
    reg = fresh._registration()
    if reg["runner"] != fresh.digest(Path(__file__).read_bytes()):
        raise RuntimeError("Runner has changed")
    ledger = fresh.HERE / "runs"
    ledger.mkdir(exist_ok=True)
    traces = fresh.PRIVATE / "runs" / version
    traces.mkdir(parents=True, exist_ok=False)
    previous = version
    errors = 0
    count = 0
    with (ledger / (version + ".jsonl")).open("xb") as file:
        for trial in range(1, reg["trials"] + 1):
            for spec in reg["rows"]:
                card = spec
                if card["slot"] not in reg["scope"]:
                    continue
                key = card["key"]
                for variant in ["baseline", *fresh.VARIANTS]:
                    count += 1
                    edits = {} if variant == "baseline" else fresh.reference(key, variant)
                    edit_id = fresh.digest(fresh.encode({k: v.decode() for k, v in edits.items()}))
                    if edit_id != spec["variants"][variant]["edits"]:
                        raise RuntimeError("Unexpected edit bytes")
                    entry = dict(registration=version, previous=previous, number=count, trial=trial,
                                 slot=card["slot"], key=key, judge=card["judge"], variant=variant,
                                 edits=edit_id, started=stamp())
                    trace = traces / f"{count:03}.jsonl"
                    with trace.open("xb") as private:
                        private.write(fresh.encode(entry))
                        private.flush()
                        try:
                            result, raw = fresh._assess(key, edits)
                        except Exception as exc:
                            entry.update(finished=stamp(), status="infrastructure",
                                         detail=fresh.digest(str(exc).encode("utf-8", "replace")))
                            private.write(fresh.encode(entry))
                            file.write(fresh.encode(entry))
                            file.flush()
                            os.fsync(file.fileno())
                            raise
                        private.write(fresh.encode({"result": result, "raw": raw}))
                    # Publish only the fixed-vocabulary channel, never process logs.
                    outcomes = fresh._outcomes(raw)
                    expected = reg["expected"][variant]
                    matches = (outcomes == [expected] * 3 and raw["ok"] == (expected == "ok")
                               and result["success"] == int(expected == "ok"))
                    entry.update(finished=stamp(), status="match" if matches else "deviation",
                                 raw=raw if outcomes else None, verdict=result, trace=fresh.digest(trace.read_bytes()))
                    chunk = fresh.encode(entry)
                    file.write(chunk)
                    file.flush()
                    os.fsync(file.fileno())
                    previous = fresh.digest(chunk)
                    errors += not matches
                    print(trial, card["slot"], variant, entry["status"], flush=True)
    print(f"checks={count} deviations={errors} head={previous}")
    return int(bool(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--registration", required=True)
    sys.exit(execute(parser.parse_args().registration))
