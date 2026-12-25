"""Пересчёт экспортов T5: не доверять ключам, готовому parsed или порядку строк."""

from collections import defaultdict
from datetime import datetime

from jsonschema import Draft202012Validator

from .common import canonical, check, digest
from .plans import TRANSPORT


def _validate_attempt(record, assignment, aid, attempt, floor):
    body = assignment["body"]
    fields = {k: v for k, v in assignment.items() if k != "body"}
    check(canonical({k: record[k] for k in fields}) == canonical(fields)
          and record["requested_model"] == body["model"]
          and record["body_sha256"] == digest(body) == record["wire_sha256"]
          and record["parent"] is None and type(record["attempt"]) is int
          and record["attempt"] == attempt
          and record["dispatch_id"] == f"{aid}:step-0:try-{attempt}",
          "assignment, wire hash or attempt mismatch")
    check(record["state"] == "terminal" and record["result"] is not None,
          "pending export; resume at coordinator")
    prepared, sent, finished = (datetime.fromisoformat(record[k])
                                for k in ("prepared", "sent", "finished"))
    check(prepared.tzinfo and prepared <= sent <= finished
          and (floor is None or floor <= prepared), "invalid chronology")
    return finished


def _validate_response(result, body, seen):
    check(result["transport"] == "received" and result["http"] == 200,
          "missing response; preserve dispatch, resolve at coordinator")
    response_id = result["response_id"]
    check(isinstance(response_id, str) and response_id and response_id not in seen,
          "missing or reused receipt")
    seen.add(response_id)
    check(result["profile_match"] is True
          and TRANSPORT.matches_model(body["model"], result["model"])
          and result.get("effort") in (None, "xhigh"), "profile mismatch")
    if result["status"] != "completed" or not result["format_valid"]:
        check(result["format_valid"] is False and result["parsed"] is None,
              "unverified parsed result")
        return None
    check(result["format_valid"] is True and result["calls"] == [], "unexpected tools")
    parsed = TRANSPORT.decode(result["text"])
    schema = body["text"]["format"]["schema"]
    check(Draft202012Validator(schema).is_valid(parsed)
          and canonical(parsed) == canonical(result["parsed"]), "response mismatch")
    return parsed


def verify(plan, records, seen, clocks):
    expected = {TRANSPORT.assignment_id(plan["series"], a): a for a in plan["assignments"]}
    groups = defaultdict(list)
    for record in records:
        groups[record["assignment_id"]].append(record)
    check(set(groups) == set(expected), "missing or unexpected assignment")
    answers, proofs = {}, {}
    for aid, assignment in expected.items():
        key = (assignment["role"], assignment["branch"])
        attempts = sorted(groups[aid], key=lambda r: r["attempt"])
        for n, record in enumerate(attempts, 1):
            clocks[key] = _validate_attempt(record, assignment, aid, n, clocks.get(key))
            result = record["result"]
            if n < len(attempts):
                check(result["transport"] == "rejected" and result["http"] in (401, 403, 404, 429)
                      and not result["response_id"], "retry not permitted")
        answers[key] = _validate_response(result, assignment["body"], seen)
        proofs[key] = dict(
            phase=assignment["phase"], assignment_id=aid, attempts=len(attempts),
            export_sha256=digest(attempts), body_sha256=record["body_sha256"],
            receipt_sha256=digest(result["response_id"]), requested=record["requested_model"],
            returned=result["model"], effort=result.get("effort"),
            transport=result["transport"], completed=result["status"] == "completed",
            format_valid=result["format_valid"], answer_sha256=digest(answers[key]))
    return answers, proofs
