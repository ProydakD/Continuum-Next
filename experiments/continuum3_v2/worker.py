"""Чистый процесс участника. Получает только видимые аргументы JSON, без пути к стенду."""
import importlib
import json
from pathlib import Path
import sys
import time
import tracemalloc


def pack(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def serve():
    sys.path.insert(0, str(Path(__file__).parent))
    import public

    author = None
    tracemalloc.start()
    for line in sys.stdin:
        request = json.loads(line)
        limits, method, args = request["limits"], request["method"], request["args"]
        before = pack(args)
        counts = dict(lines=0, inferences=0, evaluations=0)

        def trace(frame, event, arg):
            code = frame.f_code
            if event == "call":
                if frame.f_globals.get("__name__") not in {"public", "solution"}:
                    return None
                if code is public.candidates.__code__:
                    counts["inferences"] += 1
                elif code is public.evaluate.__code__:
                    counts["evaluations"] += 1
            if event == "line":
                counts["lines"] += 1
                if counts["lines"] > limits["max_lines"]:
                    raise ValueError("line budget")
            return trace

        if request["reset"]:
            sys.modules.pop("solution", None)
            cls = importlib.import_module("solution").Mechanism if request["plugin"] else public.Mechanism
            author = None
        tracemalloc.reset_peak()
        used = tracemalloc.get_traced_memory()[0]
        start = time.perf_counter_ns()
        sys.settrace(trace)
        try:
            if author is None:
                author = cls(enabled=request["enabled"])
            answer = getattr(author, method)(**args)
        finally:
            sys.settrace(None)
        ns = time.perf_counter_ns() - start
        peak = tracemalloc.get_traced_memory()[1] - used
        if before != pack(args):
            raise ValueError("changed input")
        if peak > limits["max_allocated_bytes"] or ns > limits["max_seconds"] * 10**9:
            raise ValueError("resource budget")
        size = len(pack(answer).encode())
        if size > limits["max_reply_bytes"]:
            raise ValueError("oversized answer")
        if method == "read" and args["budget"] is not None and counts["inferences"] > args["budget"]:
            raise ValueError("inference budget")
        print(pack(dict(answer=answer, ns=ns, allocated_bytes=peak, output_bytes=size,
                        input_bytes=len(before.encode()), **counts)), flush=True)


if __name__ == "__main__":
    serve()
