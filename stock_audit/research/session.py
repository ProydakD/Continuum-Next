"""Локальная квитанция чтения и сдачи. Не исполняет содержимое входных файлов."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import time


def save(name, value):
    with Path(name).open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, sort_keys=True)
        out.write("\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["begin"]:
        packet = Path("memory.txt").read_bytes()
        save("began.json", {"time_ns": time.time_ns(), "memory": sha256(packet).hexdigest()})
        print(packet.decode())
    elif sys.argv[1:] == ["submit"]:
        start = json.loads(Path("began.json").read_bytes())
        files = {name: sha256(Path(name).read_bytes()).hexdigest()
                 for name in ("policy.py", "test_policy.py", "decision.json")}
        json.loads(Path("decision.json").read_bytes())
        end = time.time_ns()
        save("submitted.json", {"time_ns": end, "files": files})
        print("submitted", round((end - start["time_ns"]) / 1e9, 2), "seconds")
    else:
        raise SystemExit("use begin or submit")
