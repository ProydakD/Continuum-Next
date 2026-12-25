"""Проверка цепи передачи без десериализации результатов стенда."""
from collections import Counter
from base import F, R, T, V, W, SIZE, file_sha, fingerprint, read, save

PIN = "4034ab883bf86f384cff6ab453f98103f190ba5fe90b4b1a313b28c28ad4edab"
HANDOFF = "7800f0ae77a0de0d0190e73b182b62013d78289cc0d3963067a8d3b016d7c891"


def check():
    handoff_path = T / "data/blind-handoff.json"
    assert file_sha(handoff_path) == HANDOFF
    b = read(handoff_path)
    assert b["input_lock"] == file_sha(T / "input-freeze.json")
    freeze, lock = read(T/"freeze.json"), read(T/"input-freeze.json")
    assert lock["freeze"] == file_sha(T/"freeze.json")
    assert freeze["delivery"] == file_sha(T/"delivery/MANIFEST.json") == b["source"]
    manifest = read(T / "delivery/MANIFEST.json")
    assert manifest.pop("source.zip") == freeze["source"]
    assert manifest.pop("research.patch") == freeze["patch"]
    assert file_sha(T/"core.json") == b["core"] == freeze["core"]
    core = read(T/"core.json")
    assert freeze["journey"] == file_sha(W/"journey/journey.json")
    assert lock["anchor"] == read(V/"anchor.json")
    assert freeze["prereg_file"] == file_sha(F/"prereg.json") == file_sha(T/"prereg.json")
    assert lock["assignments_sha256"] == file_sha(F/"assignments.json")
    reg, assigns = read(F/"prereg.json"), read(F/"assignments.json")
    assert fingerprint(reg) == freeze["pin"] == b["original"] == PIN == lock["prereg"]
    assert lock["anchor"] == {"prereg": PIN, "assignments":fingerprint(assigns)}
    assert assigns["prereg"] == PIN and reg["sizes"] == SIZE and reg["core"] == b["core"]
    assert reg["limits"] == lock["approved"]
    assert assigns["seed_commitment"] == lock["seed_commitment"]
    assert assigns["plan_sha256"] == lock["plan_sha256"]
    assert file_sha(F/"pilot/plan.json") == lock["plan_file"]
    assert file_sha(F/"pilot/queue.sqlite3") == b["pilot"]["queue"]
    receipts = {p.name:file_sha(p) for p in (F/"pilot/receipts").iterdir()}
    assert receipts == b["pilot"]["receipts"]
    assert manifest == {"experiments/continuum3_v4/"+name:digest for name,digest in reg["code"].items()}
    for name,digest in (manifest | core["modules"]).items():
        assert file_sha(W/"seal1"/name) == digest == file_sha(R/"seal1"/name), name
    assert len(assigns["projects"]) == sum(SIZE.values()) == lock["items"]
    assert len({a["project"] for a in assigns["projects"]}) == lock["items"]
    observed, anchors = set(), {}
    files = 0
    families = Counter()
    for a in assigns["projects"]:
        key = f'{a["direction"]}/{a["index"]}'
        assert key not in observed
        observed.add(key)
        public = F / "inputs" / (key+".json")
        private = V / (key+".json")
        assert file_sha(public) == a["public"] == file_sha(R/"final/inputs"/(key+".json"))
        assert file_sha(private) == a["private"] == file_sha(R/"vault"/(key+".json"))
        fields = read(public)
        assert all(fields[k] == a[k] for k in ("project","direction","family"))
        families[fields["family"]] += 1
        if a["direction"] == "II":
            continue
        path = F / "trials" / key / "done.json"
        anchors[path.relative_to(F).as_posix()] = file_sha(path)
        doc = read(path)
        assert fingerprint(a) == doc["input"]
        assert {p.name for p in path.parent.iterdir() if p.is_file()} == set(doc["files"]) | {"done.json"}
        for name,digest in doc["files"].items():
            assert file_sha(path.parent/name) == digest, (key,name)
            files += 1
    assert observed == {f"{d}/{i}" for d,n in SIZE.items() for i in range(n)}
    assert anchors == b["anchors"]
    assert set(anchors) == {s.relative_to(F).as_posix() for s in (F/"trials").glob("*/*/done.json")}
    return dict(handoff=HANDOFF, pin=PIN, anchors=len(anchors), files=files, families=families,
                assignments=lock["assignments_sha256"], projects=len(observed), agenda=lock["plan_sha256"],
                prereg=freeze["prereg_file"], queue=b["pilot"]["queue"], receipts=len(receipts),
                candidate=core["candidate"], core_version=core["version"], core_modules=len(core["modules"]),
                research_modules=len(manifest), core=b["core"], source=b["source"], copies="match")


if __name__ == "__main__":
    save(R/"pins.json", check())
