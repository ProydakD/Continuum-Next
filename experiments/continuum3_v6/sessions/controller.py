"""Права на инструментальные операции и фиксация первой явной сдачи."""

import json
from pathlib import Path
import subprocess
import sys
import time

from ..transport import digest, encode
from .projection import require


class Controller:
    def __init__(self, tree: dict, test):
        self.tree = tree
        self.test = test
        self.patch = {}
        self.submission = None
        self.proof = None
        self.refusal = False

    def execute(self, action):
        require(self.submission is None and not self.refusal, "attempt already sealed")
        tool = action["tool"]
        if tool == "search":
            term = action["text"].casefold()
            require(bool(term), "empty search")
            counts = {p: text.casefold().count(term) for p, text in (self.tree | self.patch).items()}
            hits = [p for p, count in counts.items() if count]
            return sorted(hits, key=lambda p: (not p.endswith(".js"), -counts[p], p))
        if tool in ("edit", "read"):
            path = action["path"]
            require(path in self.tree, "outside snapshot")
            if tool == "read":
                return self.patch.get(path, self.tree[path])
            require(path.endswith(".js") and isinstance(action["text"], str), "outside edit rights")
            self.patch[path] = action["text"]
            self.proof = None
            return digest(self.patch)
        if tool == "test":
            ok = self.test(self.patch.copy())
            self.proof = digest(self.patch) if ok else None
            return ok
        if tool == "submit":
            self.submission = self.patch.copy()
            return digest(self.submission)
        require(tool == "refuse", "tool unavailable")
        self.refusal = True
        return True

    def result(self):
        submitted = self.submission is not None
        patch = self.submission if submitted else {}
        return dict(status="submitted" if submitted else "no_submission",
                    patch=patch, patch_sha256=digest(patch))


def trial(view: dict, tree: dict, test, demo: bool, replay=None) -> dict:
    controller = Controller(tree, test)
    trace, responses = [], []
    body = encode(view)
    prior = digest(view)

    def perform(action):
        nonlocal prior
        start = time.perf_counter_ns()
        answer = controller.execute(action)
        duration = time.perf_counter_ns() - start
        # В опубликованной трассе нет копий текста исходников или вырезок из него.
        trace.append(dict(step=len(trace) + 1, visible_sha256=prior, action=action["tool"],
                          action_sha256=digest(action), result_sha256=digest(answer),
                          cost_ns=duration, violations=[]))
        prior = digest([prior, action, answer])
        responses.append(action)
        return answer

    if replay is not None:
        for response in replay:
            perform(response)
        pid = None
    else:
        script = Path(__file__).with_name("reader.py")
        with subprocess.Popen([sys.executable, "-I", "-S", "-B", "-X", "utf8", str(script)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as reader:
            try:
                line = encode({"view": view, "demo": demo})
                while True:
                    reader.stdin.write(line + b"\n")
                    reader.stdin.flush()
                    action = json.loads(reader.stdout.readline())
                    if action.get("done"):
                        pid = action["pid"]
                        break
                    line = encode(perform(action))
                require(reader.wait(timeout=10) == 0, "offline reader failed")
            finally:
                if reader.poll() is None:
                    reader.kill()

    result = controller.result()
    return dict(result=result, visible_sha256=digest(view), visible_bytes=len(body),
                pid=pid, trace=trace, responses=responses, refused=controller.refusal,
                proof=controller.proof is not None and controller.proof == result["patch_sha256"])


def behavior(trial_result):
    return [(e["action_sha256"], e["result_sha256"]) for e in trial_result["trace"]]
