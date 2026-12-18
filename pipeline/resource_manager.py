"""デモ専用の Resource Manager スタック。Terraform state はメモリ内だけで扱う。"""
import base64
import io
import json
import time
import uuid
import zipfile

from .spec import ROOT, digest
from .workbench import compute_config

FILES = ("main.tf", ".terraform.lock.hcl")
TF_KEYS = ("region", "demo_id", "compartment_id", "namespace", "allowed_clients")
KINDS = {
    "oci_ai_data_platform_ai_data_platform": "aidp",
    "oci_database_autonomous_database": "adb",
    "oci_objectstorage_bucket": "bucket",
}


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True).encode())


def bundle():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.writestr(name, (ROOT / "infra" / name).read_bytes())
    return buf.getvalue()


def config_hash(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        if sorted(archive.namelist()) != sorted(FILES):
            raise ValueError("スタックの構成ファイルが一致しません")
        return fingerprint({name: digest(archive.read(name)) for name in FILES})


def variables(cfg, owner):
    values = {key: cfg[key] for key in TF_KEYS}
    values["allowed_clients"] = json.dumps(values["allowed_clients"])
    values["demo_instance"] = owner
    values["enable_agent"] = "true" if cfg.get("agent") else "false"
    return values


def require_approval(expected, supplied):
    if not expected or supplied != expected:
        raise ValueError("対象を再提示し、明示的な許可を得てから --approve に承認コードを指定してください")


def pages(method, *args, **kwargs):
    while True:
        response = method(*args, **kwargs)
        data = response.data
        yield from data if isinstance(data, list) else data.items
        page = response.headers.get("opc-next-page")
        if not page:
            return
        kwargs["page"] = page


def wait_until(check, message, attempts=180):
    for _ in range(attempts):
        result = check()
        if result:
            return result
        time.sleep(10)
    raise RuntimeError(message + "。resume で再確認してください")


def inspect_state(manager, tf):
    admin = None
    result = {}
    for resource in tf["resources"]:
        if resource["mode"] == "data":
            continue
        if resource["type"] == "random_password":
            if (admin is not None or resource.get("module") or resource["name"] != "admin"
                    or len(resource["instances"]) != 1):
                raise ValueError("想定外のパスワードリソースです")
            item = resource["instances"][0]
            attrs = item["attributes"]
            if ("index_key" in item or attrs.get("keepers") != {"instance": manager.state["instance"]}
                    or not isinstance(attrs.get("result"), str) or not attrs["result"]):
                raise ValueError("ADMIN の作成記録を照合できません")
            admin = attrs["result"]
            continue
        kind = KINDS.get(resource["type"])
        if (not kind or kind in result or resource.get("module") or resource["name"] != "demo"
                or len(resource["instances"]) != 1):
            raise ValueError("専用スタックの範囲外のリソースがあります")
        attributes = resource["instances"][0]["attributes"]
        if attributes["compartment_id"] != manager.compartment or any(
            attributes["freeform_tags"].get(k) != v for k, v in manager.tags.items()
        ):
            raise ValueError("Terraform state の所有情報が一致しません")
        if kind == "bucket":
            if attributes["name"] != manager.name + "-demo" or attributes["namespace"] != manager.cfg["namespace"]:
                raise ValueError("バケット名またはネームスペースが一致しません")
            result[kind] = attributes["bucket_id"]
        else:
            result[kind] = attributes["id"]
        if not result[kind]:
            raise ValueError("対象 OCID が不明です")
    return result, admin


def managed_resources(manager):
    ids, admin = inspect_state(manager, manager.tf_state())
    return bool(ids) or admin is not None


class Manager:
    def __init__(self, cfg, state, save):
        import oci

        self.cfg, self.state, self.save = cfg, state, save
        self.auth = oci.config.from_file(profile_name=cfg["profile"])
        self.auth["region"] = cfg["region"]
        self.rm = oci.resource_manager.ResourceManagerClient(self.auth)
        self.models = oci.resource_manager.models
        self.store = oci.object_storage.ObjectStorageClient(self.auth)
        self.db = oci.database.DatabaseClient(self.auth)
        self.ai = oci.ai_data_platform.AiDataPlatformClient(self.auth)
        self.compartment = cfg["compartment_id"]
        self.name = cfg["demo_id"]
        self.stack = state.get("stack_id")
        self.tags = {"DemoOwner": self.name, "DemoInstance": state["instance"]}

    def create(self):
        if self.stack:
            return
        existing = [s for s in pages(self.rm.list_stacks, compartment_id=self.compartment, display_name=self.name)
                    if s.lifecycle_state != "DELETED"]
        if existing and (len(existing) != 1 or not self.state.get("creating")
                         or (existing[0].freeform_tags or {}).get("DemoInstance") != self.state["instance"]):
            raise ValueError("同名スタックがあります。元の進捗で再開するか、新しい demo_id を指定してください")
        self.state["creating"] = True
        self.save()
        blob = bundle()
        source = self.models.CreateZipUploadConfigSourceDetails(
            zip_file_base64_encoded=base64.b64encode(blob).decode()
        )
        details = self.models.CreateStackDetails(
            compartment_id=self.compartment, display_name=self.name, freeform_tags=self.tags,
            terraform_version="1.5.x", config_source=source, variables=variables(self.cfg, self.state["instance"]),
        )
        if existing:
            self.stack = existing[0].id
        else:
            self.stack = self.rm.create_stack(details, opc_retry_token=self.state["instance"]).data.id
        self.state.update(stack_id=self.stack, config_hash=config_hash(blob),
                          variables_hash=fingerprint(details.variables))
        self.state.pop("creating")
        self.state.pop("stack_approval", None)
        self.save()

    def check(self):
        if not self.stack:
            raise ValueError("このデモに紐づくスタックがありません")

        def ready():
            response = self.rm.get_stack(self.stack)
            return response if response.data.lifecycle_state != "CREATING" else None

        response = wait_until(ready, "スタックの作成待ち")
        stack = response.data
        if (stack.id != self.stack or stack.compartment_id != self.compartment
                or stack.display_name != self.name or stack.lifecycle_state != "ACTIVE"
                or any((stack.freeform_tags or {}).get(k) != v for k, v in self.tags.items())
                or fingerprint(stack.variables) != self.state["variables_hash"]):
            raise ValueError("スタックの所有情報・状態・変数を確認してください")
        blob = self.rm.get_stack_tf_config(self.stack).data.content
        if config_hash(blob) != self.state["config_hash"]:
            raise ValueError("スタックの構成が変更されています")
        return response.headers["etag"]

    def job(self, operation, plan_id=None):
        pending = self.state.setdefault("orm_job", {"operation": operation, "token": uuid.uuid4().hex})
        if pending["operation"] != operation:
            raise ValueError("処理中の Resource Manager ジョブを resume してください")
        if "id" not in pending:
            self.save()
            if operation == "PLAN":
                details = self.models.CreatePlanJobOperationDetails()
            elif operation == "APPLY":
                details = self.models.CreateApplyJobOperationDetails(
                    execution_plan_strategy="FROM_PLAN_JOB_ID", execution_plan_job_id=plan_id
                )
            elif operation == "DESTROY":
                details = self.models.CreateDestroyJobOperationDetails(execution_plan_strategy="AUTO_APPROVED")
            else:
                raise ValueError(operation)
            request = self.models.CreateJobDetails(stack_id=self.stack, operation=operation, job_operation_details=details)
            pending["id"] = self.rm.create_job(request, opc_retry_token=pending["token"]).data.id
            self.save()

        def finished():
            job = self.rm.get_job(pending["id"]).data
            if job.stack_id != self.stack or job.operation != operation:
                raise ValueError("ジョブの所属または種別が一致しません")
            if job.lifecycle_state in ("FAILED", "CANCELED"):
                self.state["failed_job"] = self.state.pop("orm_job")
                self.save()
                raise RuntimeError(f"{operation} {job.id} が {job.lifecycle_state}。ORM のログを確認してください")
            return job.id if job.lifecycle_state == "SUCCEEDED" else None

        return wait_until(finished, f"{operation} {pending['id']} を実行中")

    def tf_state(self):
        data = json.loads(self.rm.get_stack_tf_state(self.stack).data.content)
        if data.get("version") != 4 or not isinstance(data.get("resources"), list):
            raise ValueError("Terraform state の形式を確認してください")
        return data

    def plan(self):
        self.create()
        self.check()
        if (self.state["config_hash"] != config_hash(bundle())
                or self.state["variables_hash"] != fingerprint(variables(self.cfg, self.state["instance"]))):
            raise ValueError("専用スタックと構成が異なります。新しい demo_id を指定してください")
        job_id = self.job("PLAN")
        plan = json.loads(self.rm.get_job_tf_plan(job_id, tf_plan_format="JSON").data.content)
        return job_id, plan["resource_changes"]

    def outputs(self, *, include_admin=False):
        self.check()
        data = self.tf_state()
        self.resource_ids, admin = inspect_state(self, data)
        if not admin:
            raise ValueError("ADMIN の生成記録がありません。旧方式の環境は元の版で管理してください")
        outputs = {k: data["outputs"][k]["value"] for k in ("aidp", "adb", "bucket", "apex_url")}
        if (len(self.resource_ids) != len(KINDS)
                or self.state.get("resource_ids", self.resource_ids) != self.resource_ids
                or any(outputs[k] != self.resource_ids[k] for k in ("aidp", "adb"))
                or outputs["bucket"] != self.name + "-demo"):
            raise ValueError("スタックの出力と作成対象が一致しません")
        return (outputs, admin) if include_admin else outputs
