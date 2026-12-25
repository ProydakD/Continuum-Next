"""Судья VI. Методы grade и validate не являются инструментами участника."""

import re
import time
import uuid
from pathlib import Path

from .checks import probes_ok, render_template, runner_ok
from .sandbox import IMAGE, canonical, checked_json, dependency_path, digest, launch, verify_tree


def patch_sha256(patch):
    return digest(canonical(patch))


def check_patch(meta, patch):
    if type(patch) is not dict:
        raise ValueError("format")
    for path, content in patch.items():
        if type(path) is not str or path not in meta["editable"]:
            raise ValueError("scope")
        if type(content) is not str or "\0" in content:
            raise ValueError("format")
        try:
            content.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("format") from exc


def _validate_metadata(meta, case):
    if meta["case"] != case or meta["image"] != IMAGE or not meta["editable"]:
        raise ValueError("metadata")
    for path in meta["editable"]:
        if not re.fullmatch(r"(?:src/)?(?:[\w-]+/)*[\w-]+\.m?js", path, re.ASCII):
            raise ValueError("metadata")


class Judge:
    def __init__(self, corpus, private, expected_manifest_sha256=None):
        self.corpus = Path(corpus).resolve()
        self.private = Path(private).resolve()
        manifest = self.private / "pins.json"
        self.manifest_sha256 = expected_manifest_sha256 or digest(manifest.read_bytes())
        pins = checked_json(manifest, self.manifest_sha256)
        self.cases = pins["cases"]
        self.bridge = Path(__file__).with_name("bridge.mjs").read_bytes()
        if digest(self.bridge) != pins["bridge"]:
            raise ValueError("bridge")
        self.receipts = self.private / "receipts"
        self.receipts.mkdir(exist_ok=True)

    def _meta(self, case):
        if type(case) is not str or not re.fullmatch(r"vi-\d{3}", case) or case not in self.cases:
            raise ValueError("case")
        folder = self.corpus / "private" / "tasks" / case
        meta = checked_json(folder / "judge.json", self.cases[case]["judge_sha256"])
        _validate_metadata(meta, case)
        return folder / "base", meta

    def validate(self, case, patch):
        _, meta = self._meta(case)
        check_patch(meta, patch)

    def _examples(self, phase, case, base, meta, deps, patch):
        suite = checked_json(self.private / phase / (case + ".json"), self.cases[case][phase])
        request = [{k: v for k, v in check.items() if k != "expected"} for check in suite]
        if any(probe["file"] == "src/he.js" for probe in request):
            template = patch.get("src/he.js", (base / "src/he.js").read_text("utf8"))
            rendered = render_template(template, (base / "he.js").read_text("utf8"))
            patch = {**patch, "src/he.js": rendered}
        argv = ["node", "--input-type=module", "--eval", self.bridge.decode()]
        result = launch(self.private, base, meta, deps, patch, argv, request)
        result["ok"] = probes_ok(suite, result)
        result["suite_sha256"] = self.cases[case][phase]
        return result

    def _evaluate(self, case, patch, expected=None, *, grade=False):
        record_id = uuid.uuid4().hex
        record = {"id": record_id, "manifest_sha256": self.manifest_sha256,
                  "at_ns": time.time_ns(), "case": case, "grade": grade}
        receipt = self.receipts / record_id
        receipt.mkdir()
        try:
            # Фиксируем именно проверяемые байты *до* открытия закрытого комплекта.
            if type(patch) is not dict:
                raise ValueError("format")
            patch = patch.copy()
            base, meta = self._meta(case)
            check_patch(meta, patch)
            record["patch_sha256"] = patch_sha256(patch)
            if grade and record["patch_sha256"] != expected:
                raise ValueError("hash")
            (receipt / "freeze.json").write_bytes(canonical(record))
            verify_tree(base, meta["base_sha256"])
            deps = dependency_path(self.corpus, meta)
            runner = launch(self.private, base, meta, deps, patch, meta["test_argv"])
            record["runner"] = runner
            runner["ok"] = runner_ok(self.cases[case]["runner"], runner)
            record["visible"] = self._examples("visible", case, base, meta, deps, patch)
            if grade:
                record["hidden"] = self._examples("hidden", case, base, meta, deps, patch)
            record["reason"] = "ok"
            for phase in ("runner", "visible", "hidden"):
                if phase in record and not record[phase]["ok"]:
                    exit_code = record[phase]["exit_code"]
                    record["reason"] = "infrastructure" if exit_code in (None, 125, 126, 127) else phase
                    break
        except (OSError, ValueError) as exc:
            kind = str(exc)
            known = {"scope", "hash", "format", "case", "integrity", "link", "lock", "metadata"}
            record["reason"] = kind if kind in known else "infrastructure"
            record["error"] = repr(exc)
        record["finished_ns"] = time.time_ns()
        (receipt / "result.json").write_bytes(canonical(record))
        return record

    def visible(self, case, patch):
        record = self._evaluate(case, patch)
        runner = record.get("runner", {})
        example = record.get("visible", {})

        def status(item):
            return "pass" if item.get("ok") else ("fail" if item else "not_run")

        reason = record["reason"]
        # Никогда не ретранслируем текст из недоверенного процесса или приватные пути.
        return {"ok": reason == "ok", "reason": reason, "patch_sha256": record.get("patch_sha256", ""),
                "stdout": f"runner={status(runner)}; example={status(example)}",
                "stderr": "" if reason == "ok" else reason,
                "exit_code": runner.get("exit_code")}

    def grade(self, case, patch, expected_sha256):
        record = self._evaluate(case, patch, expected_sha256, grade=True)
        runner = record.get("runner", {}).get("ok", False)
        return {"ok": record["reason"] == "ok", "reason": record["reason"],
                "patch_sha256": record.get("patch_sha256", ""), "record": record["id"],
                "visible": runner and record.get("visible", {}).get("ok", False),
                "hidden": record.get("hidden", {}).get("ok", False)}
