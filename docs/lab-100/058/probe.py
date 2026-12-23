from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path("tests").resolve()))
from test_global_memory import bind
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project

with tempfile.TemporaryDirectory() as scratch:
    root = Path(scratch)
    home = root / "state"
    stores = []
    ids = []
    for sibling in ("a", "b"):
        folder = root / sibling / "project"
        folder.mkdir(parents=True)
        bind(home, resolve_project(folder, home).identity, workspace="demo")
        store = ProjectStore(resolve_project(folder, home))
        stores.append(store)
        ids.append(store.publish_rule("contract", sibling, "demo", kind="business", scope="client",
                                      reason="local", source="api", conditions="local", version="1",
                                      project_version="v1", expected_revision=0)["id"])
    a, b = stores
    print("same id", ids[0] == ids[1], "same db", a.path == b.path)
    change = dict(workspace="demo", source="api", conditions="local", reason="changed", version="2")
    plan = a.impact(**change)
    a.impact(**change, confirm=plan["digest"])
    for store in stores:
        rule, = store.project_rules("demo", conditions="local", version="v1")["rules"]
        print(rule["text"], rule["usable"])
