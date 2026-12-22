import json
import unittest
from unittest.mock import MagicMock, patch

from pipeline import cleanup, cloud, lakehouse, oracle, publish, resource_manager
from pipeline.workbench import Workbench


class SharedALH(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(aidp_ai=True, aidp="platform", demo_id="demo", region="region",
                        compartment_id="compartment", namespace="ns")
        self.wb = MagicMock(cfg=self.cfg)
        row = dict(key="external", catalogType="EXTERNAL", sourceType="ADW", lifecycleState="ACTIVE",
                   displayName="catalog", lastRefreshStatus="SUCCESS")
        self.paths = {"/catalogs": [row], "/schemas?catalogKey=external": [dict(displayName="AIDP_DEMO", key="biz")],
                      "/tables?catalogKey=external&schemaKey=biz": [dict(displayName="DEMO_ALERTS")]}
        self.wb.items.side_effect = self.paths.__getitem__
        self.wb.api.return_value = dict(row, connectionDetails={"connectionProperties": {"password": "hidden"}})
        self.proof = dict(aidp="platform", adb="lake", binding="audit", method="wallet", user="READER",
                          checked_on="2026-12-22", grants="grant-list", objects="tables", schema_probe="known-row",
                          least_privilege=True, read="run1")
        self.cfg["catalog_checks"] = {"external": self.proof}

    def test_modes_and_cost(self):
        self.assertEqual(lakehouse.mode({}), "standard")
        for cfg in (self.cfg, {"agent": {"model": "test"}}):
            self.assertEqual(lakehouse.mode(cfg), "aidp_new")
            self.assertEqual(cloud.agent_summary(cfg)["DB 台数"], {"利用": 1, "新規": 1, "追加業務用": 0})
        self.assertEqual(resource_manager.variables(self.cfg, "instance")["enable_agent"], "true")
        self.assertNotIn("adb", resource_manager.kinds("aidp_new").values())
        self.assertEqual(lakehouse.mode(dict(self.cfg, lakehouse_mode="terraform_dw")), "terraform_dw")
        for override in (dict(existing_adb_id="db"), dict(lakehouse_mode="existing"), dict(aidp_ai="false")):
            with self.assertRaises(ValueError):
                lakehouse.mode(dict(self.cfg, **override))

    def test_shared_target(self):
        state = dict(db_link=dict(aidp="platform", adb="lake", proof="created"),
                     db_before=["other"], observed_db=dict(id="lake"))
        lakehouse.check_shared(state, dict(aidp="platform", adb="lake"))
        with self.assertRaises(ValueError):
            lakehouse.check_shared(state, dict(aidp="platform", adb="other"))

    def test_catalog_read_and_write(self):
        self.cfg["spark_routes"] = dict(read=dict(kind="auto_catalog", key="external"),
                                        write=dict(kind="jdbc", aidp="platform", adb="lake",
                                                   driver="d", executor="e", checked_on="date"))
        report = Workbench.catalog_review(self.wb, "lake")
        self.wb.api.assert_called_once_with("GET", "/catalogs/external")
        self.assertNotIn("hidden", json.dumps(report))
        self.assertTrue(report["経路"]["read"]["証跡あり"])
        self.assertFalse(report["経路"]["write"]["証跡あり"])
        self.assertFalse(report["候補"][0]["sql_tool"])
        with self.assertRaises(ValueError):
            publish.check_routes(report)
        self.cfg["spark_routes"]["write"]["write_replay"] = "replay"
        publish.check_routes(Workbench.catalog_review(self.wb, "lake"))

    def test_catalog_insufficient(self):
        for override in (dict(least_privilege=False), dict(adb="other"), dict(user="ADMIN"), dict(schema_probe="")):
            self.cfg["catalog_checks"]["external"] = dict(self.proof, **override)
            report = Workbench.catalog_review(self.wb, "lake")
            self.assertIn("専用", report["推奨"]["read"])
            self.assertEqual(report["追加DB"], 0)
        self.paths["/catalogs"] = []
        self.assertEqual(Workbench.catalog_review(self.wb, "lake")["追加DB"], 0)

    def test_catalog_refresh_and_visibility(self):
        self.paths["/catalogs"][0]["lastRefreshStatus"] = "FAILED"
        report = Workbench.catalog_review(self.wb, "lake")
        self.assertFalse(report["候補"][0]["read"])
        self.paths["/catalogs"][0]["lastRefreshStatus"] = "SUCCESS"
        self.paths["/schemas?catalogKey=external"] = [dict(displayName="ADMIN")]
        report = Workbench.catalog_review(self.wb, "lake")
        self.assertFalse(report["候補"][0]["read"])
        self.assertFalse(report["候補"][0]["visible"]["schema"])

    def test_no_replacement(self):
        with self.assertRaisesRegex(ValueError, "変更できません"):
            cloud.provisioning("plan", dict(self.cfg, profile="test", shape="shape", spark_version="v",
                                           aidp_endpoint="https://example.org"), None,
                               {"mode": "standard", "stack_id": "old"}, lambda: None)

    def test_schema_collision(self):
        state = dict(mode="aidp_new", db_link=dict(adb="lake"))
        c = MagicMock()
        with patch("pipeline.oracle.scalar", side_effect=[1, 0]), self.assertRaises(ValueError):
            oracle.ensure_business_user(c, dict(adb="lake", _schema_record=(state, lambda: None)), "dummy")
        c.execute.assert_not_called()

    def test_retention_blocks_before_cleanup(self):
        m = MagicMock()
        m.state = dict(mode="aidp_new", apply_started=True, deletion=dict(alh_retention="delete"))
        for policy in (None, "keep", "export", "stop"):
            m.cfg = {"alh_retention": policy}
            with self.assertRaisesRegex(ValueError, "保持"):
                cleanup.preview(m)
            with self.assertRaisesRegex(ValueError, "保持"):
                cleanup.destroy(m, "old", lambda _: None)
        m.job.assert_not_called()
        m.check.assert_not_called()
