import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace as Item
from unittest.mock import patch

from pipeline.cloud import execute
from pipeline.resource_manager import KINDS, bundle, config_hash
from pipeline.spec import ROOT, read, specification


def response(data):
    return Item(data=data, headers={"etag": "stack-etag"})


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enter(tempfile.TemporaryDirectory()))
        self.cfg = dict(read(ROOT / "env/oci.json"), compartment_id="compartment", namespace="ns",
                        allowed_clients=["192.0.2.1/32"])
        self.env = self.root / "env.json"
        self.env.write_text(json.dumps(self.cfg))
        self.spec = specification(ROOT / "specs/renewal.json")
        self.progress = self.root / "oci/renewdemo/progress.json"
        self.enter(patch("oci.config.from_file", return_value={}))
        self.rm = self.enter(patch("oci.resource_manager.ResourceManagerClient")).return_value
        self.ai = self.enter(patch("oci.ai_data_platform.AiDataPlatformClient")).return_value
        self.db = self.enter(patch("oci.database.DatabaseClient")).return_value
        self.store = self.enter(patch("oci.object_storage.ObjectStorageClient")).return_value
        self.stack = None
        self.rm.list_stacks.side_effect = lambda **kw: response([self.stack] if self.stack else [])
        self.rm.create_stack.side_effect = self.create
        self.rm.get_stack.side_effect = lambda key: response(self.stack)
        self.rm.get_stack_tf_config.return_value = response(Item(content=bundle()))
        self.rm.delete_stack.side_effect = self.remove
        self.rm.create_job.side_effect = self.job
        self.rm.get_job.side_effect = lambda key: response(
            Item(id=key, operation=key, stack_id="stack", lifecycle_state="SUCCEEDED")
        )
        changes = [{"address": name + ".demo", "mode": "managed",
                    "change": {"actions": ["create"], "after": {}}} for name in KINDS]
        changes.append(dict(changes[0], address="random_password.admin"))
        self.rm.get_job_tf_plan.return_value = response(Item(content=json.dumps({"resource_changes": changes})))
        self.rm.get_stack_tf_state.side_effect = lambda key: response(Item(content=json.dumps(self.tf)))
        self.events = []
        self.files = {}
        self.store.list_objects.side_effect = lambda *args, **kw: response(Item(
            objects=[Item(name=k, etag=v) for k, v in self.files.items()], next_start_with=None))
        self.store.delete_object.side_effect = self.remove_object
        self.store.list_multipart_uploads.return_value = response([])
        self.store.list_preauthenticated_requests.return_value = response([])
        self.store.list_buckets.return_value = response([])
        self.ai.list_ai_data_platforms.return_value = response(Item(items=[]))
        self.db.list_autonomous_databases.return_value = response([])

    def enter(self, context):
        result = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return result

    def create(self, details, **kwargs):
        self.stack = Item(id="stack", lifecycle_state="ACTIVE", compartment_id="compartment",
                          display_name="renewdemo", freeform_tags=details.freeform_tags, variables=details.variables)
        attrs = dict(compartment_id="compartment", freeform_tags=details.freeform_tags,
                     name="renewdemo-demo", namespace="ns", bucket_id="bucket")
        self.tf = {
            "version": 4,
            "resources": [{"mode": "managed", "type": kind, "name": "demo",
                           "instances": [{"attributes": dict(attrs, id=key)}]} for kind, key in KINDS.items()],
            "outputs": {key: {"value": key} for key in ("bucket", "aidp", "adb", "apex_url")},
        }
        self.tf["resources"].append({
            "mode": "managed", "type": "random_password", "name": "admin",
            "instances": [{"attributes": {"result": "test-only-ADMIN-value",
                                           "keepers": {"instance": details.variables["demo_instance"]}}}],
        })
        self.tf["outputs"]["bucket"]["value"] = "renewdemo-demo"
        self.ai.get_ai_data_platform.return_value = response(Item(id="aidp", **attrs))
        self.db.get_autonomous_database.return_value = response(Item(id="adb", **attrs))
        self.store.get_bucket.return_value = response(Item(
            id="bucket", versioning="Disabled", replication_enabled=False, **attrs))
        return response(self.stack)

    def job(self, request, **kwargs):
        detail = request.job_operation_details
        self.events.append(detail.operation)
        if detail.operation == "APPLY":
            self.assertEqual(detail.execution_plan_job_id, "PLAN")
        if detail.operation == "DESTROY":
            self.assertFalse(self.files)
            self.tf["resources"] = []
        return response(Item(id=detail.operation))

    def remove(self, key, if_match):
        self.assertEqual((key, if_match), ("stack", "stack-etag"))
        self.events.append("DELETE STACK")
        self.stack = None

    def remove_object(self, ns, bucket, key, if_match):
        self.assertEqual(self.files.pop(key), if_match)
        self.events.append("DELETE OBJECT")

    def cli(self, action, approve=None):
        return execute(Namespace(action=action, env=str(self.env), spec=str(ROOT / "specs/renewal.json"),
                                 state=self.root, scenario="baseline", approve=approve), self.spec)

    def setup_demo(self):
        initial = self.cli("plan")["承認コード"]
        self.rm.create_stack.assert_not_called()
        code = self.cli("plan", initial)["承認コード"]
        with self.assertRaises(ValueError):
            self.cli("apply", "invalid")
        self.cli("apply", code)
        state = read(self.progress)
        state["runs"] = ["run1"]
        self.progress.write_text(json.dumps(state))
        self.files["runs/run1/gold/part.parquet"] = "etag"

    def test_lifecycle(self):
        self.setup_demo()
        plan = self.cli("destroy-plan")
        self.assertEqual(self.events, ["PLAN", "APPLY"])
        with self.assertRaises(ValueError):
            self.cli("destroy")
        self.assertEqual(self.cli("destroy", plan["承認コード"])["Stack削除済み"], "stack")
        self.assertEqual(self.events, ["PLAN", "APPLY", "DELETE OBJECT", "DESTROY", "DELETE STACK"])
        self.assertEqual(self.rm.create_stack.call_count, 1)
        self.assertTrue(self.cli("status")["deleted"])

    def test_changed_object_and_foreign_object(self):
        self.setup_demo()
        code = self.cli("destroy-plan")["承認コード"]
        self.files["runs/run1/gold/part.parquet"] = "changed"
        with self.assertRaises(SystemExit):
            self.cli("destroy", code)
        self.files["unrelated"] = "other"
        with self.assertRaises(SystemExit):
            self.cli("destroy-plan")
        self.assertEqual(self.events, ["PLAN", "APPLY"])

    def test_other_stack_resource(self):
        self.setup_demo()
        self.tf["resources"].append(dict(self.tf["resources"][0], name="foreign"))
        with self.assertRaises(SystemExit):
            self.cli("destroy-plan")
        self.rm.delete_stack.assert_not_called()

    def test_recheck_before_stack_removal(self):
        self.setup_demo()
        code = self.cli("destroy-plan")["承認コード"]
        self.db.list_autonomous_databases.side_effect = RuntimeError("permission")
        with self.assertRaises(SystemExit):
            self.cli("destroy", code)
        self.rm.delete_stack.assert_not_called()
        self.db.list_autonomous_databases.side_effect = None
        self.cli("resume")
        self.assertEqual(self.events.count("DESTROY"), 1)
        self.assertEqual(self.events[-1], "DELETE STACK")

    def test_immutable_zip(self):
        self.assertEqual(config_hash(bundle()), config_hash(bundle()))
        self.assertNotIn(b"env/oci.local", bundle())

    def test_cancel_before_data_cleanup(self):
        self.setup_demo()
        state = read(self.progress)
        state.update(workspace="ws", pending_run="run-key", cluster="compute", jobs={"nb": "key"},
                     notebooks=["/Workspace/nb.ipynb"])
        self.progress.write_text(json.dumps(state))
        code = self.cli("destroy-plan")["承認コード"]
        with patch("pipeline.cleanup.Workbench") as workbench, patch("oci.signer.Signer"):
            with patch("oci.config.from_file", return_value=dict(
                tenancy="t", user="u", fingerprint="f", key_file="test"
            )):
                statuses = iter(["RUNNING", "CANCELED"])

                def api(method, path, *args):
                    if method == "GET":
                        return {"state": {"status": next(statuses)}}
                    self.events.append(method + " " + path)

                workbench.return_value.api.side_effect = api
                self.cli("destroy", code)
        self.assertEqual(self.events[2], "POST /workspaces/ws/jobRuns/run-key/actions/cancel")
        self.assertIn("DELETE /workspaces/ws/jobs/key", self.events)
        self.assertEqual(self.events[-4:], ["DELETE /workspaces/ws/clusters/compute", "DELETE OBJECT",
                                            "DESTROY", "DELETE STACK"])

    def test_plan_only_stack(self):
        initial = self.cli("plan")["承認コード"]
        self.cli("plan", initial)
        self.rm.list_jobs.return_value = response([Item(operation="PLAN")])
        plan = self.cli("destroy-plan")
        self.cli("destroy", plan["承認コード"])
        self.assertEqual(self.events, ["PLAN", "DELETE STACK"])

    def test_wrong_owner(self):
        self.setup_demo()
        self.ai.get_ai_data_platform.return_value.data.freeform_tags = {}
        with self.assertRaises(SystemExit):
            self.cli("destroy-plan")
        self.assertEqual(self.events, ["PLAN", "APPLY"])

    def test_agent_approval(self):
        self.cfg["agent"] = dict(pathInfo="/demo", shape="shape", model="model", destination="region")
        self.env.write_text(json.dumps(self.cfg))
        diagram = {"nodes": {"s": dict(key="s", type="START_NODE"), "a": dict(key="a", type="AGENT")},
                   "edges": {"e": dict(key="e", srcNodeId="s", srcNodeOutput="out",
                                       destNodeId="a", destNodeInput="in")}}
        self.spec["design"] = {"ai": {"canvas": diagram}}
        self.rm.get_stack_tf_config.return_value = response(Item(content=bundle("aidp_new")))
        changes = [{"address": addr, "mode": "managed", "change": {"actions": ["create"],
                    "after": {"is_enable_ai_feature": True} if addr.startswith("oci_ai_") else {}}}
                   for addr in ("oci_objectstorage_bucket.demo", "oci_ai_data_platform_ai_data_platform.demo",
                                "random_password.admin")]
        self.rm.get_job_tf_plan.return_value = response(Item(content=json.dumps({"resource_changes": changes})))
        plan = self.cli("plan")
        self.assertEqual(plan["Lakehouse 方式"], "aidp_new")
        self.assertEqual(plan["AI Agent"]["type"], "CANVAS")
        code = self.cli("plan", plan["承認コード"])["承認コード"]
        self.assertEqual(self.stack.variables["enable_agent"], "true")
        diagram["nodes"]["a"]["name"] = "changed"
        with self.assertRaises(SystemExit):
            self.cli("apply", code)
        self.assertEqual(self.events, ["PLAN"])

    def test_password_notice_and_memory_only(self):
        from pipeline.resource_manager import Manager

        preview = self.cli("plan")
        plan = self.cli("plan", preview["承認コード"])
        for result in (preview, plan):
            self.assertIn("Terraform State", result["認証情報の注意"])
            self.assertIn("ADMIN", result["認証情報の注意"])
        result = self.cli("apply", plan["承認コード"])
        state = read(self.progress)
        manager = Manager(self.cfg, state, lambda: None)
        public, admin = manager.outputs(include_admin=True)
        self.assertEqual(admin, "test-only-ADMIN-value")
        self.assertEqual(result, public)
        self.assertNotIn(admin, json.dumps([public, self.stack.variables, state, self.cli("destroy-plan")]))
        self.tf["resources"][-1]["instances"][0]["attributes"]["keepers"]["instance"] = "other"
        with self.assertRaises(ValueError):
            manager.outputs(include_admin=True)

    def test_password_only_partial_apply(self):
        self.setup_demo()
        state = read(self.progress)
        state.pop("apply_job")
        state.pop("resource_ids")
        self.progress.write_text(json.dumps(state))
        self.tf["resources"] = self.tf["resources"][-1:]
        self.files.clear()  # バケットが作成される前に失敗
        plan = self.cli("destroy-plan")
        self.assertTrue(plan["State の ADMIN 生成記録"])
        self.cli("destroy", plan["承認コード"])
        self.assertEqual(self.events[-2:], ["DESTROY", "DELETE STACK"])

    def test_remove_local_only_after_stack(self):
        self.setup_demo()
        state = read(self.progress)
        state["local_accounts"] = ["AIDP_DEMO", "DEMO_VIEWER"]
        self.progress.write_text(json.dumps(state))
        plan = self.cli("destroy-plan")
        self.assertEqual(plan["削除する端末の資格情報"]["アカウント"], state["local_accounts"])
        with patch("pipeline.passwords.remove", side_effect=[RuntimeError("secret-example"), None]) as remove:
            with self.assertRaises(SystemExit):
                self.cli("destroy", plan["承認コード"])
            self.assertEqual(self.events[-1], "DELETE STACK")
            self.assertNotIn("secret-example", self.progress.read_text())
            self.cli("resume")
            self.assertEqual(remove.call_count, 2)
        self.assertEqual(self.events.count("DESTROY"), 1)

    def test_standard_run_uses_par_after_notebook(self):
        self.setup_demo()
        self.tf["outputs"]["apex_url"]["value"] = "https://example.org/ords"
        self.db.get_autonomous_database.return_value.data.compute_count = 2
        self.db.get_autonomous_database.return_value.data.data_storage_size_in_gbs = 20
        self.db.get_autonomous_database.return_value.data.connection_strings = Item(
            profiles=[Item(value="demo-low", tls_authentication="SERVER", consumer_group="LOW")])
        self.enter(patch("pipeline.cloud.clients", return_value=(self.db, object())))
        wb = self.enter(patch("pipeline.cloud.Workbench")).return_value
        self.enter(patch("pipeline.passwords.prepare", return_value=["loader-secret", "viewer-secret"]))
        self.enter(patch("pipeline.practice.Practice.prepare_database", return_value=("26.2", 1)))
        self.enter(patch("pipeline.cloud.execute_notebook", side_effect=lambda *_: self.events.append("job") or "id"))
        transfer = self.enter(patch("pipeline.gold_transfer.transfer", side_effect=lambda *_: self.events.append("copy")))
        self.enter(patch("pipeline.practice.Practice.deploy", return_value=1))
        self.enter(patch("pipeline.practice.Practice.verify_database", return_value={}))
        self.enter(patch("pipeline.practice.Practice.verify_screen"))
        self.enter(patch("pipeline.cloud.write_slides", return_value="slides"))
        result = self.cli("run")
        self.assertEqual(result["transfer"], "PAR / COPY_DATA")
        self.assertEqual(self.events[-2:], ["job", "copy"])
        self.assertEqual(transfer.call_args.args[2], "loader-secret")
        wb.select.assert_not_called()
        nb = (self.progress.parent / "renewal.ipynb").read_text()
        for marker in ("demo-low", "loader-secret", "viewer-secret", "aidputils", "jdbc"):
            self.assertNotIn(marker, nb)
        self.assertIn("stage_gold_parquet", nb)
        self.assertNotIn("loader-secret", self.progress.read_text())

    def test_pending_gold_blocks_destroy_and_run(self):
        self.setup_demo()
        state = read(self.progress)
        state["gold_par"] = {"pending": True}
        self.progress.write_text(json.dumps(state))
        for action in ("run", "destroy-plan", "destroy", "probe-copy"):
            with self.assertRaisesRegex(ValueError, "Gold PAR"):
                self.cli(action)
        self.assertTrue(self.cli("status")["gold_par"]["pending"])

    def test_run_resume_reuses_credentials(self):
        self.setup_demo()
        self.db.get_autonomous_database.return_value.data.connection_strings = Item(
            profiles=[Item(value="demo-low", tls_authentication="SERVER", consumer_group="LOW")])
        self.enter(patch("pipeline.cloud.clients", return_value=(self.db, object())))
        wb = self.enter(patch("pipeline.cloud.Workbench")).return_value
        execute = self.enter(patch("pipeline.cloud.execute_notebook", side_effect=[RuntimeError("stop after credential"), RuntimeError("unexpected retry")]))
        store = self.enter(patch("pipeline.passwords.backend")).return_value
        items = {}
        store.get_password.side_effect = lambda name, user: items.get((name, user))
        store.set_password.side_effect = lambda name, user, value: items.__setitem__((name, user), value)
        prepare = self.enter(patch("pipeline.practice.Practice.prepare_database", return_value=("26.2", 1)))
        with self.assertRaisesRegex(SystemExit, "stop after credential"):
            self.cli("run")
        with self.assertRaisesRegex(SystemExit, "前回の失敗原因"):
            self.cli("resume")
        wb.select.assert_not_called()
        execute.assert_called_once()
        expected = ("test-only-ADMIN-value", *items.values())
        self.assertEqual(len(items), 2)
        self.assertEqual([call.args[1:] for call in prepare.call_args_list], [expected, expected])
        for value in expected:
            self.assertNotIn(value, self.progress.read_text())

    def test_ai_apply_resumes_only_monitor(self):
        self.cfg["agent"] = dict(pathInfo="/demo", shape="shape", model="model", destination="region")
        self.cfg.pop("allowed_clients")
        self.env.write_text(json.dumps(self.cfg))
        self.spec["design"] = {"ai": {"canvas": {
            "nodes": {"s": dict(key="s", type="START_NODE"), "a": dict(key="a", type="AGENT")},
            "edges": {"e": dict(key="e", srcNodeId="s", srcNodeOutput="out", destNodeId="a", destNodeInput="in")}}}}
        self.rm.get_stack_tf_config.return_value = response(Item(content=bundle("aidp_new")))
        changes = [dict(mode="managed", address=addr, change=dict(actions=["create"], after={"is_enable_ai_feature": True}))
                   for addr in ("oci_objectstorage_bucket.demo", "oci_ai_data_platform_ai_data_platform.demo",
                                "random_password.admin")]
        self.rm.get_job_tf_plan.return_value = response(Item(content=json.dumps({"resource_changes": changes})))
        initial = self.cli("plan")
        self.assertIn("230", initial["課金範囲"])
        self.assertIn("BYOL", initial["確認事項"])
        plan = self.cli("plan", initial["承認コード"])
        self.tf["resources"] = [r for r in self.tf["resources"] if r["type"] != "oci_database_autonomous_database"]
        self.tf["outputs"] = {k: self.tf["outputs"][k] for k in ("aidp", "bucket")}

        def monitor(manager, *args):
            manager.state.update(ai_status={"AI": "READY"}, observed_db={"tb": 1})
            return {"adb": "new", "apex_url": "https://example.org/ords"}

        with patch("pipeline.lakehouse.monitor", side_effect=TimeoutError()):
            with self.assertRaises(SystemExit):
                self.cli("apply", plan["承認コード"])
        with patch("pipeline.lakehouse.monitor", side_effect=monitor):
            self.assertEqual(self.cli("resume")["adb"], "new")
            self.assertEqual(self.events, ["PLAN", "APPLY"])
            run = self.cli("run")
            self.assertIn("追加実行", run)
            with patch("pipeline.cloud.clients", side_effect=TimeoutError()) as clients:
                with self.assertRaises(SystemExit):
                    self.cli("run", run["承認コード"])
                clients.assert_called_once()
        self.assertNotIn("test-only-ADMIN-value", self.progress.read_text())
