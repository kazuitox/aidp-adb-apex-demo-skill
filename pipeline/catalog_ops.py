"""Spark を使わない権限診断と、明示承認された場合だけの DB 単体再現。"""
from datetime import datetime, timedelta, timezone
import re
import uuid
from urllib.parse import quote, urlsplit

from . import catalog_db, lakehouse, oracle, passwords, wallet
from .resource_manager import Manager, fingerprint, pages, require_approval
from .workbench import Workbench


def history(c, owner):
    return rows_history(c, owner, "dba_load_operations")


def rows_history(c, owner, view):
    if view not in ("dba_load_operations", "user_load_operations"):
        raise ValueError("対象外の履歴")
    return catalog_db.rows(c, f"""select id,owner_name,table_name,to_char(start_time,'YYYY-MM-DD HH24:MI:SS'),
        status,rows_loaded,case when logfile_table is null then 0 else 1 end from {view}
        where type='COPY' and owner_name=:o and table_name='DEMO_STAGE'
        order by start_time desc fetch first 20 rows only""", o=owner)


def stopped(wb, state):
    if any(state.get(k) for k in ("stop_spark", "creating_spark", "pending_run", "sending_run")):
        return False
    clusters = wb.items(wb.ws + "/clusters")
    return all(c["state"] in ("STOPPED", "DELETED") for c in clusters)


def bucket(m, record):
    args = (m.cfg["namespace"], record["bucket"])
    item = m.store.get_bucket(*args).data
    tags = dict(m.tags, Purpose="CopyProbe")
    if (item.id != record["bucket_id"] or item.name != record["bucket"]
            or item.compartment_id != m.compartment or item.public_access_type != "NoPublicAccess"
            or item.versioning != "Disabled" or item.replication_enabled
            or item.name == m.name + "-demo"
            or any((item.freeform_tags or {}).get(k) != v for k, v in tags.items())):
        raise ValueError("診断専用バケットの所有・公開範囲不一致")
    return args


def revoke(m, record, scope=None):
    args = (scope or bucket)(m, record)
    if not record.get("pending"):
        return
    if scope or not record.get("par_id"):
        # POST 応答が不明でも、同名の別オブジェクトや別権限を失効させない。
        matches = [p for p in pages(m.store.list_preauthenticated_requests, *args)
                   if p.name == record["id"] or p.id == record.get("par_id")]
        if not matches:
            if datetime.now(timezone.utc) >= datetime.fromisoformat(record["expires"]):
                record["pending"] = False
                m.save()
                return
            raise RuntimeError("PAR 発行・失効結果未確定。再送禁止")
        if (len(matches) != 1 or matches[0].object_name != record["object"]
                or matches[0].access_type != "ObjectRead" or matches[0].name != record["id"]
                or matches[0].id != record.get("par_id", matches[0].id)):
            raise RuntimeError("失効対象が一意に一致しません")
        if not record.get("par_id"):
            record["par_id"] = matches[0].id
            m.save()
    pid = record["par_id"]
    try:
        m.store.delete_preauthenticated_request(*args, pid, retry_strategy=no_retry())
    except Exception as exc:
        if getattr(exc, "status", None) != 404:
            raise
    if any(p.id == pid for p in pages(m.store.list_preauthenticated_requests, *args)):
        raise RuntimeError("PAR 失効未確認")
    record["pending"] = False
    m.save()


def no_retry():
    from oci.retry import NoneRetryStrategy
    return NoneRetryStrategy()


def with_par(m, record, load, scope=None):
    from oci.object_storage.models import CreatePreauthenticatedRequestDetails

    args = (scope or bucket)(m, record)
    expires = datetime.now(timezone.utc) + timedelta(minutes=5)
    request = CreatePreauthenticatedRequestDetails(name=record["id"], object_name=record["object"],
                                                   access_type="ObjectRead", time_expires=expires)
    record.pop("par_id", None)
    record.update(pending=True, expires=expires.isoformat())
    m.save()
    try:
        par = m.store.create_preauthenticated_request(*args, request, retry_strategy=no_retry()).data
        if scope and (par.name != record["id"] or par.object_name != record["object"]
                      or par.access_type != "ObjectRead" or not par.id or par.time_expires > expires):
            raise ValueError("PAR 応答が要求と一致しません")
        if scope:
            record["expires"] = par.time_expires.isoformat()
        record["par_id"] = par.id
        m.save()
        endpoint = m.store.base_client.endpoint
        if urlsplit(endpoint).scheme != "https" or not par.access_uri.startswith("/p/"):
            raise ValueError("PAR 形式不正")
        load(endpoint.rstrip("/") + par.access_uri)
    finally:
        revoke(m, record, scope)


def copy_once(c, owner, trial, uri):
    rows = catalog_db.rows(c, f"select kind,detail_id,metric_value from {owner}.demo_stage where batch_id=:b", b=trial)
    if rows:
        if rows != [("T", trial, 1)]:
            raise ValueError("試験 ID 衝突")
        return "SKIP"
    if not uri:
        raise ValueError("試験行を確認できません")
    c.execute("""begin dbms_cloud.copy_data(schema_name=>:o, table_name=>'DEMO_STAGE',
        file_uri_list=>:uri, format=>'{"type":"csv","delimiter":",","skipheaders":0,"rejectlimit":0}'); end;""",
              o=owner, uri=uri)
    c.connection.commit()
    return "COPY"


def probe(m, cfg, admin, approval, cleanup):
    import oracledb

    owner, user, _ = catalog_db.names(cfg)
    state = m.state
    record = state.get("copy_probe")
    if cleanup and not record:
        raise ValueError("診断記録なし")
    if not record:
        record = dict(bucket=cfg["probe_bucket"], bucket_id=cfg["probe_bucket_id"], adb=cfg["adb"],
                      id=uuid.uuid4().hex if not approval else state["probe_plan"]["id"])
        record["object"] = record["id"] + ".csv"
    if record["adb"] != cfg["adb"] or record.get("pending"):
        raise ValueError("診断の対象または PAR 状態が不一致")
    args = bucket(m, record)
    trial = record["id"]
    plan = dict(record, cleanup=cleanup, owner=owner, user=user, instance=state["instance"])
    if not approval:
        code = fingerprint([plan, uuid.uuid4().hex])[:16]
        state["probe_plan"] = dict(id=trial, code=code, plan=plan)
        m.save()
        return {"対象": plan, "承認コード": code, "操作": (
            "専用試験行と今回の CSV だけを削除。バケット・権限は保持" if cleanup else
            "固定 CSV 1件、単一オブジェクト読取 PAR 5分・即時失効、COPY_DATA・再実行・SQLcl 照合。DB 履歴に URL が残る可能性、保管・通信費あり")}
    require_approval(state["probe_plan"]["code"], approval)
    if state["probe_plan"]["plan"] != plan:
        raise ValueError("試験対象変更")
    state.pop("probe_plan")
    state["copy_probe"] = record
    m.save()
    if cleanup:
        if record.get("etag"):
            m.store.delete_object(*args, record["object"], if_match=record["etag"])
            record.pop("etag")
            m.save()
        with oracledb.connect(user="ADMIN", password=admin, **oracle.connection(cfg)) as db:
            db.cursor().execute(f"""delete from {owner}.demo_stage where batch_id=:b and kind='T'
                and detail_id=:b and metric_value=1 and reason='test'""", b=trial)
            db.commit()
        state.pop("copy_probe")
        m.save()
        return {"削除": trial, "保持": args[1]}
    if not record.get("etag"):
        csv = f"{trial},T,test,{trial},test,test,1,0\n".encode()
        record["etag"] = m.store.put_object(*args, record["object"], csv, if_none_match="*").headers["etag"]
        m.save()
    if m.store.head_object(*args, record["object"]).headers["etag"] != record["etag"]:
        raise ValueError("CSV が変更されました")
    password, = passwords.prepare(state, m.save, ("CATALOG_LOAD",))
    with oracledb.connect(user=user, password=password, **oracle.connection(cfg)) as db:
        c = db.cursor()
        with_par(m, record, lambda uri: copy_once(c, owner, trial, uri))
        if copy_once(c, owner, trial, None) != "SKIP":
            raise RuntimeError("再実行不一致")
        logs = rows_history(c, owner, "user_load_operations")
    result = oracle.sqlcl(oracle.login(cfg, user, password) + "set heading off\n" +
                          f"select 'PROBE_'||count(*) from {owner}.demo_stage where batch_id='{trial}' "
                          f"and detail_id='{trial}' and kind='T' and metric_value=1;")
    if not re.search(r"(?m)^\s*PROBE_1\s*$", result):
        raise RuntimeError("SQLcl 試験行不一致")
    return {"SQLcl": 1, "再実行": "SKIP", "PAR": "失効確認済み", "LOAD": logs}


def operate(args, cfg, state, save):
    import oracledb
    from .environment import alloy_ready

    if (state.get("deleted") or state.get("cleanup_started") or state.get("approved_endpoint") != cfg["aidp_endpoint"]
            or state.get("target") != [cfg[k] for k in ("region", "compartment_id", "namespace", "demo_id")]):
        raise ValueError("承認済み対象と一致しません")
    if args.action not in ("stop-spark", "recover-copy") and state.get("copy_probe", {}).get("pending"):
        raise ValueError("recover-copy を先に実行してください")
    if cfg["platform"] == "alloy":
        alloy_ready(cfg, "カタログ確認")
        alloy_ready(cfg, "Spark経路")
        if args.action in ("probe-copy", "recover-copy", "cleanup-copy"):
            alloy_ready(cfg, "ノートブック")
            alloy_ready(cfg, "削除前確認")
    m = Manager(cfg, state, save)
    if args.action == "recover-copy":
        revoke(m, state["copy_probe"])
        return {"PAR": "失効確認済み"}
    m.check()
    ids = state["resource_ids"]
    if args.action == "stop-spark":
        if state.get("sending_run") or state.get("creating_spark") or (state.get("pending_run") and not state.get("successful_run")):
            raise ValueError("先に resume でジョブを確認してください")
        aidp = ids["aidp"]
        lakehouse.owned_platform(m, aidp)
        wb = Workbench(cfg, aidp, m.ai.base_client.signer)
        wb.ws = "/workspaces/" + quote(state["workspace"], safe="")
        wb.ensure_stopped(state, save)
        return {"Spark": state.get("spark_status", "停止対象なし")}
    if state.get("mode") != "aidp_new" or lakehouse.mode(cfg) != "aidp_new":
        raise ValueError("新規共用 ALH 以外は変更できません")
    infra, admin = m.outputs(include_admin=True)
    lakehouse.check_shared(state, infra)
    cfg = dict(cfg, **infra)
    adb = m.db.get_autonomous_database(cfg["adb"]).data
    if not state.get("wallet") or not (wallet.directory(state)).is_dir():
        raise ValueError("先に verify-db で Wallet と接続を確認してください")
    cfg["_client_connect"] = wallet.prepare(m.db, adb, state, save)
    cfg["dsn"] = cfg["_client_connect"]["dsn"]
    wb = Workbench(cfg, cfg["aidp"], m.ai.base_client.signer)
    wb.ws = "/workspaces/" + quote(state["default_ws"], safe="")
    with oracledb.connect(user="ADMIN", password=admin, **oracle.connection(cfg)) as db:
        c = db.cursor()
        if args.action == "load-history":
            return {"LOAD": history(c, catalog_db.names(cfg)[0]), "権限": catalog_db.inspect(c, cfg, state)}
        if not stopped(wb, state):
            raise ValueError("専用 Spark の停止確認が必要です")
        if args.action == "catalog-setup":
            if cfg.get("spark_routes", {}).get("write", {}).get("kind") not in ("auto_catalog", "dedicated_catalog"):
                raise ValueError("先に外部カタログ経路を明示してください")
            return catalog_db.setup(c, cfg, state, save, args.approve)
        if catalog_db.inspect(c, cfg, state)["構築"]:
            raise ValueError("未構築の試験対象")
    return probe(m, cfg, admin, args.approve, args.action == "cleanup-copy")
