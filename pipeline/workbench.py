"""AIDP data plane 20260430。OCI SDK の署名はこのホストからのみ使用する。"""

import time
import uuid
from urllib.parse import quote


def compute_config(cfg):
    shape = cfg["shape"]
    sizing = {"ocpus": 1, "memoryInGBs": 16}
    return {
        "displayName": cfg["demo_id"],
        "driverConfig": {"driverShape": shape, "driverShapeConfig": sizing},
        "workerConfig": {
            "workerShape": shape,
            "workerShapeConfig": sizing,
            "minWorkerCount": 1,
            "maxWorkerCount": 1,
        },
        "clusterRuntimeConfig": {
            "type": "SPARK",
            "sparkVersion": cfg["spark_version"],
            "sparkAdvancedConfigurations": {},
            "sparkEnvVariables": {},
            "initScripts": [],
        },
        "autoTerminationMinutes": 30,
    }


class APIError(RuntimeError):
    def __init__(self, method, path, response):
        self.status = response.status_code
        self.code = response.headers.get("opc-request-id", "-")
        super().__init__(f"AIDP {method} {path} HTTP {self.status} request-id={self.code}")


class Workbench:
    def __init__(self, cfg, aidp_id, signer):
        import requests

        self.client = requests.Session()
        self.client.auth = signer
        self.base = cfg["aidp_endpoint"].rstrip("/") + "/20260430/aiDataPlatforms/" + aidp_id
        self.ws = ""
        self.cfg = cfg

    def api(self, method, path, body=None, headers=None):
        r = self.client.request(
            method, self.base + path, json=body, headers=headers, timeout=(10, 90), allow_redirects=False
        )
        if not 200 <= r.status_code < 300:
            raise APIError(method, path, r)
        return r.json() if r.content and r.text.strip() else {}

    def items(self, path):
        results = []
        url = self.base + path
        page = None
        while True:
            r = self.client.get(
                url, params={"page": page} if page else {}, timeout=45, allow_redirects=False
            )
            if r.status_code != 200:
                raise RuntimeError(f"AIDP GET {path}: HTTP {r.status_code}")
            data = r.json()
            results.extend(data if isinstance(data, list) else data["items"])
            page = r.headers.get("opc-next-page")
            if not page:
                return results

    def select(self, path, field, name):
        found = [x for x in self.items(path) if x.get(field) == name]
        if len(found) > 1:
            raise RuntimeError(f"{path} に同名の項目が複数あります")
        return found[0] if found else None

    def catalog_review(self, adb):
        from . import catalog

        report = catalog.review(self, adb)
        report["経路"] = catalog.validate_routes(self.cfg, adb, report)
        return report

    def workspace_status(self, state, save):
        ws = self.select("/workspaces", "displayName", self.cfg["demo_id"])
        if not ws:
            return None
        if not ws.get("key") or state.get("default_ws", ws["key"]) != ws["key"]:
            raise ValueError("既定 Workspace が変更されました")
        state["default_ws"] = ws["key"]
        save()
        return ws.get("lifecycleState")

    def tracked_post(self, state, save, label, path, payload):
        # 再開時も同一の payload と retry token を使い、サービスの有効期間を超えて再送しない。
        request = state.setdefault(label, dict(token=uuid.uuid4().hex, at=time.time(), path=path, body=payload))
        if (request["path"] != path or request["body"] != payload
                or not 0 <= time.time() - request["at"] < 23 * 3600):
            raise ValueError("再試行期限または対象が不一致です。作成結果を照合してください")
        save()
        try:
            return self.api("POST", path, payload, headers={"opc-retry-token": request["token"]})["key"]
        except APIError as exc:
            if exc.status in (400, 401, 403, 404, 422) and not request.get("uncertain"):
                state.pop(label)
            else:
                request["uncertain"] = True
            save()
            raise
        except BaseException:
            request["uncertain"] = True
            save()
            raise

    def prepare(self, state, save):
        name = self.cfg["demo_id"]
        ws = self.select("/workspaces", "displayName", name)
        if not ws:
            raise RuntimeError("Terraform が作成した既定ワークスペースを取得できません")
        if state.get("workspace", state.get("default_ws", ws["key"])) != ws["key"]:
            raise ValueError("保存済みの Workspace と一致しません")
        state["workspace"] = ws["key"]
        save()
        self.ws = "/workspaces/" + ws["key"]
        path = self.ws + "/clusters"
        cluster = self.select(path, "displayName", name)
        if state.get("creating_spark") or not cluster:
            if state.get("cluster"):
                raise ValueError("専用 Compute が見つかりません。再作成しません")
            key = self.tracked_post(state, save, "creating_spark", path, compute_config(self.cfg))
            cluster = {"key": key}
            state.pop("creating_spark")
            state["owned_spark"] = state["stop_spark"] = key
        elif state.get("cluster") != cluster["key"]:
            raise ValueError("未登録の同名 Compute を検出しました")
        state["cluster"] = cluster["key"]
        save()
        for _ in range(180):
            info = self.api("GET", path + "/" + cluster["key"])
            if info["state"] in ("ACTIVE", "STOPPED"):
                if info["state"] == "STOPPED":
                    # 旧版で同じ専用 Workspace に作成・記録された停止中のキーも対象。
                    if (info.get("key") != state["cluster"] or info.get("displayName") != name
                            or state.get("owned_spark", state["cluster"]) != state["cluster"]):
                        raise ValueError("専用 Compute を確認できません")
                    state["owned_spark"] = state["cluster"]
                    state["spark_status"] = "START_REQUESTED"
                    state["stop_spark"] = cluster["key"]
                    save()
                elif info["state"] == "ACTIVE" and not state.get("stop_spark") and not state.get("pending_run"):
                    raise ValueError("起動元不明の稼働中 Compute は使用・停止しません")
                return cluster["key"]
            if info["state"] in ("DELETED", "FAILED"):
                raise RuntimeError(f"Compute は {info['state']} です")
            time.sleep(10)
        raise RuntimeError("Compute の準備中です。resume で同じクラスターを確認します")

    def upload_notebook(self, name, path, notebook, state, save):
        base = self.ws + "/notebook/api/contents/"

        def content_path(raw):
            return base + quote(raw, safe="")

        try:
            self.api("GET", content_path(path))
            if path not in state.get("notebooks", []):
                raise ValueError("未登録の同名 Notebook を検出しました")
        except APIError as exc:
            if exc.status != 404:
                raise
            temp = state.get("notebook_temp")
            if not temp:
                created = self.api(
                    "POST",
                    content_path("/Workspace"),
                    {"type": "notebook", "ext": ".ipynb", "copy_from": None},
                )
                temp = created["path"]
                state["notebook_temp"] = temp
                save()
            self.api("PATCH", content_path(temp), {"path": path})
            if path not in state.setdefault("notebooks", []):
                state["notebooks"].append(path)
            state.pop("notebook_temp", None)
            save()
        self.api(
            "PUT",
            content_path(path),
            {
                "name": name + ".ipynb",
                "path": path,
                "type": "notebook",
                "format": "json",
                "content": notebook,
            },
        )
        state.pop("notebook_temp", None)
        save()

    def submit(self, notebook, cluster, version, state, save):
        # 同じスナップショットの再実行でも新規ジョブランを開始する。中断時だけ既存ランを追跡。
        name = self.cfg["template"] + "_" + version
        path = "/Workspace/" + name + ".ipynb"
        if not state.get("pending_run") and not state.get("sending_run"):
            self.upload_notebook(name, path, notebook, state, save)
            jobs = self.ws + "/jobs"
            job = self.select(jobs, "name", name)
            description = {
                "name": name,
                "path": "/Workspace",
                "description": "AIDP デモ",
                "maxConcurrentRuns": 1,
            }
            known = state.setdefault("jobs", {})
            if job and known.get(name) != job["key"]:
                raise ValueError("未登録の同名 Job を検出しました")
            if not job:
                job = self.api("POST", jobs, description)
                known[name] = job["key"]
                save()
            task = {
                "type": "NOTEBOOK_TASK",
                "taskKey": "demo",
                "dependsOn": [],
                "runIf": "ALL_SUCCESS",
                "maxRetries": 0,
                "isRetryOnTimeout": False,
                "notebookPath": path,
                "cluster": {"clusterKey": cluster},
                "parameters": [],
            }
            self.api(
                "PUT",
                jobs + "/" + job["key"],
                dict(description, jobClusters=[{"clusterKey": cluster}], tasks=[task]),
            )
        if not state.get("pending_run"):
            state["pending_run"] = self.tracked_post(
                state, save, "sending_run", self.ws + "/jobRuns",
                {"jobKey": state["jobs"][name], "parameters": []})
            state.pop("sending_run", None)
            save()
        run_id = state["pending_run"]
        for _ in range(180):
            run = self.api("GET", self.ws + "/jobRuns/" + run_id)
            status = run["state"]["status"]
            if status == "SUCCESS":
                return run_id
            if status not in ("PENDING", "QUEUED", "RUNNING", "BLOCKED", "PAUSED_MAINTENANCE", "CANCELING"):
                state.pop("pending_run")
                state.pop("run_token", None)
                save()
                raise RuntimeError(
                    f"ジョブ {run_id} は {status}。Workbench の Workflow → Job Runs → "
                    "対象ラン → demo のログで失敗セルを確認してください"
                )
            time.sleep(10)
        raise RuntimeError(f"ジョブ {run_id} は処理中です。resume で同じランを再確認します")

    def ensure_stopped(self, state, save):
        key = state.get("stop_spark")
        if not key:
            return
        if not (key == state.get("cluster") == state.get("owned_spark")
                and self.ws == "/workspaces/" + state["workspace"]):
            raise ValueError("専用 Compute の所有情報が一致しません")
        path = self.ws + "/clusters/" + quote(key, safe="")
        sent = False
        for _ in range(60):
            info = self.api("GET", path)
            if info.get("key") != key or info.get("displayName") != self.cfg["demo_id"]:
                raise ValueError("停止対象のキー・名前が不一致です")
            if info["state"] == "STOPPED":
                state.pop("stop_spark")
                state["spark_status"] = "STOPPED"
                save()
                return
            if info["state"] == "ACTIVE" and not sent:
                self.api("POST", path + "/actions/stop")
                sent = True
            time.sleep(10)
        raise TimeoutError("専用 Spark の停止未確認。課金継続の可能性があります")


def execute_notebook(wb, notebook, version, state, save):
    if state.get("workspace"):
        wb.ws = "/workspaces/" + state["workspace"]
    if state.get("stop_spark") and (state.get("successful_run") or
            not any(state.get(k) for k in ("pending_run", "sending_run"))):
        wb.ensure_stopped(state, save)
        if not state.get("successful_run"):
            raise RuntimeError("停止を確認しました。再実行は原因確認後に run で開始してください")
    if state.get("successful_run"):
        return state["successful_run"]
    try:
        if state.get("pending_run") or state.get("sending_run"):
            cluster = state["cluster"]
        else:
            cluster = wb.prepare(state, save)
        result = wb.submit(notebook, cluster, version, state, save)
        state["successful_run"] = result
        save()
        return result
    finally:
        # 処理継続中のランは resume で終端まで追跡する。
        if state.get("successful_run") or not (state.get("pending_run") or state.get("sending_run")):
            wb.ensure_stopped(state, save)
