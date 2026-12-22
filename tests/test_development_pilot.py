import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_next import Store
from tools import development_pilot as pilot


class DevelopmentPilot(unittest.TestCase):
    def test_equal_totals_do_not_hide_changed_links(self):
        changed = pilot.benchmark_suggestions.run()
        changed["trials"][0]["labels"] = [[0, "test", ["unrelated"]]]
        reuse = json.loads((pilot.ROOT / "artifacts/reuse-01/summary.json").read_bytes())
        with (patch.object(pilot, "_scores", return_value="OK"),
              patch.object(pilot.comparison, "check_use", return_value=reuse),
              patch.object(pilot.benchmark_suggestions, "run", return_value=changed)):
            with self.assertRaisesRegex(ValueError, "привязки"):
                pilot._verify()

    def test_new_warning_positions_and_node_digest_are_checked(self):
        changed = pilot.benchmark_suggestions.run()
        reuse = json.loads((pilot.ROOT / "artifacts/reuse-01/summary.json").read_bytes())
        with (patch.object(pilot, "_scores", return_value="OK"),
              patch.object(pilot.comparison, "check_use", return_value=reuse),
              patch.object(pilot.benchmark_suggestions, "run", return_value=changed)):
            changed["trials"][1]["warnings"][0][0] = 1
            with self.assertRaisesRegex(ValueError, "предупреждения"):
                pilot._verify()
            changed["node_junit_sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "node_junit_sha256"):
                pilot._verify()

    def test_self_hosted_archive_and_decision_link_to_the_same_inputs(self):
        with tempfile.TemporaryDirectory() as work:
            db = Path(work) / "nested" / "development.sqlite3"
            result = pilot.start(db)
            self.assertEqual(len(result["open"]), 3)
            self.assertEqual(len(result["results"]), 3)
            self.assertEqual(Path(result["saved"]), db.resolve())
            with self.assertRaises(FileExistsError):
                pilot.start(db)
            client = Store(db, actor="another", watch=pilot.WATCH, scope=pilot.WS)
            self.assertEqual(result["audit"], client.audit(pilot.WS))
            self.assertEqual({row["id"] for row in client.bootstrap(pilot.WS)["tasks"]}, set(result["open"].values()))
            self.assertFalse(client.scan(pilot.WS)["watch"]["pending"])
            rule = client.project_rules(pilot.WS, key=result["rule"])["rules"][0]
            dependency = client.impact(source="comparison:natural-plan", sha256="0" * 64, conditions="local",
                                       reason="Смена набора вопросов", workspace=pilot.WS)
            self.assertEqual(dependency["affected_tasks"], 3)
            args = dict(source="comparison:trials", sha256="0" * 64, conditions="local",
                        reason="Контрольный пример", workspace=pilot.WS)
            preview = client.impact(**args)
            self.assertEqual({row["task_id"] for row in preview["tasks"]},
                             {rule["origin"]["task_id"], rule["id"]})
            client.impact(**args, confirm=preview["digest"])
            self.assertFalse(client.project_rules(pilot.WS)["rules"][0]["current"])
            self.assertEqual(client.audit(pilot.WS)["events"], result["audit"]["events"] + 2)
            self.assertEqual(client.handoff(rule["id"], pilot.WS, 1)["claims"][-1]["state"], "supported")
