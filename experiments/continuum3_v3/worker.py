"""Отдельный процесс для публичного пакета. В каталоге нет эталона и генератора."""
import importlib
import json
from pathlib import Path
import sys
import time
import tracemalloc


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def serve():
    sys.path.insert(0, str(Path(__file__).parent))
    import public
    import policies
    tracemalloc.start()
    for line in sys.stdin:
        request = json.loads(line)
        method, args = request["method"], request["args"]
        before = wire(args)
        counts = {"inferences": 0, "evaluations": 0}

        def profile(frame, event, arg):
            if event == "call":
                if frame.f_code is public.candidates.__code__:
                    counts["inferences"] += 1
                elif frame.f_code is public.evaluate.__code__:
                    counts["evaluations"] += 1

        # Авторы — модули без состояния. Новый экземпляр на любой вызов, без накопления.
        plugin = request["policy"] == "plugin"
        if plugin:
            sys.modules.pop("solution", None)
            fn = getattr(importlib.import_module("solution"), method)
        else:
            fn = getattr(policies, method)
        tracemalloc.reset_peak()
        used = tracemalloc.get_traced_memory()[0]
        start = time.perf_counter_ns()
        sys.setprofile(profile)
        try:
            if plugin:
                answer = fn(**args, enabled=request["enabled"])
            elif method == "choose":
                answer = fn(request["policy"], **args, draw=request["draw"])
            else:
                answer = fn(request["policy"], **args)
        finally:
            sys.setprofile(None)
        ns = time.perf_counter_ns() - start
        peak = tracemalloc.get_traced_memory()[1] - used
        size = len(wire(answer).encode())
        if before != wire(args) or ns > 2_000_000_000 or peak > 8_388_608 or size > 8192:
            raise ValueError("participant limits")
        print(wire(dict(answer=answer, ns=ns, allocated_bytes=peak, output_bytes=size,
                        input_bytes=len(before.encode()), **counts)), flush=True)


if __name__ == "__main__":
    serve()
