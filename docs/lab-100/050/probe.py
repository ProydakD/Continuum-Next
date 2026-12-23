from tests.test_applicability import Applicability, chain, proof
case = Applicability()
case.setUp()
try:
    entries = chain() + [proof("a-prod", "A", "prod")]
    case.store.checkpoint_task(case.key, "more", "paired", expected_revision=2, entries=entries)
    for env in (None, "prod", "staging"):
        row = case.store.select(case.key, ["B"], conditions=env)
        print(env, [c["id"] for c in row["included"]], [e["conditions"] for e in row["basis"][0]["evidence"]])
finally:
    case.doCleanups()
