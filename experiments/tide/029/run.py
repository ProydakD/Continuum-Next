import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next import ConflictError, Store, demo
from importlib import import_module

api = import_module("experiments.tide.023.run")
claim, witness, play, exit_role = api.claim, api.witness, api.play, api.exit_role


def audition(part, guess):
    with TemporaryDirectory() as root:
        path = Path(root) / "audition.db"
        player = Store(path, actor="player")
        if part in ("solo", "duel"):
            key = player.create_task("Practice", "choose", "begin")["id"]
            player.claim_task(key, expected_revision=1)
            entries = [claim("a"), witness("a", "yes")]
            if part == "duel":
                entries.append(witness("a", "no", True))
            player.checkpoint_task(key, "read", "now", expected_revision=2,
                                   release=False, entries=entries)
            target = "a"
        else:
            task = demo.export_scenario(path)["task"]
            key, target = task["id"], part
            player.claim_task(key, expected_revision=task["revision"])
        packet = player.handoff(key)
        row = next(c for c in packet["claims"] if c["id"] == target)
        cues = dict(votes=row["support_sources"] > 0, supported=row["state"] == "supported",
                    direct=row["support_sources"] > row["counter_sources"])
        prediction = guess(cues)
        try:
            player.finish_task(key, "audition", expected_revision=packet["task"]["revision"],
                               conclusions=[target])
        except ConflictError:
            accepted = False
        else:
            accepted = True
        return dict(cues=cues, prediction=prediction, accepted=accepted)


def rehearse():
    candidates = ["votes", "direct", "supported"]
    for part in ("solo", "duel"):
        result = audition(part, lambda cues: cues[candidates[0]])
        candidates = [key for key in candidates if result["cues"][key] == result["accepted"]]
    return candidates


if __name__ == "__main__":
    candidates = rehearse()
    exam = {part: audition(part, lambda cues: cues[candidates[0]] if candidates else None)
            for part in ("match", "count", "format")}
    print(json.dumps(dict(survivors=candidates, exam=exam)))
