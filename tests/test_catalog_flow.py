import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Item
from unittest.mock import MagicMock, patch

from pipeline import catalog, catalog_db, catalog_ops, cleanup, notebook, publish
from pipeline.spec import ROOT, specification
from pipeline.workbench import Workbench, execute_notebook


class Flow(unittest.TestCase):
    def test_permissions(self):
        c = MagicMock()
        c.fetchall.side_effect = [[("DWROLE", "YES")], [("LOAD", "CREATE SESSION"), ("DWROLE", "EXECUTE")]]
        result = catalog_db.privileges(c, "OWNER", "LOAD")
        self.assertEqual(set(result["不足"]), {"READ", "WRITE", "EXECUTE", "SELECT", "INSERT"})
        self.assertEqual(result["ロール経由"], [["DWROLE", "EXECUTE"]])
        self.assertEqual(result["デフォルトロール"], {"DWROLE": "YES"})
        self.assertEqual(len(result["SQL"]), 5)
        self.assertEqual(set(catalog_db.grants("OWNER", "READER", False)), {"CREATE SESSION", "SELECT"})
        c.execute.side_effect = RuntimeError("private")
        unknown = catalog_db.privileges(c, "OWNER", "LOAD")
        self.assertTrue(unknown["未確認"])
        self.assertFalse(unknown["SQL"])
        self.assertNotIn("private", str(unknown))

    def test_grant_drift(self):
        state = {"instance": "abc"}
        cfg = {"aidp": "a"}
        plan = {"投入": {"SQL": ["first"]}}
        with patch.object(catalog_db, "inspect", return_value=plan), patch.object(catalog_db, "install") as apply:
            code = catalog_db.setup(None, cfg, state, lambda: None, None)["承認コード"]
            plan["投入"]["SQL"] = ["second"]
            with self.assertRaises(ValueError):
                catalog_db.setup(None, cfg, state, lambda: None, code)
            apply.assert_not_called()

    def test_evidence_and_notebook(self):
        scope = dict(aidp="a", adb="db", key="k", user="D_DEMO_LOAD", schema="D_DEMO_OWNER",
                     table="DEMO_STAGE", operation="append", catalog="lake", checked_on="2025-01-01")
        cfg = dict(demo_id="demo", aidp="a", adb="db", catalog_checks={"k": scope},
                   spark_routes={"write": dict(kind="dedicated_catalog", key="k", publish="admin_plsql")})
        state = {"catalog_db": dict(installed=True, adb="db", marker="a"*32)}
        candidate = dict(key="k", name="lake", active="ACTIVE", refresh="SUCCESS", linked=True, limited=True,
                         visible={"tables": ["DEMO_STAGE"]}, read=True, write=False)
        report = {"候補": [candidate]}
        stage = catalog.target(cfg, state, report, "v")
        for field in ("aidp", "adb", "user", "table", "schema", "key", "operation"):
            with patch.dict(scope, {field: "other"}), self.assertRaises(ValueError):
                catalog.target(cfg, state, report, "v")
        with patch.dict(cfg["spark_routes"]["write"], kind="auto_catalog"), self.assertRaises(ValueError):
            catalog.target(cfg, state, report, "v")
        spec = specification(ROOT / "specs/renewal.json")
        cfg.update(spec, namespace="ns", bucket="test", _catalog_stage=stage)
        doc = notebook.render(cfg, "v", "baseline")
        cell = "".join(doc["cells"][-1]["source"])
        compile(cell, "<notebook>", "exec")
        self.assertNotIn("TNS_ADMIN", cell)
        self.assertNotIn("password", cell)
        self.assertNotIn("COPY_DATA", cell)
        self.assertIn(stage["table"], cell)

    def test_par_exception(self):
        m = MagicMock()
        m.store.base_client.endpoint = "https://example.org"
        par = Item(id="id", access_uri="/p/private")
        m.store.create_preauthenticated_request.return_value.data = par
        m.store.list_preauthenticated_requests.return_value = Item(data=[], headers={})
        record = dict(id="request", object="one.csv")
        with patch.object(catalog_ops, "bucket", return_value=("ns", "bucket")):
            for err in (RuntimeError, KeyboardInterrupt):
                with self.assertRaises(err):
                    catalog_ops.with_par(m, record, MagicMock(side_effect=err()))
                self.assertFalse(record["pending"])
                self.assertNotIn("private", json.dumps(record))
                self.assertEqual(m.store.delete_preauthenticated_request.call_args.args, ("ns", "bucket", "id"))
            m.store.delete_preauthenticated_request.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                catalog_ops.with_par(m, record, MagicMock())
            self.assertTrue(record["pending"])

    def test_stop_after_failure_and_resume(self):
        wb = Workbench(dict(demo_id="demo", aidp_endpoint="https://example.org"), "a", None)
        wb.ws = "/workspaces/ws"
        state = dict(workspace="ws", cluster="dedicated", owned_spark="dedicated")
        def prepare(*_):
            state["stop_spark"] = "dedicated"
            return "dedicated"
        wb.prepare = MagicMock(side_effect=prepare)
        wb.submit = MagicMock(side_effect=RuntimeError("task"))
        info = dict(key="dedicated", displayName="demo")
        wb.api = MagicMock(side_effect=[dict(info, state="ACTIVE"), {}, dict(info, state="STOPPED")])
        with patch("pipeline.workbench.time.sleep"), self.assertRaisesRegex(RuntimeError, "task"):
            execute_notebook(wb, {}, "v", state, lambda: None)
        self.assertEqual(state["spark_status"], "STOPPED")
        self.assertEqual(wb.api.call_args_list[1].args, ("POST", "/workspaces/ws/clusters/dedicated/actions/stop"))
        wb.submit.side_effect = None
        wb.submit.return_value = "completed"
        wb.api.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            execute_notebook(wb, {}, "v", state, lambda: None)
        self.assertIn("stop_spark", state)
        wb.api.side_effect = [dict(info, state="STOPPED")]
        self.assertEqual(execute_notebook(wb, {}, "v", state, lambda: None), "completed")
        self.assertEqual(wb.submit.call_count, 2)
        state["stop_spark"] = "shared"
        with self.assertRaises(ValueError):
            wb.ensure_stopped(state, lambda: None)
        with self.assertRaises(ValueError):
            cleanup.retention(Item(state=state))

    def test_request_timeout(self):
        wb = Workbench(dict(demo_id="demo", aidp_endpoint="https://example.org"), "a", None)
        wb.api = MagicMock(side_effect=[TimeoutError(), {"key": "result"}])
        state = {}
        args = (state, lambda: None, "sending_run", "/jobRuns", {"jobKey": "job"})
        with self.assertRaises(TimeoutError):
            wb.tracked_post(*args)
        self.assertEqual(wb.tracked_post(*args), "result")
        self.assertEqual(wb.api.call_args_list[0], wb.api.call_args_list[1])
        state["sending_run"]["at"] = 0
        with self.assertRaises(ValueError):
            wb.tracked_post(*args)
        self.assertEqual(wb.api.call_count, 2)

    def test_setup_objects(self):
        cfg = dict(demo_id="demo", adb="db")
        c = MagicMock()
        state = {}
        with patch.object(catalog_db.passwords, "prepare", return_value=["dummy"]*3), \
                patch.object(catalog_db, "identity", return_value=[1, "NONE"]), \
                patch.object(catalog_db, "structure", return_value=True), \
                patch.object(catalog_db.oracle, "scalar", return_value=0):
            catalog_db.install(c, cfg, state, lambda: None, {"投入": {"SQL": ["grant create session to D_DEMO_LOAD"]}})
        sql = [x.args[0].lower() for x in c.execute.call_args_list]
        self.assertEqual(len([x for x in sql if x.startswith("create table d_demo_owner.")]), 5)
        self.assertTrue(state["catalog_db"]["installed"])
        self.assertFalse(any("grant insert" in x for x in sql))

    def test_publish_rollback(self):
        with patch("oracledb.connect") as connect, patch("pipeline.oracle.sqlcl", return_value="ALH_CHECK_0_0_0"):
            conn = connect.return_value.__enter__.return_value
            c = conn.cursor.return_value
            c.fetchall.return_value = []
            c.callproc.side_effect = RuntimeError()
            args = (dict(dsn="alias"), "dummy", "OWNER", "a"*32, "b"*24, {})
            with self.assertRaises(RuntimeError):
                catalog_db.publish(*args)
            conn.rollback.assert_called_once()
            conn.commit.assert_not_called()
            c.callproc.side_effect = None
            catalog_db.publish(*args)
            conn.commit.assert_called_once()


class SparkCatalog(unittest.TestCase):
    def test_append_replay_collision_and_empty(self):
        from pyspark.sql import SparkSession
        spark = (SparkSession.builder.master("local[2]").appName("catalog")
                 .config("spark.sql.shuffle.partitions", 2).config("spark.ui.enabled", "false").getOrCreate())
        try:
            with tempfile.TemporaryDirectory() as tmp:
                table = "stage_" + Path(tmp).name
                spark.sql(f"CREATE TABLE {table} (BATCH_ID STRING, KIND STRING, DETAIL_ID STRING, V BIGINT) USING PARQUET LOCATION '{tmp}/stage'")
                first = spark.createDataFrame([("b", "E", "1", 10)], spark.table(table).schema)
                self.assertEqual(publish.catalog_append(spark, table, first, "b"), "APPEND")
                full = spark.createDataFrame([("b", "E", "1", 10), ("b", "E", "2", 20)], first.schema)
                self.assertEqual(publish.catalog_append(spark, table, full, "b"), "APPEND")
                self.assertEqual(publish.catalog_append(spark, table, full, "b"), "SKIP")
                conflict = spark.createDataFrame([("b", "E", "1", 11)], first.schema)
                with self.assertRaises(ValueError):
                    publish.catalog_append(spark, table, conflict, "b")
                self.assertEqual(publish.catalog_append(spark, table, full.limit(0), "empty"), "SKIP")
                self.assertEqual(spark.table(table).count(), 2)
                spark.sql(f"DROP TABLE {table}")
                schema = "BATCH_ID STRING, KIND STRING, ALERT_ID STRING, DETAIL_ID STRING, ENTITY_NAME STRING, REASON STRING, METRIC_VALUE BIGINT, DETAIL_COUNT BIGINT"
                spark.sql(f"CREATE TABLE {table} ({schema}) USING PARQUET LOCATION '{tmp}/full'")
                spark.sql(f"insert into {table} values ('known','K',null,'known',null,null,null,null)")
                spark.sql("select 'x' alert_id, 'd' detail_id, 'n' entity_name, 'r' reason, 1 metric_value").write.parquet(tmp+"/evidence")
                spark.sql("select 'x' alert_id, 'n' entity_name, 1 total_value, 1 detail_count").write.parquet(tmp+"/alerts")
                publish.stage_catalog(spark, tmp, table, "batch", "snapshot", "known")
                self.assertEqual(spark.table(table).count(), 4)
                spark.sql(f"DROP TABLE {table}")
        finally:
            spark.stop()


class CatalogRuntime(unittest.TestCase):
    def test_real_run_uses_catalog_without_spark_wallet_or_credential(self):
        from contextlib import ExitStack
        from pipeline import cloud
        from pipeline.workbench import compute_config
        from pipeline.resource_manager import fingerprint

        cfg = dict(aidp_ai=True, demo_id="demo", compartment_id="c", namespace="n", platform="oci",
                   profile="test", region="region", aidp_endpoint="https://example.org", shape="size",
                   spark_version="version", spark_routes={"write": {"kind": "dedicated_catalog", "key": "k"}})
        spec = specification(ROOT / "specs/renewal.json")
        state = dict(mode="aidp_new", action="run", approved_compute=compute_config(cfg),
                     approved_endpoint=cfg["aidp_endpoint"], resource_ids={"aidp": "a"}, observed_db={"id": "db"},
                     db_before=[], db_link=dict(adb="db", aidp="a", proof="audit"), instance="x")
        state["run_signature"] = fingerprint([cfg, spec, "baseline", state["resource_ids"], state["observed_db"]])
        db = MagicMock()
        db.get_autonomous_database.return_value.data = Item(id="db", compartment_id="c", compute_count=2,
            is_mtls_connection_required=True, data_storage_size_in_gbs=1024)
        infra = dict(adb="db", aidp="a", bucket="bucket", apex_url="https://example.org/ords")
        events = []
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            def mock(name, **kw):
                return stack.enter_context(patch(name, **kw))
            mock("pipeline.cloud.provisioning", return_value=(infra, "dummy"))
            mock("pipeline.cloud.clients", return_value=(db, None))
            mock("pipeline.wallet.prepare", return_value={"dsn": "local_only", "wallet_password": "private"})
            mock("pipeline.oracle.diagnostics", return_value={})
            mock("oracledb.connect")
            mock("pipeline.catalog_db.inspect", return_value={"構築": [], "投入": {}})
            mock("pipeline.catalog.target", return_value=dict(table="t", batch="b", marker="m", scope={}))
            mock("pipeline.passwords.prepare", return_value=["app", "viewer"])
            wb = mock("pipeline.cloud.Workbench").return_value
            wb.catalog_review.return_value = {"経路": {"write": {"方式": "dedicated_catalog", "証跡あり": False}}}
            mock("pipeline.practice.Practice.prepare_database", return_value=("26.2", 1))
            mock("pipeline.cloud.execute_notebook", side_effect=lambda *_: events.append("spark") or "job")
            mock("pipeline.catalog_db.publish", side_effect=lambda *_: events.append("publish"))
            mock("pipeline.practice.Practice.deploy", return_value=1)
            mock("pipeline.practice.Practice.verify_database", return_value={})
            mock("pipeline.practice.Practice.verify_screen")
            mock("pipeline.cloud.write_slides", return_value="slides")
            result = cloud.real_run(cfg, spec, "baseline", Path(tmp), state, lambda _: None, lambda: None, lambda: None)
            self.assertEqual(events, ["spark", "publish"])
            self.assertEqual(result["transfer"], "外部カタログ")
            wb.select.assert_not_called()
            text = (Path(tmp) / "renewal.ipynb").read_text()
            self.assertNotIn("private", text)
            self.assertNotIn("local_only", text)
            self.assertTrue(state["catalog_trial"]["published"])
