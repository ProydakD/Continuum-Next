"""Транспорт поправки: тот же JSON, диагностические категории вместо тела ошибки."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from . import budget, reader
from .protocol import ROOT, encode, require
from .reader_access import http_failure


def project_key():
    from dotenv import dotenv_values

    path = ROOT / ".env"
    require(path.is_file() and not path.is_symlink() and path.resolve().parent == ROOT, "local .env required")
    key = dotenv_values(path, encoding="utf-8-sig", interpolate=False).get("OPENAI_API_KEY")
    require(key and key.isascii() and key.isprintable() and " " not in key, "missing or invalid project key")
    return key


def _decode(response, key):
    if response.status_code != 200:
        return http_failure(response)
    row = dict(status=200)
    try:
        result = response.json()
        usage = result.get("usage")
        for field in ("input_tokens", "output_tokens"):
            n = usage.get(field) if isinstance(usage, dict) else None
            if type(n) is int:
                row[field] = n
        if not reader._known_model(result["model"]):
            return dict(row, error="unexpected_model")
        row["model"] = result["model"]
        if result.get("status") != "completed":
            return dict(row, error="incomplete")
        parts = [p for item in result["output"] if item.get("type") == "message" for p in item["content"]]
        if len(parts) != 1 or parts[0]["type"] != "output_text":
            return dict(row, error="no_structured_output")
        answer = json.loads(parts[0]["text"])
        if not reader._safe(dict(answer=answer)) or key in encode(answer):
            return dict(row, error="unsafe_answer")
        row["answer"] = answer
        if not (0 < row.get("input_tokens", 0) <= budget.INPUT and 0 < row.get("output_tokens", 0) <= budget.OUTPUT):
            return dict(row, error="missing_or_excess_usage")
        return row
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return dict(row, error="invalid_response")


def _worker():
    import httpx

    body = json.load(sys.stdin)
    key = os.environ["OPENAI_API_KEY"]
    reader.preflight([dict(request=body)])
    try:
        response = httpx.post("https://api.openai.com/v1/responses", json=body,
                              headers={"Authorization": f"Bearer {key}"},
                              trust_env=False, timeout=60, follow_redirects=False)
        row = _decode(response, key)
    except httpx.HTTPError as error:
        row = dict(error=type(error).__name__)
    print(encode(row))


def measure(body, key):
    cmd = [sys.executable, "-B", "-X", "utf8", "-c",
           "from experiments.continuum3_v2.reader_transport import _worker; _worker()"]
    # Не передаём работнику другие настройки поставщика или пользовательские параметры Python.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "PYTHON"))}
    start = time.perf_counter_ns()
    try:
        response = subprocess.run(cmd, input=encode(body).encode(), cwd=ROOT, timeout=budget.SECONDS,
                                  env=dict(env, OPENAI_API_KEY=key), capture_output=True, check=True)
        row = json.loads(response.stdout)
    except subprocess.TimeoutExpired:
        row = dict(error="worker_timeout")
    except (OSError, ValueError, subprocess.SubprocessError):
        row = dict(error="worker_failure")
    return dict(row, ns=time.perf_counter_ns() - start)
