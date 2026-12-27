import json
from importlib import import_module

lab = import_module("experiments.tide.041.run")
sessions = lab.collect()
old = [row for name, rows in sessions.items() if name < "272" for row in rows]
new = [row for name, rows in sessions.items() if name >= "272" for row in rows]

lost = ("version", "conditions", "objective", "direct_confirmation")
training = [(req, rep) for req, rep in old if "snapshot" in rep]


def source(field):
    return [key for key in training[0][1]
            if all(key in rep and lab.canonical(rep[key]) == lab.canonical(req[field])
                   for req, rep in training)]


def refill(mapping):
    complete = identical = accepted = total = 0
    for req, report in new:
        if "snapshot" not in report:
            continue
        total += 1
        page = json.loads(json.dumps(report))
        form = {k: v for k, v in req.items() if k not in lost}
        form.update(snapshot=page["snapshot"])
        form.update({k: page[v] for k, v in mapping.items() if v in page})
        if not set(lost) <= form.keys():
            continue
        complete += 1
        try:
            identical += lab.canonical(lab.planning.recommend(**form)) == lab.canonical(page)
        except ValueError:
            pass
        try:
            lab.planning.recommend(**dict(form, conditions="another lab"))
            accepted += 1
        except ValueError:
            pass
    return dict(total=total, complete=complete, identical=identical, accepted_change=accepted)


routes = {k: options[0] for k in lost if len(options := source(k)) == 1}
print(json.dumps(dict(training=len(training), routes=routes, city=refill(routes),
                      direct=refill({k: k for k in lost}))))
