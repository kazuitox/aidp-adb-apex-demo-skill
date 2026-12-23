"""承認した CANVAS を専用 Workspace 内に配備する。"""
import re
import time
import uuid

from .resource_manager import fingerprint, wait_until
from .workbench import APIError


def settings(cfg, spec):
    env = cfg.get("agent")
    ai = spec.get("design", {}).get("ai", {})
    canvas = ai.get("canvas") if isinstance(ai, dict) else None
    if env is None and canvas is None:
        return None
    if not isinstance(env, dict) or not isinstance(canvas, dict):
        raise ValueError("環境の agent と仕様の design.ai.canvas を両方指定してください")
    for field in ("pathInfo", "shape", "model", "destination"):
        if not isinstance(env.get(field), str) or not env[field].strip():
            raise ValueError("agent." + field + " が必要です")
    if ".." in env["pathInfo"].split("/"):
        raise ValueError("専用 Volume 内のパスを指定してください")
    nodes, edges = canvas.get("nodes"), canvas.get("edges")
    if not isinstance(nodes, dict) or not nodes or not isinstance(edges, dict) or not edges:
        raise ValueError("CANVAS の nodes と edges は空でないオブジェクトにしてください")
    for key, node in nodes.items():
        if not isinstance(node, dict) or not key or node.get("key") != key or not node.get("type"):
            raise ValueError("CANVAS のノード識別子と type を確認してください")
    kinds = {node["type"] for node in nodes.values()}
    if "START_NODE" not in kinds or not kinds.intersection({"AGENT", "SUPERVISOR_AGENT"}):
        raise ValueError("開始ノードと Agent が必要です")
    for key, edge in edges.items():
        if (not isinstance(edge, dict) or not key or edge.get("key") != key or edge.get("srcNodeId") not in nodes
                or edge.get("destNodeId") not in nodes or not edge.get("srcNodeOutput")
                or not edge.get("destNodeInput")):
            raise ValueError("CANVAS の接続先と入出力を確認してください")
    name = cfg["demo_id"] + "-agent"
    compute = {"displayName": name + "-compute", "type": "AI_COMPUTE",
               "driverConfig": {"driverShape": env["shape"],
                                "driverShapeConfig": {"ocpus": 1, "memoryInGBs": 16}}}
    return {"displayName": name, "type": "CANVAS", "pathInfo": env["pathInfo"],
            "model": env["model"], "destination": env["destination"], "compute": compute,
            "nodes": sorted(kinds), "definition": fingerprint([ai, env, spec["template"]])}


def segment(key):
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError("AIDP のリソースキーが不正です")
    return key


def create(wb, record, save, kind, path, body):
    if kind not in record:
        pending = record.get("pending")
        if not pending:
            if wb.select(path, "displayName", body["displayName"]):
                raise ValueError("未登録の同名 AI リソースがあります")
            pending = {"kind": kind, "token": uuid.uuid4().hex, "time": time.time()}
            record["pending"] = pending
            save()
        if pending["kind"] != kind or time.time() - pending["time"] >= 86400:
            raise ValueError("作成応答が未確定です。再送前に対象と作成履歴を照合してください")
        url = path + "/actions/deploy" if kind == "deployment" else path
        try:
            result = wb.api("POST", url, body, headers={"opc-retry-token": pending["token"]})
        except APIError as exc:
            if exc.status in (400, 401, 403, 404, 422):
                del record["pending"]
                save()
            raise
        record[kind] = segment(result["key"])
        del record["pending"]
        save()
    return path + "/" + segment(record[kind])


def check(item, **expected):
    if any(item.get(k) != v for k, v in expected.items()):
        raise ValueError("AI リソースが作成記録と一致しません")


def deploy(wb, state, save, plan, diagram):
    name = plan["displayName"]
    record = state.setdefault("agent", {"name": name, "workspace": state["workspace"]})
    check(record, name=name, workspace=state["workspace"])
    clusters, agents = wb.ws + "/clusters", wb.ws + "/agents"
    compute = create(wb, record, save, "compute", clusters, plan["compute"])

    def ready():
        info = wb.api("GET", compute)
        check(info, key=record["compute"], type="AI_COMPUTE", displayName=name + "-compute")
        if info["state"] in ("FAILED", "DELETING", "DELETED", "STOPPED"):
            raise RuntimeError("AI Compute の状態 " + info["state"])
        return info["state"] == "ACTIVE"

    wait_until(ready, "AI Compute の起動待ち")
    body = {"displayName": name, "type": "CANVAS", "pathInfo": plan["pathInfo"],
            "computeKey": record["compute"], "diagram": diagram}
    agent = create(wb, record, save, "agent", agents, body)
    info = wb.api("GET", agent)
    check(info, key=record["agent"], type="CANVAS", displayName=name, pathInfo=plan["pathInfo"])
    # サービスが既定値を補った後の定義も、再開時に照合する。
    stamp = fingerprint(info["diagram"])
    if record.setdefault("diagram_hash", stamp) != stamp:
        raise ValueError("保存後に CANVAS が変更されました。配備を中止します")
    save()
    validation = wb.api("POST", agent + "/actions/validate")
    if validation.get("isValidAgent") is not True or validation.get("validationError"):
        raise ValueError("CANVAS 検証失敗。Workbench でノード設定と接続を確認してください")
    body = {"displayName": name, "agentKey": record["agent"], "agentComputeKey": record["compute"]}
    deployment = create(wb, record, save, "deployment", agent + "/deployments", body)

    def active():
        item = wb.api("GET", deployment)
        check(item, key=record["deployment"], agentKey=record["agent"], displayName=name)
        if item.get("agentComputeKey", record["compute"]) != record["compute"]:
            raise ValueError("配備先の AI Compute が変更されています")
        if item["lifecycleState"] == "CREATING":
            return False
        if item["lifecycleState"] != "ACTIVE" or not item.get("endpointUrl"):
            raise RuntimeError("Agent 配備状態 " + item["lifecycleState"])
        return item["endpointUrl"]

    return {"type": "CANVAS", "agentKey": record["agent"], "deploymentKey": record["deployment"],
            "endpointUrl": wait_until(active, "Agent の配備待ち"), "state": "ACTIVE",
            "verified": "構成検証済み。応答内容は未検証"}


def remove(wb, record):
    if record.get("pending"):
        raise ValueError("AI リソースの作成結果を resume で照合してから削除してください")
    agents, clusters = wb.ws + "/agents", wb.ws + "/clusters"
    name = record["name"]
    agent = agents + "/" + segment(record["agent"]) if "agent" in record else None

    def lookup(path):
        try:
            return wb.api("GET", path)
        except APIError as exc:
            if exc.status != 404:
                raise
            return None

    def delete(path, field):
        try:
            wb.api("DELETE", path)
        except APIError as exc:
            if exc.status != 404:
                raise
        wait_until(lambda: (lookup(path) or {field: "DELETED"}).get(field) == "DELETED",
                   "AI リソースの削除確認中")

    if any(x["key"] != record.get("compute") and x.get("type") == "AI_COMPUTE"
           and x.get("state") != "DELETED" for x in wb.items(clusters)):
        raise ValueError("未登録の AI Compute があるため削除を中止しました")
    if any(x["key"] != record.get("agent") for x in wb.items(agents)):
        raise ValueError("未登録の Agent があるため削除を中止しました")
    info = lookup(agent) if agent else None
    if info:
        check(info, key=record["agent"], type="CANVAS", displayName=name)
        if record.get("diagram_hash") and fingerprint(info["diagram"]) != record["diagram_hash"]:
            raise ValueError("CANVAS が作成時と異なるため削除を中止しました")
        deployments = agent + "/deployments"
        if any(x["key"] != record.get("deployment") and x.get("lifecycleState") != "DELETED"
               for x in wb.items(deployments)):
            raise ValueError("未登録の Deployment があります")
        if "deployment" in record:
            path = deployments + "/" + segment(record["deployment"])
            item = lookup(path)
            if item and item["lifecycleState"] != "DELETED":
                check(item, key=record["deployment"], agentKey=record["agent"], displayName=name)
                if item.get("agentComputeKey", record["compute"]) != record["compute"]:
                    raise ValueError("配備先の AI Compute が変更されています")
                delete(path, "lifecycleState")
        delete(agent, "lifecycleState")
    if "compute" in record:
        path = clusters + "/" + segment(record["compute"])
        item = lookup(path)
        if item and item["state"] != "DELETED":
            check(item, key=record["compute"], type="AI_COMPUTE", displayName=name + "-compute")
            delete(path, "state")


def check_invocation(step, attempts):
    """案件側で正規化した読取応答を検証。実 API の自動再送はしない。"""
    from .evidence import tool_status

    limit = 2 if step.get("read_only") is True else 1
    status = "証跡なし"
    count = 0
    for reply in attempts[:limit]:
        count += 1
        status = tool_status(reply, step["id"], step["tool"], step["value"])
        if status != "通信障害" or reply.get("http") not in (None, 429, 502, 503, 504):
            break
    return status, count
