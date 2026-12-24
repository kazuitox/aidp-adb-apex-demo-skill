"""実行 PC で短命 PAR を発行し、ADB が直接取得する。URL は永続化しない。"""
from datetime import datetime, timezone
import re
from urllib.parse import unquote, urlsplit

from . import catalog_ops, oracle
from .resource_manager import pages


NOTICE = ("公開サンプル・承認済み合成データ限定。端末の OS 資格情報で接続し、AIDP_DEMO に "
          "DBMS_CLOUD 実行権限を付与。専用バケットの Gold 1個を ObjectRead PAR（5分）で取り込み即時失効。"
          "PAR_MANAGE と読取権限が必要。DB 履歴等に残った URL は失効まで第三者も利用可能。")


def scope(m, record):
    batch = m.state["run_token"]
    args = m.cfg["namespace"], m.name + "-demo"
    if (not re.fullmatch("[0-9a-f]{32}", batch) or batch not in m.state["runs"]
            or record["id"] != "gold-" + batch or record["bucket"] != args[1]
            or record["bucket_id"] != m.state["resource_ids"]["bucket"]
            or not re.fullmatch(f"runs/{batch}/gold/transfer/part-[a-zA-Z0-9_.-]+[.]parquet", record["object"])):
        raise ValueError("転送対象が実行履歴と一致しません")
    b = m.store.get_bucket(*args).data
    if (b.id != record["bucket_id"] or b.name != args[1] or b.namespace != args[0]
            or b.compartment_id != m.compartment or b.public_access_type != "NoPublicAccess"
            or b.versioning != "Disabled" or b.replication_enabled is not False
            or any((b.freeform_tags or {}).get(k) != v for k, v in m.tags.items())):
        raise ValueError("専用バケットの所有・公開設定が一致しません")
    return args


def artifact(m):
    batch = m.state["run_token"]
    prefix = f"runs/{batch}/gold/transfer/"
    args = m.cfg["namespace"], m.name + "-demo"
    result = m.store.list_objects(*args, prefix=prefix, fields="name,etag,size").data
    files = [o for o in result.objects if o.name not in (prefix, prefix + "_SUCCESS")]
    if result.next_start_with or len(files) != 1 or not files[0].etag or not files[0].size:
        raise ValueError("単一の Gold ファイルを特定できません")
    obj = files[0]
    record = dict(id="gold-" + batch, bucket=args[1], bucket_id=m.state["resource_ids"]["bucket"],
                  object=obj.name, etag=obj.etag, size=obj.size)
    scope(m, record)
    if next(pages(m.store.list_preauthenticated_requests, *args), None) is not None:
        raise ValueError("既存の PAR があります")
    return record


def recover(m):
    record = m.state["gold_par"]
    try:
        catalog_ops.revoke(m, record, scope)
    except Exception:
        raise RuntimeError("Gold PAR の失効未確認。発行・削除作業を止めて resume してください") from None


def copy(m, c, record, uri):
    endpoint = urlsplit(m.store.base_client.endpoint)
    url = urlsplit(uri)
    target = f'/n/{m.cfg["namespace"]}/b/{record["bucket"]}/o/{record["object"]}'
    if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
            or endpoint.path.strip("/") or endpoint.query or endpoint.fragment
            or url.netloc != endpoint.netloc or url.query or url.fragment
            or not re.fullmatch(r"/p/[A-Za-z0-9_~.=-]+" + re.escape(target), unquote(url.path))
            or datetime.now(timezone.utc) >= datetime.fromisoformat(record["expires"])):
        raise ValueError("PAR の接続先・対象・期限が不正です")
    record["phase"] = "copying"
    m.save()
    c.execute("""begin dbms_cloud.copy_data(table_name=>'DEMO_STAGE', credential_name=>NULL,
        file_uri_list=>:uri, format=>'{"type":"parquet","rejectlimit":0}'); end;""", uri=uri)
    c.connection.commit()
    record["phase"] = "loaded"
    m.save()


def publish(c, batch, version, expected):
    c.execute("lock table demo_stage in exclusive mode nowait")
    c.execute("select kind,alert_id,detail_id,metric_value,detail_count from demo_stage where batch_id=:b",
              b=batch)
    rows = c.fetchall()
    n = len(expected)
    alerts = {a: v for k, a, _, v, count in rows if k == "A" and count == 1}
    details = {a: v for k, a, d, v, _ in rows if k == "E" and d}
    if (len(rows) != 2 * n + 1 or sum(r[0] == "P" for r in rows) != 1
            or alerts != expected or details != expected):
        raise ValueError("Gold 件数・ID・指標の不一致")
    c.callproc("DEMO_PUBLISH", [batch, version, n, n])
    c.connection.commit()


def transfer(m, cfg, loader, version, expected):
    import oracledb

    batch = m.state["run_token"]
    record = m.state.get("gold_par")
    if record and record["pending"]:
        recover(m)
    try:
        with oracledb.connect(user="AIDP_DEMO", password=loader, **oracle.connection(cfg)) as conn:
            c = conn.cursor()
            c.execute("select batch_id,snapshot from demo_receipt where singleton=1")
            receipt = c.fetchone()
            if receipt and receipt[0] == batch:
                if receipt[1] != version or not record or record["adb"] != cfg["adb"]:
                    raise ValueError("受領記録が実行対象と一致しません")
                return
            if record:
                if record["phase"] != "loaded" or record["snapshot"] != version or record["adb"] != cfg["adb"]:
                    raise ValueError("前回の取込結果を確認してください")
            else:
                if oracle.scalar(c, "select count(*) from demo_stage where batch_id=:b", b=batch):
                    raise ValueError("同じバッチが存在します")
                record = artifact(m)
                record.update(phase="issuing", snapshot=version, adb=cfg["adb"], pending=False)
                m.state["gold_par"] = record
                catalog_ops.with_par(m, record, lambda uri: copy(m, c, record, uri), scope)
            if record["pending"] or any(record[k] != v for k, v in artifact(m).items()):
                raise ValueError("失効未確認または対象変更")
            try:
                publish(c, batch, version, expected)
            except BaseException:
                conn.rollback()
                raise
    except Exception:
        # OCI/Oracle 例外には URL や SQL が含まれ得る。
        if record and record.get("pending"):
            raise RuntimeError("Gold PAR 失効未確認。resume で失効を優先してください") from None
        if record and record["phase"] in ("issuing", "copying"):
            raise RuntimeError("Gold 取込結果未確定。再送せずロード終了・受領記録を確認後、新しい run を実行してください") from None
        raise RuntimeError("Gold 取込・照合失敗。DB の受領記録とロード状態を確認してください") from None
