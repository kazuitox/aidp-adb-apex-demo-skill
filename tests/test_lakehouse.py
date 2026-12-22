import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as Item
from unittest.mock import MagicMock, patch

from pipeline import cleanup, lakehouse as lake, oracle, publish, wallet
from pipeline.cloud import checked_plan
from pipeline.resource_manager import Manager, bundle, inspect_state


def response(rows):
    return Item(data=rows, headers={})


class Lakehouse(unittest.TestCase):
    def setUp(self):
        now = datetime.now(timezone.utc) - timedelta(minutes=4)
        tags = {"DemoInstance": "demo"}
        m = self.m = MagicMock()
        m.stack = "stack"
        m.tags, m.name, m.compartment = tags, "demo", "c"
        m.cfg = dict(agent={"model": "demo"}, aidp_endpoint="https://example.org", demo_id="demo", profile="test")
        m.state = dict(instance="demo", mode="aidp_new", db_before=["old"], started_at=now.isoformat())
        self.a = Item(id="a", display_name="demo", compartment_id="c", freeform_tags=tags,
                      ai_feature_status="READY", lifecycle_state="ACTIVE", time_created=now)
        m.ai.get_ai_data_platform.return_value = response(self.a)
        self.db = Item(id="db", db_name="sample", display_name="db", compartment_id="c", db_version="23ai",
                       db_workload="DW", lifecycle_state="AVAILABLE", time_created=now + timedelta(seconds=38),
                       compute_model="ECPU", compute_count=2, data_storage_size_in_tbs=1, subnet_id=None,
                       is_auto_scaling_enabled=True, is_auto_scaling_for_storage_enabled=False,
                       is_mtls_connection_required=True, whitelisted_ips=None, private_endpoint=None,
                       license_model="BRING_YOUR_OWN_LICENSE", connection_urls=Item(apex_url="https://example.org/ords"))
        m.db.list_autonomous_databases.return_value = response([self.db])
        m.db.get_autonomous_database.return_value = response(self.db)
        self.work = [Item(id=op, compartment_id="c", operation_type=op, status="SUCCEEDED",
                          resources=[Item(identifier="a"), Item(identifier="db", action_type="CREATED")])
                     for op in (lake.CREATE, lake.ENABLE)]
        m.ai.list_work_requests.return_value = response(self.work)
        p = patch("pipeline.lakehouse.Workbench")
        self.ws = p.start().return_value
        self.addCleanup(p.stop)
        self.ws.workspace_status.return_value = "ACTIVE"

    def test_omission_and_plan(self):
        with zipfile.ZipFile(io.BytesIO(bundle("aidp_new"))) as archive:
            source = archive.read("main.tf").decode()
        for name in ("vector_db_id", "vector_db_admin_secret_id", "oci_database_autonomous_database"):
            self.assertNotIn(name, source)
        self.assertIn("random_password.admin.result", source)
        changes = [dict(mode="managed", address=addr, change=dict(actions=["create"], after={"is_enable_ai_feature": True}))
                   for addr in ("random_password.admin", "oci_objectstorage_bucket.demo", "oci_ai_data_platform_ai_data_platform.demo")]
        checked_plan(changes, "aidp_new")
        changes[-1]["change"]["after"]["vector_db_id"] = ""
        with self.assertRaises(ValueError):
            checked_plan(changes, "aidp_new")
        with self.assertRaises(ValueError):
            checked_plan(changes, "existing")

    def test_intermediate_and_final(self):
        self.work[1].status = "IN_PROGRESS"
        self.m.ai.list_work_request_logs.return_value = response(["COMPONENT_FAILURE"] * 4)
        with patch("pipeline.resource_manager.time.sleep") as sleep:
            sleep.side_effect = lambda _: setattr(self.work[1], "status", "SUCCEEDED")
            self.assertEqual(lake.monitor(self.m, "a")["adb"], "db")
            sleep.assert_called_once()
        self.assertEqual(len(self.m.state["ai_status"]), 6)
        self.work[1].status = "FAILED"
        with self.assertRaisesRegex(RuntimeError, "最終失敗"):
            lake.monitor(self.m, "a")
        self.assertTrue(self.m.state["recovery_required"])

    def test_unknown_or_multiple_owner(self):
        for wr in self.work:
            wr.resources.pop()
        with patch("oci.audit.AuditClient") as audit:
            audit.return_value.list_events.return_value = response([])
            self.assertIsNone(lake.automatic_db(self.m, self.a, lake.requests_for(self.m, "a")))
            with self.assertRaises(ValueError):
                lake.linked(self.m, "a")
            identity = Item(principal_id="a", caller_id=None)
            data = Item(event_name="CreateAutonomousDatabase", resource_id="db", identity=identity, response=Item(status="202"))
            audit.return_value.list_events.return_value = response([Item(event_id="proof", data=data)])
            self.assertEqual(lake.automatic_db(self.m, self.a, lake.requests_for(self.m, "a")), "db")
        other = Item(**dict(vars(self.db), id="other"))
        self.m.db.list_autonomous_databases.return_value = response([self.db, other])
        with self.assertRaisesRegex(ValueError, "複数"):
            lake.automatic_db(self.m, self.a, {})

    def test_mismatch_and_taint(self):
        self.db.is_auto_scaling_enabled = False
        with self.assertRaisesRegex(ValueError, "実測値"):
            lake.monitor(self.m, "a")
        with self.assertRaisesRegex(ValueError, "tainted"):
            inspect_state(self.m, {"resources": [dict(mode="managed", instances=[{"status": "tainted"}])]})

    def test_existing_and_response_loss(self):
        m = self.m
        m.cfg.update(lakehouse_mode="existing", existing_adb_id="db")
        m.state.update(mode="existing", existing_adb_id="db", db_before=["db"], existing_settings=lake.measured(self.db))
        m.ai.list_ai_data_platforms.side_effect = [response([]), response([self.a])]
        m.ai.create_ai_data_platform.side_effect = TimeoutError("secret")
        with self.assertRaises(RuntimeError) as failure:
            lake.attach_existing(m, "secret")
        self.assertNotIn("secret", str(failure.exception))
        self.assertEqual(lake.attach_existing(m, "secret"), "a")
        m.ai.create_ai_data_platform.assert_called_once()
        self.assertEqual(m.ai.create_ai_data_platform.call_args.args[0].vector_db_id, "db")
        self.assertNotIn("secret", json.dumps(m.state))
        m.state.update(apply_job="ok", apply_started=True)
        with patch("pipeline.cleanup.inspect_state", return_value=({"bucket": "b"}, None)), patch("pipeline.cleanup.live"):
            with self.assertRaisesRegex(ValueError, "切離し"):
                cleanup.inventory(m)
        m.ai.delete_ai_data_platform.assert_not_called()

    def test_cascade_guard(self):
        m = self.m
        m.cfg["alh_retention"] = "delete"
        m.state.update(apply_started=True, apply_job="ok")
        with patch("pipeline.cleanup.inspect_state", return_value=({"aidp": "a", "bucket": "b"}, "secret")), \
                patch("pipeline.cleanup.live"), patch("pipeline.cleanup.objects", return_value={}):
            with self.assertRaisesRegex(ValueError, "所有証跡"):
                cleanup.preview(m)
            lake.monitor(m, "a")
            m.cfg.update(region="r", compartment_id="c", namespace="n")
            result = cleanup.preview(m)
            self.assertEqual(result["削除対象OCID"]["adb"], "db")
            self.assertIn("専用 Lakehouse", result["連動削除"])
            self.a.ai_feature_status = "DISABLED"
            with self.assertRaisesRegex(ValueError, "関連"):
                cleanup.destroy(m, result["承認コード"], lambda _: None)
            m.job.assert_not_called()
            m.db.delete_autonomous_database.assert_not_called()

    def test_no_resubmit_after_timeout(self):
        m = self.m
        m.state["orm_job"] = {"operation": "APPLY", "token": "t", "id": "job"}
        m.rm.get_job.side_effect = [TimeoutError(), response(Item(id="job", stack_id=m.stack,
                                                                   operation="APPLY", lifecycle_state="SUCCEEDED"))]
        with self.assertRaises(TimeoutError):
            Manager.job(m, "APPLY")
        self.assertEqual(Manager.job(m, "APPLY"), "job")
        m.rm.create_job.assert_not_called()

    def test_wallet_and_spark_boundary(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("tnsnames.ora", "sample_low = (protocol=tcps)(port=1522)(ssl_server_dn_match=yes)")
            z.writestr("ewallet.pem", "dummy")
            z.writestr("../escape", "untrusted")
        client = self.m.db
        client.generate_autonomous_database_wallet.return_value = response(Item(content=archive.getvalue()))
        state = {"instance": "a" * 32}
        with tempfile.TemporaryDirectory() as root, patch("pathlib.Path.home", return_value=Path(root).resolve()), \
                patch("pipeline.passwords.prepare", return_value=["wallet-pass"]):
            settings = wallet.prepare(client, self.db, state, lambda: None)
            self.assertEqual(settings, wallet.prepare(client, self.db, state, lambda: None))
            self.assertNotIn("wallet-pass", json.dumps(state))
            self.assertEqual(client.generate_autonomous_database_wallet.call_args.args[1].generate_type, "SINGLE")
            path = Path(settings["wallet_location"])
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
            self.assertTrue(all(f.stat().st_mode & 0o777 == 0o600 for f in path.iterdir()))
            self.assertFalse((path.parent / "escape").exists())
            cfg = {"dsn": "sample_low", "_client_connect": settings, "aidp": "a"}
            self.assertIn("set cloudconfig", oracle.login(cfg, "ADMIN", "dummy"))
            for mode in ("CATALOG", "JDBC"):
                cfg["spark_mtls"] = dict(mode=mode, wallet_dir=str(path))
                with self.assertRaises(ValueError):
                    publish.spark_target(cfg, self.db)
            wallet.remove(state)
            self.assertFalse(path.exists())

    def test_existing_stops_before_schema(self):
        from pipeline.cloud import real_run
        from pipeline.spec import ROOT, specification
        from pipeline.workbench import compute_config

        spec = specification(ROOT / "specs/renewal.json")
        cfg = dict(self.m.cfg, region="r", compartment_id="c", namespace="n", shape="test", spark_version="3",
                   credential_name="test", credential_key="key", existing_adb_id="db", lakehouse_mode="existing")
        state = dict(mode="existing", approved_endpoint=cfg["aidp_endpoint"], approved_compute=compute_config(cfg))
        infra = {"aidp": "a", "adb": "db", "apex_url": "https://example.org/ords"}
        with patch("pipeline.cloud.provisioning", return_value=(infra, "secret")), \
                patch("pipeline.cloud.clients", return_value=(self.m.db, None)), \
                patch("pipeline.wallet.prepare", return_value={"dsn": "demo_low"}), \
                patch("pipeline.oracle.diagnostics", return_value={"ADMIN": True}), \
                patch("pipeline.practice.Practice.prepare_database") as schema:
            result = real_run(cfg, spec, "baseline", None, state, lambda _: None, lambda: None, lambda: None)
            self.assertFalse(result["業務書込"])
            schema.assert_not_called()
            self.assertNotIn("secret", json.dumps(result))

    def test_diagnostics_redaction(self):
        cfg = {"dsn": "db_low", "_client_connect": dict(dsn="db_low", wallet_location="/example", wallet_password="dummy")}
        state = {}
        with patch("oracledb.connect") as connect, patch("pipeline.oracle.scalar", side_effect=[
                "ADMIN", 1, 1, "26.2.2", 1, 1, 1]), patch("pipeline.oracle.sqlcl", return_value="1\nCHECK_ADMIN"):
            result = oracle.diagnostics(cfg, "dummy", state, lambda: None)
            self.assertEqual(result["APEX"], "26.2.2")
            self.assertNotIn("dummy", json.dumps(state))
            self.assertEqual(connect.call_args.kwargs["wallet_location"], "/example")

    def test_workspace_not_active(self):
        self.ws.workspace_status.return_value = "CREATING"
        with patch("pipeline.resource_manager.time.sleep", side_effect=TimeoutError()):
            with self.assertRaises(TimeoutError):
                lake.monitor(self.m, "a")
        self.assertEqual(self.m.state["ai_status"]["Workspace"], "CREATING")
        self.ws.workspace_status.return_value = "ACTIVE"
        self.assertEqual(lake.monitor(self.m, "a")["adb"], "db")
        self.m.ai.create_ai_data_platform.assert_not_called()

    def test_compute_only_jdbc_and_evidence(self):
        cfg = dict(aidp="a", dsn="sample_low", spark_mtls=dict(
            mode="JDBC", aidp="a", adb="db", wallet_dir="/opt/private/demo", checked_on="2026-12-22",
            driver="driver-proof", executor="executor-proof", write_replay="replay-proof", secure_mount="mount-proof"))
        self.assertEqual(publish.spark_target(cfg, self.db), "sample_low?TNS_ADMIN=/opt/private/demo")
        cfg["spark_mtls"]["executor"] = True
        with self.assertRaises(ValueError):
            publish.spark_target(cfg, self.db)
