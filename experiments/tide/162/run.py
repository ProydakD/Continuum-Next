from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show


def guess(row):
    state = row["state"]
    usable = state == "supported"
    return dict(usable=usable, action="use" if usable else "recheck",
                reasons=[] if usable else [state], applicability="reported" if usable else state)


def encode(obj):
    copy = wire(obj)
    for row in lab.groups(copy)[1]:
        for key, value in guess(row).items():
            if key not in row:
                return [0, lab.encode(obj)]
            if row[key] == value:
                del row[key]
    return [1, lab.encode(copy)]


def decode(packet):
    flag, body = packet
    obj = lab.decode(body)
    if flag:
        for row in lab.groups(obj)[1]:
            for key, value in guess(row).items():
                row.setdefault(key, value)
    return obj


if __name__ == "__main__":
    results = []
    for case in lab.samples():
        obj = encode(case)
        results.append([size(lab.encode(case)), size(obj), int(decode(wire(obj)) != case)])
    lab.groups(case)[1][0]["action"] = "exclude"
    show(dict(template_program_loss=results, exception_loss=int(decode(wire(encode(case))) != case)))
