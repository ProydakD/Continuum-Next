from tests.test_origin_basis import OriginBasis

case = OriginBasis()
case.setUp()
try:
    store = case.store
    root = case.origin()
    first = case.publish(root)
    target = dict(version="v1", conditions="prod")
    def publish(key, origin, revision):
        return store.publish_rule(key, "latency rule", kind="business", scope="client", reason="measurement",
                                  conditions="prod", source="b", sha256=case.hashes["b"], origin_task=origin,
                                  origin_evidence="primary", expected_revision=revision)["id"]

    second = publish("outer", first, 0)
    print("before", store.rule_trace("outer", **target)["usable_with_origin"])
    publish("b", second, 1)
    for name in ("b", "outer"):
        trace = store.rule_trace(name, **target)
        rule, = store.project_rules(key=name, with_origin=True, **target)["rules"]
        print(name, trace["usable"], trace["usable_with_origin"], rule["origin_steps"], rule["origin_issue"]["reason"])
        assert len(trace["steps"]) == rule["origin_steps"]
        assert trace["usable_with_origin"] == rule["usable_with_origin"]
finally:
    case.doCleanups()
