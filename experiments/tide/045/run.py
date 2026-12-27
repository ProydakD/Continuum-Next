import json
from importlib import import_module

screen = import_module("experiments.tide.044.run")


def graft(rows, *, transplant=False):
    for i, (req, _) in enumerate(rows):
        candidate = dict(req, history=None, policy=None, objective="score", snapshot=None, offset=0,
                         direct_confirmation=False)
        if transplant:
            packet = candidate["packet"]
            task = dict(packet["task"], id=f"seed{i}")
            candidate.update(version=f"v{i}", conditions=f"lab{i}", packet=dict(packet, task=task))
        try:
            yield candidate, screen.lab.planning.recommend(**candidate)
        except ValueError:
            continue


seed = list(graft(screen.old, transplant=True))
paths = screen.project(screen.old + seed)
if __name__ == "__main__":
    pairs = screen.new + list(graft(screen.new))
    direct = {k: (k,) for _, result in screen.old for k in result}
    print(json.dumps(dict(grafts=len(seed), pairs=len(pairs), direct=screen.check(pairs, direct),
                          prior=screen.check(pairs, screen.project(screen.old)), paths=paths,
                          city=screen.check(pairs, paths))))
