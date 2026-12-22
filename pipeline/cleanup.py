"""削除計画を作り、承認されたデモの資産だけを片付ける。"""
import uuid
from urllib.parse import quote

from .resource_manager import kinds, fingerprint, inspect_state, managed_resources, pages, require_approval, wait_until
from . import agent, passwords, lakehouse, wallet
from .workbench import APIError, Workbench


def bucket_args(m):
    return m.cfg["namespace"], m.name + "-demo"


def live(m, ids):
    for kind, ocid in ids.items():
        if kind == "bucket":
            item = m.store.get_bucket(*bucket_args(m)).data
            if item.versioning != "Disabled" or item.replication_enabled:
                raise ValueError("バケットのバージョン管理・レプリケーションを確認してください")
        elif kind == "adb":
            item = m.db.get_autonomous_database(ocid).data
        else:
            item = m.ai.get_ai_data_platform(ocid).data
        if (item.id != ocid or item.compartment_id != m.compartment
                or any((item.freeform_tags or {}).get(k) != v for k, v in m.tags.items())):
            raise ValueError(f"{kind} の実リソースとスタックが一致しません")


def objects(m):
    args = bucket_args(m)
    for method in (m.store.list_multipart_uploads, m.store.list_preauthenticated_requests):
        if next(pages(method, *args), None) is not None:
            raise ValueError("未完了のアップロードまたは事前認証済みリクエストがあります。所有者を確認してください")
    result = {}
    start = None
    while True:
        data = m.store.list_objects(*args, fields="name,etag", start=start).data
        for obj in data.objects:
            parts = obj.name.split("/")
            if (len(parts) < 3 or parts[0] != "runs" or parts[1] not in m.state.get("runs", [])
                    or parts[2] not in ("raw", "bronze", "silver", "gold", "") or not obj.etag):
                raise ValueError("デモの実行履歴に対応しないオブジェクトがあります。削除を中止しました")
            result[obj.name] = obj.etag
        start = data.next_start_with
        if not start:
            return result


def inventory(m):
    m.check()
    if m.state.get("approved_endpoint") and m.cfg["aidp_endpoint"] != m.state["approved_endpoint"]:
        raise ValueError("AIDP 接続先が一致しません")
    if not m.state.get("mode") and (m.cfg.get("agent") or m.state.get("approved_agent")):
        raise ValueError("旧 AI スタックは自動移行しません。元の構成と所有証跡を確認してください")
    if not m.state.get("apply_started"):
        if any(job.operation != "PLAN" for job in pages(m.rm.list_jobs, stack_id=m.stack)):
            raise ValueError("未追跡のジョブがあります。Stack を保持します")
        return {}, {}, False
    method = m.state.get("mode", "standard")
    if method != lakehouse.mode(m.cfg) or m.cfg.get("existing_adb_id") != m.state.get("existing_adb_id"):
        raise ValueError("削除時に作成方式や既存 DB は変更できません")
    if method != "standard" and (not m.state.get("apply_job") or m.state.get("recovery_required")):
        raise ValueError("AI 構築が未確定です。復旧と所有確認を先に実施してください")
    ids, admin = inspect_state(m, m.tf_state())
    original = m.state.get("resource_ids", {})
    if original and any(original.get(k) != v for k, v in ids.items()):
        raise ValueError("作成時の OCID と一致しません")
    if m.state.get("apply_job") and not m.state.get("cleanup_started") and set(ids) != set(kinds(method).values()):
        raise ValueError("Apply 後のリソースが揃っていません。Stack を保持します")
    live(m, ids)
    ids = ids.copy()
    if method == "aidp_new":
        if not ids.get("aidp"):
            raise ValueError("連動削除の対象が確定していません")
        current = lakehouse.owned_platform(m, ids["aidp"])
        work = lakehouse.requests_for(m, ids["aidp"])
        db = lakehouse.linked(m, ids["aidp"])
        if (current.ai_feature_status != "READY" or db.lifecycle_state != "AVAILABLE"
                or {k: w.id for k, w in work.items()} != m.state["db_link"]["requests"]
                or any(w.status != "SUCCEEDED" for w in work.values())):
            raise ValueError("AIDP と専用 Lakehouse の関連が変わりました。削除を停止します")
        ids["adb"] = db.id
    if method == "existing":
        aidp = m.state.get("sdk_aidp")
        if not aidp or not m.state.get("sdk_sent"):
            raise ValueError("SDK 作成の AIDP が不明です")
        external = m.state["existing_adb_id"]
        retained = m.db.get_autonomous_database(external).data
        if (retained.id != external or retained.compartment_id != m.compartment
                or retained.lifecycle_state != "AVAILABLE" or external not in m.state.get("db_before", [])):
            raise ValueError("保持する既存 DB が利用可能か確認してください")
        if not m.state.get("sdk_delete_sent"):
            if lakehouse.owned_platform(m, aidp).ai_feature_status != "DISABLED":
                raise ValueError("既存 DB が関連中です。AI 資産の退避・別途承認済みの切離し後に再確認してください")
        ids["aidp"] = aidp
    return ids, objects(m) if "bucket" in ids else {}, admin is not None


def retention(m):
    if m.state.get("stop_spark") or m.state.get("sending_run") or m.state.get("creating_spark"):
        raise ValueError("専用 Spark とジョブの状態が未確定です")
    if m.state.get("copy_probe"):
        raise ValueError("診断資産の所有と保持・回収を確認してから削除してください")
    if m.state.get("mode") != "aidp_new" or not m.state.get("apply_started"):
        return None
    policy = m.cfg.get("alh_retention")
    if policy != "delete":
        raise ValueError("ALH 保持または方針未確定。切離し・退避・環境維持を確認するまで Destroy を禁止します")
    return policy


def preview(m):
    policy = retention(m)
    ids, files, generated = inventory(m)
    state = m.state
    assets = {k: state.get(k) for k in ("workspace", "cluster", "jobs", "pending_run", "notebooks", "notebook_temp", "agent", "catalog_review", "business_schema", "app_binding", "catalog_db", "catalog_trial")}
    plan = {"stack": m.stack, "ids": ids, "objects": files, "assets": assets, "profile": m.cfg["profile"]}
    plan["alh_retention"] = policy
    plan["generated"] = generated
    plan["mode"] = state.get("mode", "standard")
    plan["wallet"] = state.get("wallet")
    plan["link"] = state.get("db_link")
    plan["retained"] = state.get("existing_adb_id")
    plan["local"] = passwords.targets(state)
    # 部分的に成功した Destroy の再計画でも、最初に確認した OCID を追跡する。
    previous = state.get("deletion", {})
    previous_ids = previous.get("verify_ids", {}) if state.get("cleanup_started") else {}
    if any(k in previous_ids and previous_ids[k] != v for k, v in ids.items()):
        raise ValueError("削除処理中にリソースが置き換わりました")
    plan["verify_ids"] = {**previous_ids, **ids}
    plan["approval"] = fingerprint([plan, uuid.uuid4().hex])[:16]
    state["deletion"] = plan
    m.save()
    return {
        "削除先": {k: m.cfg[k] for k in ("region", "compartment_id", "demo_id", "profile")},
        "削除するStack": m.stack, "削除対象OCID": ids,
        "専用バケット": {"名前": bucket_args(m)[1], "件数": len(files),
                     "実行ID": state.get("runs", [])} if "bucket" in ids else None,
        "専用AIDP内の全データ・設定と実行履歴": assets if "aidp" in ids else None,
        "専用ADB内の全データ": "スキーマ、テーブル、APEXアプリとユーザーを含む" if "adb" in ids else None,
        "方式": plan["mode"], "保持する既存 DB": plan["retained"],
        "連動削除": "AIDP 削除で専用 Lakehouse も終了する想定。単独の DB 削除はしません" if plan["mode"] == "aidp_new" else None,
        "消失範囲": "専用 AIDP・Workspace・Master Catalog・外部カタログ・AI Agent と Deployment。削除対象 DB の専用スキーマ・業務データ・Gold・ベクトル・APEX Workspace とアプリ・意思決定/実行履歴。外部参照元は削除しません",
        "端末専用 Wallet の削除": bool(plan["wallet"]),
        "State の ADMIN 生成記録": generated,
        "削除する端末の資格情報": plan["local"],
        "維持": "既存の IAM・ネットワーク、他のスタック、端末上の記録",
        "注意": "削除したデータは復元できません。明示的な許可後に destroy --approve を実行",
        "承認コード": plan["approval"],
    }


def tidy_workbench(m, aidp):
    import oci

    state = m.state
    if not state.get("workspace"):
        return
    a = m.auth
    signer = oci.signer.Signer(a["tenancy"], a["user"], a["fingerprint"], a["key_file"],
                                pass_phrase=a.get("pass_phrase"))
    wb = Workbench(m.cfg, aidp, signer)
    ws = "/workspaces/" + quote(state["workspace"], safe="")
    run = state.get("pending_run")
    if run:
        path = ws + "/jobRuns/" + quote(run, safe="")
        terminal = {"SUCCESS", "FAILED", "CANCELED", "CANCELLED", "SKIPPED", "TIMED_OUT"}

        def finished():
            return wb.api("GET", path)["state"]["status"] in terminal

        if not finished():
            wb.api("POST", path + "/actions/cancel", {})
            wait_until(finished, "AIDP Job の終了待ち")
        state.pop("pending_run")
        m.save()

    if state.get("approved_agent") or state.get("agent"):
        wb.ws = ws
        record = state.get("agent", {"name": m.name + "-agent", "workspace": state["workspace"]})
        agent.check(record, workspace=state["workspace"], name=m.name + "-agent")
        agent.remove(wb, record)

    paths = []
    for key in state.get("jobs", {}).values():
        paths.append(ws + "/jobs/" + quote(key, safe=""))
    for path in state.get("notebooks", []):
        paths.append(ws + "/notebook/api/contents/" + quote(path, safe=""))
    if state.get("notebook_temp"):
        paths.append(ws + "/notebook/api/contents/" + quote(state["notebook_temp"], safe=""))
    if state.get("cluster"):
        paths.append(ws + "/clusters/" + quote(state["cluster"], safe=""))
    for path in paths:
        try:
            wb.api("DELETE", path)
        except APIError as exc:
            if exc.status != 404:
                raise


def released(m, ids):
    if "adb" in ids and any(
        d.id == ids["adb"] and d.lifecycle_state != "TERMINATED"
        for d in pages(m.db.list_autonomous_databases, m.compartment)
    ):
        return False
    if "aidp" in ids and any(
        d.id == ids["aidp"] and d.lifecycle_state != "DELETED"
        for d in pages(m.ai.list_ai_data_platforms, compartment_id=m.compartment)
    ):
        return False
    if "bucket" in ids and any(
        b.name == bucket_args(m)[1] for b in pages(m.store.list_buckets, m.cfg["namespace"], m.compartment)
    ):
        return False
    return True


def destroy(m, approval, stage):
    state = m.state
    plan = state.get("deletion", {})
    if (retention(m) != plan.get("alh_retention")
            or any(state.get(k) != plan.get("assets", {}).get(k)
                   for k in ("catalog_review", "business_schema", "app_binding", "catalog_db", "catalog_trial"))):
        raise ValueError("保持方針または対象が変化しました。削除を停止します")
    require_approval(plan.get("approval"), approval)
    if plan["stack"] != m.stack or plan["profile"] != m.cfg["profile"]:
        raise ValueError("削除計画の Stack が一致しません")
    ids = plan["ids"]
    if (plan.get("link") != state.get("db_link") or plan.get("mode") != state.get("mode", "standard") or plan.get("wallet") != state.get("wallet")
            or plan.get("retained") != state.get("existing_adb_id")):
        raise ValueError("削除対象が変わりました。再承認が必要です")
    if plan.get("local") != passwords.targets(state):
        raise ValueError("端末の削除対象が変更されました。destroy-plan を再実行してください")
    generated = plan.get("generated", False)
    if state.get("agent") != plan["assets"].get("agent"):
        raise ValueError("AI の削除対象が変更されました。destroy-plan を再実行してください")
    if any(state.get(k) != v for k, v in plan["assets"].items() if state.get(k) is not None):
        raise ValueError("AIDP の対象が変更されました。destroy-plan から再確認してください")
    if not plan.get("cleaned"):
        stage("削除前確認")
        current, files, has_admin = inventory(m)
        if current != ids or has_admin != generated or (not plan.get("started") and files != plan["objects"]):
            raise ValueError("対象が変更されました。destroy-plan から再確認してください")
        plan["started"] = True
        state["cleanup_started"] = True
        m.save()
        if "aidp" in ids:
            stage("AIDP整理")
            tidy_workbench(m, ids["aidp"])
        if "bucket" in ids:
            stage("バケット整理")
            files = objects(m)
            if any(plan["objects"].get(key) != etag for key, etag in files.items()):
                raise ValueError("ファイルが変化しました。destroy-plan から再確認してください")
            for key, etag in files.items():
                m.store.delete_object(*bucket_args(m), key, if_match=etag)
            if objects(m):
                raise ValueError("バケットにデータが残っています")
        plan["cleaned"] = True
        m.save()
    if (ids or generated) and not plan.get("destroy_job"):
        stage("Destroy")
        if not state.get("orm_job", {}).get("id"):
            current, files, has_admin = inventory(m)
            if current != ids or has_admin != generated or files:
                raise ValueError("Destroy 前の再照合に失敗しました。削除対象を再確認してください")
        if plan["mode"] == "existing":
            if not state.get("sdk_delete_sent"):
                result = m.ai.get_ai_data_platform(ids["aidp"])
                a = result.data
                if (a.id != ids["aidp"] or a.ai_feature_status != "DISABLED"
                        or any((a.freeform_tags or {}).get(k) != v for k, v in m.tags.items())):
                    raise ValueError("既存 DB の切離し・AIDP 所有確認に失敗しました")
                state["sdk_delete_sent"] = True
                m.save()
                m.ai.delete_ai_data_platform(a.id, if_match=result.headers["etag"])
            wait_until(lambda: released(m, {"aidp": ids["aidp"]}), "SDK AIDP の削除待ち。再送は行いません")
        plan["destroy_job"] = m.job("DESTROY")
        state.pop("orm_job")
        m.save()
    if not plan.get("deleting_stack"):
        stage("削除確認")
        if state.get("apply_started") and managed_resources(m):
            raise ValueError("Terraform state にリソースが残っています。Stack を保持します")
        wait_until(lambda: released(m, plan["verify_ids"]), "実リソースの削除確認中")
        if plan["retained"]:
            retained = m.db.get_autonomous_database(plan["retained"]).data
            if (retained.id != plan["retained"] or retained.compartment_id != m.compartment
                    or retained.lifecycle_state != "AVAILABLE"):
                raise ValueError("既存 DB の保持を確認できません。Stack を保持します")
        plan["deleting_stack"] = True
        m.save()
    stage("スタック削除")

    def stack_status():
        return next((s.lifecycle_state for s in pages(m.rm.list_stacks, compartment_id=m.compartment,
                                                      id=m.stack) if s.id == m.stack), "DELETED")

    if stack_status() == "ACTIVE":
        etag = m.check()
        if state.get("apply_started") and managed_resources(m):
            raise ValueError("Stack に新しいリソースがあります")
        if not state.get("apply_started"):
            inventory(m)
        m.rm.delete_stack(m.stack, if_match=etag)
    wait_until(lambda: stack_status() == "DELETED", "Stack 削除確認中")
    if plan.get("local"):
        stage("端末の資格情報")
        wallet.remove(state)
        passwords.remove(state)
    state["deleted"] = True
    return {"削除確認済み": plan["verify_ids"], "Stack削除済み": m.stack, "Destroy": plan.get("destroy_job")}
