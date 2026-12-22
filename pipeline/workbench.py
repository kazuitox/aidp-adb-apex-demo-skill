"""AIDP data plane 20260430。OCI SDK の署名はこのホストからのみ使用する。"""

import time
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
        if cluster and state.get("cluster") != cluster["key"]:
            raise ValueError("未登録の同名 Compute を検出しました")
        if not cluster:
            cluster = self.api("POST", path, compute_config(self.cfg))
        state["cluster"] = cluster["key"]
        save()
        for _ in range(180):
            info = self.api("GET", path + "/" + cluster["key"])
            if info["state"] in ("ACTIVE", "STOPPED"):
                # Workbench starts a stopped cluster when a job uses it.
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
        if not state.get("pending_run"):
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
            run = self.api(
                "POST",
                self.ws + "/jobRuns",
                {"jobKey": job["key"], "parameters": []},
                headers={"opc-retry-token": state["run_token"]},
            )
            state["pending_run"] = run["key"]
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
