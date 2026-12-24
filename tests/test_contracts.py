import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import MagicMock, patch

from change_rule import amend
from pipeline.cloud import checked_plan, execute
from pipeline.environment import Unconfirmed, alloy_ready
from pipeline.notebook import render
from pipeline.spec import ROOT, adapter, snapshot_id, specification
from pipeline import samples


class Contracts(unittest.TestCase):
    def setUp(self):
        self.spec = specification(ROOT / "specs/renewal.json")

    def test_conversation_edit_preserves_input(self):
        new = amend(self.spec, "120日を90日にして")
        self.assertEqual(new["expected"]["baseline"], {"acct_011": 1950000})
        self.assertNotEqual(snapshot_id(new, "baseline"), snapshot_id(self.spec, "baseline"))
        for text in ("80日を40日にして", "もっと厳しく", "366日にして"):
            with self.assertRaises(ValueError):
                amend(self.spec, text)

    def test_integrity_check(self):
        with patch("urllib.request.urlopen") as fetch:
            fetch.return_value.__enter__.return_value.read.return_value = b"invalid"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                samples.datasets(adapter("renewal").files)

    def test_discovery_without_template_or_compartment(self):
        from interview import discovery, save_brief

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memo = root / "memo.txt"
            memo.write_text("店舗の担当者が当日の補充を決めたい")
            facts = {
                "subject": "欠品",
                "decision": "当日の補充",
                "open_questions": ["どの棚を対象にするか"],
            }
            result = discovery(memo, root / "brief.json", facts)
            self.assertEqual(result["decision"], "当日の補充")
            self.assertNotIn("rule", result)
            self.assertNotIn("template", result)
            self.assertNotIn("compartment_id", result)
            with self.assertRaises(ValueError):
                save_brief(memo, root / "spec.json", facts)

    def test_notebook_cells_and_only_safe_fields(self):
        cfg = dict(
            bucket="demo",
            namespace="sample",
            dsn="tls",
            credential_name="test_loader",
            credential_key="key",
            unused_password="secret-marker",
            **self.spec,
        )
        nb = render(cfg, "abc", "baseline")
        self.assertNotIn("secret-marker", json.dumps(nb))
        for cell in nb["cells"]:
            if cell["cell_type"] == "code":
                compile("".join(cell["source"]), cell["id"], "exec")
        self.assertEqual([c["cell_type"] for c in nb["cells"]], ["markdown", "code"] * 6)

    def test_cloud_generation_is_deferred(self):
        from pipeline.spec import snapshot_id
        business = adapter("renewal")

        cfg = dict(bucket="demo", namespace="sample", dsn="tls", credential_name="loader", credential_key="key")
        with patch("urllib.request.urlopen", side_effect=AssertionError("PC で原本を取得")):
            version = snapshot_id(self.spec, "updated")
            self.assertNotEqual(version, snapshot_id(self.spec, "baseline"))
            nb = business.render(cfg, version, "updated", self.spec)
        code = "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")
        self.assertIn("originals = datasets(", code)
        self.assertNotIn("jdbc", code.lower())
        self.assertNotIn("aidputils", code)
        self.assertNotIn("loader", code)
        self.assertIn("raw.githubusercontent.com/oracle-samples/", code)
        self.assertNotIn("copy_data", code.lower())
        self.assertIn("/transfer", code)

    def test_app_variants(self):
        import shutil
        from pipeline.oracle import customize

        for app in ("app", "app-26.1"):
            for name in ("renewal", "maintenance", "monthly"):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp) / app
                    shutil.copytree(ROOT / app, root)
                    model = adapter(name).module
                    customize(root, model)
                    page = (root / "pages/p00001-home.apx").read_text()
                    for item in (model.TITLE, model.METRIC, "demo_evidence", "demo_alerts", "P1_ALERT_ID"):
                        self.assertIn(item, page)
                    self.assertNotIn("ARR（USD）/ 供給先数", page)

    def test_publish_transaction(self):
        from pipeline.publish import publish

        for failure in (False, True):
            spark = MagicMock()
            conn = spark._jvm.oracle.jdbc.OracleDriver.return_value.connect.return_value
            call = conn.prepareCall.return_value
            cfg = dict(dsn="tls", credential_name="loader", credential_key="key")
            with patch("pipeline.publish.stage_gold", return_value=(0, 0)) as stage:
                if failure:
                    call.execute.side_effect = RuntimeError("rejected")
                    with self.assertRaisesRegex(RuntimeError, "rejected"):
                        publish(spark, "local-only", cfg, "gold", "snapshot")
                    conn.rollback.assert_called_once()
                    conn.commit.assert_not_called()
                else:
                    publish(spark, "local-only", cfg, "gold", "snapshot")
                    conn.commit.assert_called_once()
                    conn.rollback.assert_not_called()
                call.setString.assert_any_call(1, stage.call_args.args[2])
                call.setInt.assert_any_call(3, 0)
                call.setInt.assert_any_call(4, 0)
                conn.close.assert_called_once()

    def test_lakehouse_storage_units(self):
        from pipeline.cloud import creation_summary

        terraform = (ROOT / "infra/main.tf").read_text()
        self.assertRegex(terraform, r"data_storage_size_in_gb\s*= var.enable_agent \? null : 20")
        self.assertRegex(terraform, r"data_storage_size_in_tbs\s*= var.enable_agent \? 1 : null")
        address = "oci_database_autonomous_database.demo"
        after = {"db_workload": "DW", "data_storage_size_in_tbs": 1}
        change = {"mode": "managed", "address": address, "change": {"actions": ["create"], "after": after}}
        cfg = json.loads((ROOT / "env/oci.json").read_text())
        summary = creation_summary(cfg, [change])
        self.assertEqual(summary["基盤リソース"][address]["仕様"], after)

    def test_plan_shows_specs_and_rejects_changed_compute(self):
        from pipeline.cloud import provisioning

        cfg = dict(
            json.loads((ROOT / "env/oci.json").read_text()),
            compartment_id="demo-compartment",
            namespace="demo-namespace",
            allowed_clients=["192.0.2.1/32"],
        )
        change = {
            "mode": "managed",
            "address": "oci_database_autonomous_database.demo",
            "change": {
                "actions": ["create"],
                "after": {"compute_count": 2, "data_storage_size_in_gb": 20, "admin_password": "demo-secret"},
            },
        }

        with tempfile.TemporaryDirectory() as directory, patch("pipeline.cloud.Manager") as factory:
            state = {}
            folder = Path(directory)
            manager = factory.return_value
            manager.stack = "demo-stack"
            manager.plan.return_value = ("plan-job", [
                change, dict(change, address="oci_objectstorage_bucket.demo"),
                dict(change, address="random_password.admin"),
                dict(change, address="oci_ai_data_platform_ai_data_platform.demo"),
            ])
            preview = provisioning("plan", cfg, folder, state, lambda: None)
            factory.assert_not_called()
            state["orm_job"] = {"operation": "PLAN", "id": "plan-job"}
            summary = provisioning("plan", cfg, folder, state, lambda: None, preview["承認コード"])
            self.assertEqual(summary["対象"]["region"], cfg["region"])
            self.assertEqual(summary["対象"]["compartment_id"], cfg["compartment_id"])
            self.assertEqual(summary["基盤リソース"][change["address"]]["仕様"], {
                "compute_count": 2, "data_storage_size_in_gb": 20,
            })
            self.assertEqual(summary["構築時の追加項目"]["AIDP Compute"]["workerConfig"]["maxWorkerCount"], 1)
            self.assertNotIn("demo-secret", json.dumps(summary))
            with self.assertRaisesRegex(ValueError, "保存済み plan"):
                provisioning("apply", dict(cfg, shape="different"), folder, state, lambda: None, summary["承認コード"])
            manager.job.assert_not_called()

    def test_destructive_plan_and_unconfirmed_alloy(self):
        with self.assertRaises(ValueError):
            checked_plan(
                [
                    {
                        "mode": "managed",
                        "address": "oci_objectstorage_bucket.demo",
                        "change": {"actions": ["delete", "create"]},
                    }
                ]
            )
        with self.assertRaises(Unconfirmed):
            alloy_ready({"procedures": {}}, "apply")

    def test_missing_target_resume_rechecks(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = Namespace(
                action="plan",
                scenario="baseline",
                state=Path(tmp),
                env=str(ROOT / "env/oci.json"),
                spec=str(ROOT / "specs/renewal.json"),
            )
            cfg = json.loads(Path(args.env).read_text())
            args.env = str(Path(tmp) / "env.json")
            Path(args.env).write_text(json.dumps(cfg))
            self.assertEqual(execute(args, self.spec)["状態"], "ヒアリングで作成先を確認")
            args.action = "resume"
            self.assertEqual(execute(args, self.spec)["状態"], "ヒアリングで作成先を確認")
            cfg["compartment_id"] = "test-compartment"
            Path(args.env).write_text(json.dumps(cfg))
            with self.assertRaisesRegex(SystemExit, "⚠ 手動操作が必要です。構築を一時停止しています"):
                execute(args, self.spec)
            args.action = "status"
            state = execute(args, self.spec)
            self.assertIn("namespace", state["pause"]["理由"])
            self.assertNotIn("compartment_id", state["pause"]["理由"])
            self.assertEqual(state["completed"], [])
