"""Разовая проверка метаданных читателя после слота 00. Без генерации и повторов."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import time

from . import budget, reader
from .protocol import ROOT, digest, encode, fingerprint, load, require, save

FOLDER = ROOT / "artifacts/continuum3-v2/reader"
ORIGINAL = "4127e77900124dec0734776ca5bdb214bb4231e8474bdd526408e683009a0c0b"
CLOSED = "2f442ea3d58ca219fc381e7fa28e8d52531238c4f42ed6b366031937aa4d66f1"
MODEL_URL = "https://api.openai.com/v1/models/" + budget.MODEL
# Только публичные категории; не возвращаем текст исключения, тело ошибки, заголовки или ID.
ERRORS = {
    "invalid_request_error", "invalid_api_key", "invalid_json_schema", "model_not_found",
    "unsupported_country_region_territory", "unsupported_parameter", "unsupported_value",
    "permission_denied", "insufficient_permissions", "insufficient_quota", "authentication_error",
    "rate_limit_exceeded", "rate_limit_error", "server_error", "credit_balance_exhausted",
    "organization_spend_limit_exceeded", "organization_usage_limit_exceeded",
    "project_spend_limit_exceeded", "api_key_spend_limit_exceeded", "access_terminated",
}


def http_failure(response):
    result = dict(error="http", status=response.status_code)
    try:
        error = response.json().get("error")
        for field in ("code", "type"):
            if isinstance(error.get(field), str) and error[field] in ERRORS:
                result[field] = error[field]
    except (ValueError, AttributeError, RecursionError):
        pass
    return result


def metadata():
    import httpx

    try:
        response = httpx.get(MODEL_URL, headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
                             timeout=15, trust_env=False, follow_redirects=False)
        if response.status_code != 200:
            return http_failure(response)
        obj = response.json()
        if obj.get("object") != "model" or obj.get("id") != budget.MODEL:
            return dict(error="unexpected_metadata", status=200)
        return dict(model=budget.MODEL, status=200)
    except httpx.HTTPError as error:
        return dict(error=type(error).__name__)
    except (ValueError, AttributeError, RecursionError):
        return dict(error="invalid_response")


def original():
    plan, slots = reader.inspect(FOLDER)
    require(digest(plan) == ORIGINAL, "wrong reader plan")
    live = FOLDER / "live"
    require(digest(fingerprint(live.iterdir())) == CLOSED, "original journal drift")
    require(len(slots) == 36 and slots[0]["arm"] == "changed", "wrong schedule")
    return plan, slots


def access_plan():
    _, slots = original()
    return dict(parent=ORIGINAL, closed=CLOSED, method="GET", url=MODEL_URL, requests=1,
                generations=0, remaining=digest(slots[1:]), httpx=reader.HTTPX,
                code=fingerprint([Path(__file__)]))


def check(command, approval=None):
    plan = access_plan()
    pin = digest(plan)
    if command == "plan":
        return dict(plan=plan, digest=pin)
    directory = FOLDER / "continuation"
    reserve, path = directory / "access.reserve", directory / "access.json"
    if command == "probe":
        require(approval == pin, "access plan approval required")
        require(bool(os.getenv("OPENAI_API_KEY")), "missing API key")
        reader.preflight(original()[1])
        require(time.time() + 75 <= load(FOLDER / "live/start.json")["start"] + reader.WALL, "expired")
        directory.mkdir(exist_ok=False)
        save(reserve, dict(plan=plan, started=time.time()))
        start = time.perf_counter_ns()
        result = metadata()
        row = dict(reserve=digest(load(reserve)), result=result, ns=time.perf_counter_ns() - start)
        save(path, dict(**row, checksum=digest(row)))
    booking = load(reserve)
    row = load(path)
    checksum = row.pop("checksum")
    require(booking["plan"] == plan and row["reserve"] == digest(booking) and digest(row) == checksum,
            "metadata journal drift")
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "probe", "audit"])
    parser.add_argument("--approve")
    args = parser.parse_args()
    receipt = check(args.command, args.approve)
    print(encode(receipt))
    if args.command == "probe" and "error" in receipt["result"]:
        raise SystemExit(1)
