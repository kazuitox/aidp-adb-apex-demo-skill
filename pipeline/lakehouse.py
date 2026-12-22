"""AIDP の作業要求と Lakehouse の帰属を読み取りで検証する。"""
from datetime import datetime, timedelta, timezone

from .resource_manager import pages, wait_until
from .workbench import Workbench

CREATE = "CREATE_AI_DATA_PLATFORM"
ENABLE = "ENABLE_AI_FEATURES"
EXPECTED = dict(workload="DW", compute_model="ECPU", compute=2, tb=1, cpu_auto=True,
                storage_auto=False, public=True, mtls=True, acl=[], license="BRING_YOUR_OWN_LICENSE")


def mode(cfg):
    enabled = cfg.get("aidp_ai", bool(cfg.get("agent")))
    if type(enabled) is not bool or (cfg.get("agent") and not enabled):
        raise ValueError("aidp_ai は真偽値で指定し、Agent 利用時は有効にしてください")
    method = cfg.get("lakehouse_mode", "aidp_new" if enabled else "standard")
    valid = ("aidp_new", "existing", "terraform_dw") if enabled else ("standard",)
    if method not in valid or (method == "existing") != bool(cfg.get("existing_adb_id")):
        raise ValueError("AI 採用と Lakehouse 方式・既存 DB OCID の指定が一致しません")
    return method


def terms(cfg):
    method = mode(cfg)
    if method == "standard":
        return {}
    details = {
        "aidp_new": "Terraform で AIDP、バケット、ADMIN を作成。Lakehouse は AIDP が作成。SDK 成功、Terraform 実機未検証",
        "terraform_dw": "明示選択。Terraform が先に DW 2 ECPU・1 TB を作成。自動拡張なし、ライセンス込み、許可 CIDR、TLS。AI 有効化の失敗例あり",
        "existing": "明示選択。Terraform は専用バケットのみ。SDK で新規 AIDP に既存 DB を関連付け、DB を保持。業務書込なし",
    }
    return {"Lakehouse 方式": method, "作成手順": details[method],
            "DB 台数": {"利用": 1, "新規": int(method != "existing"), "追加業務用": 0},
            "用途": ("AI 接続と読取のみ" if method == "existing" else
                   "1デモ・1スタック・1 ALH。AI・業務・Gold・APEX で共用。業務専用スキーマ AIDP_DEMO"),
            "既存 DB": cfg.get("existing_adb_id"),
            "サービス既定の予想（固定せず作成後照合）": EXPECTED if method == "aidp_new" else None,
            "確認事項": "26ai DW。BYOL は適用可能な保有ライセンスと契約条件の確認が必要。LICENSE_INCLUDED はライセンス込み。"
                       "自動作成 ALH も有料。ECPU、ストレージ、バックアップは1台分。新規自動作成では 2 ECPU・1 TB、ストレージ自動拡張なし、Public Endpoint・接続元 ACL なし、mTLS 必須、CPU 自動拡張による追加課金を想定。"
                       "AIDP 削除に伴う専用 DB・APEX・履歴の消失に注意。既存 DB は切離しを確認するまで削除停止。"
                       "Spark の mTLS 配布と外部カタログは別途検証。AI Compute・Generative AI 推論は別料金。"}


def check_shared(state, outputs):
    link = state.get("db_link") or {}
    if (not link.get("proof") or not link.get("adb") or link["adb"] != outputs.get("adb")
            or link.get("aidp") != outputs.get("aidp") or link["adb"] in state["db_before"]
            or state["observed_db"]["id"] != link["adb"]):
        raise ValueError("業務データ・APEX の接続先と AI 用 ALH の所有記録が一致しません")


def inventory(m):
    return {db.id: db for db in pages(m.db.list_autonomous_databases, m.compartment)
            if db.lifecycle_state != "TERMINATED"}


def begin(m):
    if "db_before" in m.state:
        return
    before = inventory(m)
    if m.state["mode"] == "existing":
        target = m.cfg["existing_adb_id"]
        if target not in before:
            raise ValueError("指定した既存 DB が同じコンパートメントにありません")
        db = m.db.get_autonomous_database(target).data
        if (db.id != target or db.compartment_id != m.compartment or db.lifecycle_state != "AVAILABLE"
                or db.db_workload != "DW" or not supported(db)):
            raise ValueError("既存 Lakehouse の可用性・DW・26ai を確認してください")
        m.state["existing_settings"] = measured(db)
    m.state.update(db_before=sorted(before), started_at=datetime.now(timezone.utc).isoformat())
    m.save()


def supported(db):
    return str(db.db_version).split(".")[0].lower() in ("23ai", "26ai", "23", "26")


def measured(db):
    return dict(workload=db.db_workload, compute_model=db.compute_model, compute=db.compute_count,
                tb=db.data_storage_size_in_tbs, cpu_auto=db.is_auto_scaling_enabled,
                storage_auto=db.is_auto_scaling_for_storage_enabled, public=not db.subnet_id and not db.private_endpoint,
                mtls=db.is_mtls_connection_required, acl=sorted(db.whitelisted_ips or []), license=db.license_model)


def owned_platform(m, aidp):
    a = m.ai.get_ai_data_platform(aidp).data
    if (a.id != aidp or a.compartment_id != m.compartment or a.display_name != m.name
            or any((a.freeform_tags or {}).get(k) != v for k, v in m.tags.items())):
        raise ValueError("AIDP の OCID・所有タグが不一致です")
    return a


def requests_for(m, aidp):
    result = {}
    for wr in pages(m.ai.list_work_requests, compartment_id=m.compartment, resource_id=aidp):
        if wr.operation_type not in (CREATE, ENABLE):
            continue
        if wr.compartment_id != m.compartment or not any(r.identifier == aidp for r in wr.resources or []):
            raise ValueError("作業要求の対象が一致しません")
        if wr.operation_type in result:
            raise ValueError("同じ種類の作業要求が複数あります。自動復旧を停止します")
        result[wr.operation_type] = wr
    return result


def automatic_db(m, a, work):
    import oci

    state = m.state
    start = datetime.fromisoformat(state["started_at"])
    end = min(start + timedelta(hours=2), datetime.now(timezone.utc))
    items = inventory(m)
    candidates = [d for key, d in items.items() if key not in state["db_before"]
                  and d.compartment_id == m.compartment and start <= d.time_created <= end
                  and d.time_created >= a.time_created and d.db_workload == "DW"]
    if len(candidates) > 1:
        raise ValueError("新規 Lakehouse 候補が複数です。名前では選択しません")
    if not candidates:
        return None
    db = candidates[0]
    if any(d.id != db.id and (d.db_name == db.db_name or d.display_name == db.display_name)
           for d in items.values()):
        raise ValueError("同名の DB が存在します")
    if ENABLE not in work or CREATE not in work:
        return None
    proof = next((w.id for w in work.values() for r in w.resources
                  if r.identifier == db.id and r.action_type == "CREATED"), None)
    if not proof:
        audit = oci.audit.AuditClient(m.auth)
        for event in pages(audit.list_events, m.compartment, start, end):
            data = event.data
            if (data.event_name == "CreateAutonomousDatabase" and data.resource_id == db.id
                    and data.identity and a.id in (data.identity.principal_id, data.identity.caller_id)
                    and data.response and str(data.response.status).startswith("2")):
                proof = event.event_id
                break
    if not proof:
        return None
    state["db_link"] = {"aidp": a.id, "adb": db.id, "created": db.time_created.isoformat(),
                        "proof": proof, "requests": {k: w.id for k, w in work.items()}}
    m.save()
    return db.id


def linked(m, aidp):
    link = m.state.get("db_link") or {}
    if (link.get("aidp") != aidp or not link.get("proof") or not link.get("adb")
            or link["adb"] in m.state["db_before"] or set(link["requests"]) != {CREATE, ENABLE}):
        raise ValueError("専用 Lakehouse の所有証跡がありません。連動削除を停止します")
    db = m.db.get_autonomous_database(link["adb"]).data
    if (db.id != link["adb"] or db.compartment_id != m.compartment
            or db.time_created.isoformat() != link["created"]):
        raise ValueError("専用 Lakehouse の実体が変更されました")
    return db


def monitor(m, aidp, adb=None):
    state = m.state
    wb = Workbench(m.cfg, aidp, m.ai.base_client.signer)

    def check():
        a = owned_platform(m, aidp)
        work = requests_for(m, aidp)
        status = {"AIDP": a.lifecycle_state, "AI": a.ai_feature_status, "Workspace": None, "Lakehouse": None,
                  CREATE: None, ENABLE: None}
        status.update({k: w.status for k, w in work.items()})
        state["ai_status"] = status
        state["work_requests"] = {k: w.id for k, w in work.items()}
        m.save()
        if any(v in ("FAILED", "CANCELED", "CANCELLED", "DELETED") for v in status.values()):
            state["recovery_required"] = True
            m.save()
            raise RuntimeError("AI 作成が最終失敗。再 Apply・置換・State 編集を停止しました")
        if a.lifecycle_state == "ACTIVE":
            status["Workspace"] = wb.workspace_status(state, m.save)
        if state["mode"] == "aidp_new":
            if not state.get("db_link"):
                automatic_db(m, a, work)
            db = linked(m, aidp) if state.get("db_link") else None
        else:
            db = m.db.get_autonomous_database(adb).data
            if db.id != adb or db.compartment_id != m.compartment:
                raise ValueError("指定 DB が一致しません")
        if db:
            status["Lakehouse"] = db.lifecycle_state
            state["observed_db"] = dict(measured(db), version=db.db_version, db_name=db.db_name, id=db.id)
        m.save()
        if status["Workspace"] in ("FAILED", "DELETED") or status["Lakehouse"] in ("UNAVAILABLE", "TERMINATED", "FAILED"):
            raise RuntimeError("Workspace または Lakehouse が利用不可です")
        if status != {"AIDP": "ACTIVE", "Workspace": "ACTIVE", "AI": "READY", "Lakehouse": "AVAILABLE",
                      CREATE: "SUCCEEDED", ENABLE: "SUCCEEDED"}:
            return None
        if state["mode"] == "aidp_new" and state["work_requests"] != state["db_link"]["requests"]:
            raise ValueError("AI 作業要求が作成時と異なります")
        if state["mode"] == "terraform_dw":
            expected = dict(EXPECTED, acl=sorted(m.cfg["allowed_clients"]), cpu_auto=False,
                            license="LICENSE_INCLUDED", mtls=False)
        else:
            expected = EXPECTED if state["mode"] == "aidp_new" else state["existing_settings"]
        if not supported(db) or db.db_workload != "DW" or measured(db) != expected:
            raise ValueError("Lakehouse 実測値が承認条件と異なります。自動変更せず停止します")
        if not db.connection_urls or not db.connection_urls.apex_url:
            return None
        return {"adb": db.id, "apex_url": db.connection_urls.apex_url, "db_name": db.db_name}

    return wait_until(check, "AI 6項目または DB の関連証跡を確認中。再作成禁止")


def existing_admin(m):
    from .passwords import backend
    try:
        value = backend().get_password("aidp-existing-" + m.cfg["existing_adb_id"], "ADMIN")
    except Exception:
        value = None
    if not value:
        raise ValueError("既存 DB 用 ADMIN の OS 資格情報を確認してください")
    return value


def attach_existing(m, admin):
    import oci

    state = m.state
    if state.get("sdk_aidp"):
        owned_platform(m, state["sdk_aidp"])
        return state["sdk_aidp"]
    matches = [a for a in pages(m.ai.list_ai_data_platforms, compartment_id=m.compartment)
               if a.display_name == m.name and a.lifecycle_state != "DELETED"]
    if state.get("sdk_sent"):
        if len(matches) != 1:
            raise ValueError("SDK 作成結果が未確定です。再送せず resume で照合します")
        key = owned_platform(m, matches[0].id).id
    else:
        if matches:
            raise ValueError("同名 AIDP があります")
        db = m.db.get_autonomous_database(m.cfg["existing_adb_id"]).data
        if (db.id != m.cfg["existing_adb_id"] or db.compartment_id != m.compartment or db.lifecycle_state != "AVAILABLE"
                or measured(db) != state["existing_settings"]):
            raise ValueError("既存 DB の接続先または構成が変わりました")
        request = oci.ai_data_platform.models.CreateAiDataPlatformDetails(
            display_name=m.name, default_workspace_name=m.name, compartment_id=m.compartment,
            is_enable_ai_feature=True, vector_db_id=m.cfg["existing_adb_id"],
            vector_db_admin_cred=admin, freeform_tags=m.tags)
        state["sdk_sent"] = True
        m.save()
        try:
            response = m.ai.create_ai_data_platform(request, opc_retry_token=state["instance"])
            key = response.data.id
        except Exception:
            raise RuntimeError("SDK 作成の応答未確認。再送せず所有タグで照合します") from None
    state["sdk_aidp"] = key
    m.save()
    return key


def observe(m):
    """Apply 中・最終失敗時の読取専用診断。State の採用や再作成はしない。"""
    matches = [a for a in pages(m.ai.list_ai_data_platforms, compartment_id=m.compartment)
               if a.display_name == m.name and a.lifecycle_state != "DELETED"]
    if not matches:
        return {"AIDP": "未検出"}
    if len(matches) != 1:
        raise ValueError("同名の AIDP が複数あります")
    a = owned_platform(m, matches[0].id)
    work = requests_for(m, a.id)
    result = {"aidp": a.id, "AIDP": a.lifecycle_state, "AI": a.ai_feature_status,
              CREATE: None, ENABLE: None, "Workspace": None, "Lakehouse": None}
    result.update({k: w.status for k, w in work.items()})
    m.state["ai_status"] = result
    m.save()
    if a.lifecycle_state == "ACTIVE":
        wb = Workbench(m.cfg, a.id, m.ai.base_client.signer)
        result["Workspace"] = wb.workspace_status(m.state, m.save)
    key = m.state.get("existing_adb_id") or m.state.get("resource_ids", {}).get("adb")
    if m.state["mode"] == "aidp_new":
        key = m.state.get("db_link", {}).get("adb") or automatic_db(m, a, work)
    if key:
        result["Lakehouse"] = m.db.get_autonomous_database(key).data.lifecycle_state
    m.save()
    return result
