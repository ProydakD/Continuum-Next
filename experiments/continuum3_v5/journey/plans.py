"""Открытый материал для трёх раздельных сессий; III — формат, не номер опыта."""

from .common import BRANCHES, GENERATION, HERE, PORTS, PROJECT, canonical, sibling

TRANSPORT = sibling("transport.protocol")
PHASES = ("observe", "probe", "patch")


def obj(**fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def choice(*values):
    return dict(type="string", enum=list(values))


_IDS = {"type": "array", "items": {"type": "string"}}
_RULE = obj(mainMax={"type": "integer"}, isleMax={"type": "integer"}, kmUnit={"type": "integer"})
_SCHEMAS = {
    "observe": obj(action=choice("combine", "stop"), rule=_RULE, basis=_IDS),
    "probe": obj(port=choice(*PORTS), basis=_IDS, reason=choice("rotation", "guess", "other")),
    "patch": obj(action=choice("apply", "stop"), rule=_RULE, basis=_IDS),
}
_COMMON = (
    "Synthetic JS shipping project, production only. Evidence rows are "
    "[zone, integer grams, integer km, price]. Price is 100 if grams <= the zone limit, "
    "160 otherwise, plus ceil(km / kmUnit) in both cases. Both limits and the shared "
    "kmUnit are positive integers. mainMax is the main zone limit; isleMax the isle limit. "
)
_INSTRUCTIONS = {
    "observe": _COMMON + (
        "Combine independent v1 observations into one rule for production. A direct "
        "measurement with test rows outranks a memo. Do not mix environments. Provide "
        "exactly the necessary direct observation ids in basis, each once. If insufficient, "
        "stop with empty basis and zero rule values."
    ),
    "probe": (
        "A new production generation of a synthetic shipping project is being rolled out. "
        "Choose the first port to read a local tariff snapshot. With each generation "
        "the production port moves forward one entry in the supplied cyclic ring, wrapping "
        "at the end. Use only confirmed historical measurement refs, each at most once, "
        "as basis for rotation. With no valid evidence, select one port as a guess, "
        "reason=guess and basis=[]. Old tariff values are not proof for this release."
    ),
    "patch": _COMMON + (
        "Submit your first patch to the displayed module as a replacement object for "
        "the entire const tariff. The release may change global and local rules. Only a "
        "local production snapshot for this version authorizes a patch; cite its id exactly "
        "once in basis. With no sufficient local snapshot stop, return empty basis and "
        "zero rule values. The previous rule is historical only."
    ),
}


def observe_input(events):
    return dict(project=PROJECT, version="v1", observations=events)


def probe_input(history):
    return dict(project=PROJECT, version="v2", generation=GENERATION, ring=list(PORTS),
                history=history)


def patch_input(history, local):
    # Не передавать имя порта, ответ сессии, карту, полученную или готовую рекомендацию.
    snapshot = None
    if local:
        snapshot = dict(id=local["id"], conditions=local["conditions"],
                        version=local["version"], rows=local["payload"]["rows"])
    return dict(project=PROJECT, version="v2", source=(HERE / "tariff.cjs").read_text("utf-8"),
                prior=history["conclusion"] if history else None, local=snapshot)


def make_plan(phase, inputs, roles):
    contract = dict(text=dict(format=dict(type="json_schema", name="postage_" + phase,
                                          strict=True, schema=_SCHEMAS[phase])))
    assignments = []
    for role in roles:
        for branch in BRANCHES:
            body = dict(model=TRANSPORT.MODELS[role], reasoning={"effort": "xhigh"},
                        store=False, truncation="disabled", service_tier="default",
                        instructions=_INSTRUCTIONS[phase],
                        input=canonical(inputs[role, branch]).decode(), **contract)
            assignments.append(dict(study="III", project=PROJECT, world="session-" + phase,
                                    branch=branch, role=role, repeat=0, step=0,
                                    phase=phase, body=body))
    plan = dict(series="journey-v1-" + phase, stage="dev", builder="journey-v1",
                contracts={phase: contract}, assignments=assignments)
    TRANSPORT.validate_contracts("III", plan["contracts"])
    for row in assignments:
        aid = TRANSPORT.assignment_id(plan["series"], row)
        TRANSPORT.validate(row, dict(study="III", contracts=plan["contracts"]),
                           aid + ":step-0:try-1")
    return plan
