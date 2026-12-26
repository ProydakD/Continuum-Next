"""Нельзя превращать локальный индекс IV в экспорт тел или оценок."""

import unittest
from experiments.continuum3_v6.sessions.__main__ import schedule
from experiments.continuum3_v6.sessions.local import plan
from experiments.continuum3_v6.sessions.projection import PERMISSIONS, visible
from experiments.continuum3_v6.transport import digest, encode


class LocalOnlyChecks(unittest.TestCase):
    def setUp(self):
        self.case = dict(project="project", case="case", panel="guard", split="dev",
                         snapshot=digest({}), permissions=PERMISSIONS, requirement="local-brief",
                         observations=[])
        self.items = list(schedule([self.case], False))
        self.records = [dict(item, facts=[], packet_sha256=digest([]), status="do-not-export",
                             visible_sha256=digest(visible(self.case, []))) for item in self.items]

    def test_hashes_only_paired_and_no_transport(self):
        rows = list(plan([self.case], self.items, self.records))
        self.assertEqual(len(set(r["local_id"] for r in rows)), 2 * len(self.items))
        self.assertTrue(all(not r["eligible_for_transport"] and not r["transfer"] for r in rows))
        self.assertEqual({r["role"] for r in rows}, {"primary", "replication"})
        self.assertNotIn(b"local-brief", encode(rows))
        self.assertNotIn(b"do-not-export", encode(rows))
        self.assertTrue(all("visible" not in r and "variants" not in r for r in rows))

    def test_drift_fails_closed(self):
        self.records[-1]["visible_sha256"] = digest("different")
        with self.assertRaisesRegex(ValueError, "changed initial"):
            list(plan([self.case], self.items, self.records))
