"""Единственное сетевое ребро нового пилота. Не вызывается локальным стендом."""
import json
import os
from pathlib import Path
import subprocess
import sys

from .codec import HERE, ROOT, digest, file_hash, load, require, save, wire

ENDPOINT = "https://api.openai.com/v1/responses"


def send(folder, approval, body):
    """Тело уже заморожено L. Нет фоновых повторов, общий таймаут на процесс."""
    from .l.cases import MODEL, OUTPUT
    require(body["model"] == MODEL and body["store"] is False and body["max_output_tokens"] == OUTPUT
            and set(body) == {"model", "service_tier", "store", "reasoning", "max_output_tokens",
                              "instructions", "input", "text"}, "unexpected request")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "PYTHON"))}
    ticket = dict(folder=str(Path(folder).resolve()), approval=approval, body=body)
    proc = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "experiments.continuum3_v3.transport"],
                          cwd=ROOT, env=env, input=wire(ticket).encode(), timeout=60, capture_output=True)
    require(proc.returncode == 0, "transport stopped, charge unknown")
    return json.loads(proc.stdout)


def _project_request(folder, approval, body):
    import httpx
    from dotenv import dotenv_values
    from .l import inspect
    from .l.response import ERRORS

    # Не принимаем другие произвольные задания в этом процессе. План L уже проверен
    # и зарезервирован единственной командой пилота; здесь дополнительный контроль тела.
    folder = Path(folder)
    plan, slots = inspect(folder)
    require(plan["salt"] == PILOT_SALT and digest(plan) == approval, "unapproved plan")
    require(load(folder / "intent.json") == intent(approval), "transport drift")
    slot, = [s for s in slots if wire(s["request"]) == wire(body)]
    index = slot["index"]
    path_prefix = folder / "external" / f"slot-{index:02}"
    reserve = load(path_prefix.with_suffix(".reserve"))
    require(reserve["mode"] == "external" and reserve["plan"] == approval
            and reserve["slot"] == digest(slot) and reserve["index"] == index
            and not path_prefix.with_suffix(".receipt").exists(), "no current reservation")
    path = ROOT / ".env"
    require(path.is_file() and not path.is_symlink() and path.resolve().parent == ROOT, "local .env required")
    key = dotenv_values(path, encoding="utf-8-sig", interpolate=False).get("OPENAI_API_KEY")
    require(key and key.isascii() and key.isprintable() and " " not in key, "invalid project key")
    encoded = wire(body).encode()
    require(key.encode() not in encoded, "unsafe request")
    save(folder / "attempts" / f"{index:02}.json", {"slot": digest(slot), "reservation": digest(reserve)})
    response = httpx.post(ENDPOINT, content=encoded, follow_redirects=False, trust_env=False,
                          timeout=50, headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    if response.status_code != 200:
        try:
            error = response.json().get("error") or {}
        except (ValueError, AttributeError):
            error = {}
        return {"http_status": response.status_code, "error": {
            name: value for name, value in error.items()
            if name in ("code", "type") and isinstance(value, str) and value in ERRORS}}
    require(key.encode() not in response.content, "unsafe response")
    return response.json()


PILOT_SALT = "matched-refunds-v3-20261222-r1"


def intent(pin):
    return dict(plan=pin, endpoint=ENDPOINT, attempts_per_slot=1,
                files={k: file_hash(HERE / k) for k in ("transport.py", "pilot.py", "uncertainty.py")},
                series="new pilot only; no resubmission or old slots",
                authorization="explicit instruction in current task; no further budget approval requested",
                comparison="12 project pairs; mean across two states; percentile bootstrap 10000 seed 31020261222",
                decision="fewer accepted errors; grounded solutions loss <= 0.02 and no stale acceptance")


if __name__ == "__main__":
    try:
        answer = _project_request(**json.load(sys.stdin))
        print(wire(answer))
    except Exception:
        raise SystemExit(1) from None
