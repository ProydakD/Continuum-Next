"""Наблюдаемый MCP stdio. При прямом запуске оборачивает штатную CLI для подсчёта SQL."""

from contextlib import contextmanager
import json
import mmap
import os
from pathlib import Path
from queue import Empty, Queue
import runpy
import sqlite3
import struct
import subprocess
import sys
from threading import Thread
from time import perf_counter

from fixtures import CAP, raw

TIMEOUT = 45
MAX_CALLS = 256
COUNT = struct.Struct("=Q")


def serve():
    import continuum_next

    counter, repo = sys.argv[1:3]
    assert Path(continuum_next.__file__).resolve().parent == Path(repo) / "continuum_next"
    del sys.argv[1:3]
    original = sqlite3.connect
    with open(counter, "r+b") as output, mmap.mmap(output.fileno(), COUNT.size) as shared:
        def count(_statement):
            COUNT.pack_into(shared, 0, COUNT.unpack_from(shared)[0] + 1)

        def connect(*args, **kwargs):
            db = original(*args, **kwargs)
            db.set_trace_callback(count)
            return db

        sqlite3.connect = connect
        try:
            runpy.run_module("continuum_next", run_name="__main__")
        finally:
            sqlite3.connect = original


class Rejected(Exception):
    """Диагностика, возвращённая сервером для запроса."""


class Session:
    def __init__(self, process, counter):
        self.counter = counter
        self.process = process
        self.lines = Queue()
        self.calls = []
        self.sequence = 1000000
        self.schemas = {}
        Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(b"")

    def start(self):
        intro = dict(protocolVersion="2025-11-25", capabilities={}, clientInfo=dict(name="r2", version="1"))
        init = self.request("initialize", intro)
        self.request("notifications/initialized", {}, notify=True)
        args = {}
        while True:
            batch = self.request("tools/list", args)
            for tool in batch["tools"]:
                self.schemas[tool["name"].removeprefix("continuum_")] = tool["inputSchema"]["properties"]
            if not batch.get("nextCursor"):
                return init
            args = dict(cursor=batch["nextCursor"])

    def request(self, method, params, notify=False):
        if len(self.calls) >= MAX_CALLS:
            raise ValueError("call limit reached")
        self.sequence += 1
        data = dict(jsonrpc="2.0", method=method, params=params)
        if not notify:
            data["id"] = self.sequence
        payload = raw(data) + b"\n"
        row = dict(name=params.get("name", method), request=payload.decode(), request_bytes=len(payload))
        self.calls.append(row)
        before = COUNT.unpack_from(self.counter)[0]
        start = perf_counter()
        self.process.stdin.write(payload)
        self.process.stdin.flush()
        try:
            line = b"" if notify else self.lines.get(timeout=TIMEOUT)
        except Empty as exc:
            self.process.kill()
            raise TimeoutError(f"{TIMEOUT}s, {row['name']}") from exc
        finally:
            row.update(elapsed_ms=round((perf_counter() - start) * 1000, 3),
                       sql=COUNT.unpack_from(self.counter)[0] - before)
        row.update(response=line.decode(), response_bytes=len(line))
        if notify:
            return
        if not line:
            raise RuntimeError("MCP exited before replying")
        rpc = json.loads(line)
        if rpc["jsonrpc"] != "2.0" or rpc["id"] != self.sequence:
            raise RuntimeError("unexpected JSON-RPC response")
        result = rpc.get("result", {})
        if "error" in rpc or result.get("isError"):
            row["error"] = str(rpc.get("error", result.get("content")))[:1200]
            raise Rejected(row["error"])
        return result

    def call(self, tool, args):
        result = self.request("tools/call", dict(name="continuum_" + tool, arguments=args))
        body = result["structuredContent"]
        size = len(raw(body))
        budget = args.get("max_bytes", CAP)
        self.calls[-1].update(canonical_bytes=size, budget=budget)
        if size > min(CAP, budget):
            raise ValueError("overflow")
        return body


@contextmanager
def session(repo, cwd, profile, logs):
    counter = logs / "statements.bin"
    counter.write_bytes(COUNT.pack(0))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CONTINUUM_", "PYTHON"))}
    env.update(PYTHONPATH=str(repo), PYTHONUTF8="1", PYTHONHASHSEED="0")
    cmd = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), str(counter), str(repo),
           "--auto", "--home", str(profile), "serve"]
    with counter.open("r+b") as counts, mmap.mmap(counts.fileno(), COUNT.size) as shared, \
            (logs / "stderr.log").open("wb") as errors, \
            subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=errors, env=env) as process:
        client = Session(process, shared)
        try:
            yield client
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
            if process.returncode:
                raise RuntimeError(f"MCP exited with code {process.returncode}, see {logs / 'stderr.log'}")


if __name__ == "__main__":
    serve()
