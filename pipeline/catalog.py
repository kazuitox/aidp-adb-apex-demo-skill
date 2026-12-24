"""外部カタログの読取診断。接続プロパティや資格情報は記録しない。"""
import re
from urllib.parse import quote, urlencode


def evidence(record, *keys):
    return all(isinstance(record.get(key), str) and record[key].strip() for key in keys)


def visible_objects(wb, key, schema="AIDP_DEMO"):
    """対象業務スキーマだけを調べ、他スキーマの名前は保存しない。"""
    schemas = wb.items("/schemas?" + urlencode({"catalogKey": key}))
    business = [s for s in schemas if s["displayName"].upper() == schema]
    if len(business) != 1:
        return {"schema": False, "tables": []}
    query = urlencode({"catalogKey": key, "schemaKey": business[0]["key"]})
    tables = wb.items("/tables?" + query)
    return {"schema": True, "tables": sorted(t["displayName"] for t in tables if t.get("displayName"))}


def review(wb, adb):
    cfg = wb.cfg
    records = cfg.get("catalog_checks", {})
    candidates = []
    for row in wb.items("/catalogs"):
        if row.get("catalogType") != "EXTERNAL" or row.get("sourceType") not in ("ADW", "ALH"):
            continue
        key = row["key"]
        if not re.fullmatch(r"[\w.-]+", key) or key in (".", ".."):
            raise ValueError("外部カタログのキーを確認してください")
        detail = wb.api("GET", "/catalogs/" + quote(key, safe=""))
        if detail.get("key") != key or detail.get("catalogType") != "EXTERNAL":
            raise ValueError("外部カタログの照合に失敗しました")
        proof = records.get(key, {})
        props = (detail.get("connectionDetails") or {}).get("connectionProperties") or {}
        user = proof.get("user", "").strip().strip('"').upper()
        refresh = row.get("lastRefreshStatus") or detail.get("lastRefreshStatus")
        linked = (proof.get("aidp") == cfg["aidp"] and proof.get("adb") == adb
                  and all(props.get(k, adb) == adb for k in ("databaseId", "adbId", "autonomousDatabaseId"))
                  and evidence(proof, "binding", "checked_on"))
        limited = (linked and evidence(proof, "method", "user", "grants", "objects", "schema_probe")
                   and user not in ("", "ADMIN", "SYS", "SYSTEM", "AIDP_DEMO") and (proof.get("least_privilege") is True or
                       (selected(cfg) and proof.get("broad_grants_reviewed") is True))
                   and all(str(props.get(k, user)).upper() == user for k in ("user", "userName", "username")))
        schema = proof.get("schema", "AIDP_DEMO")
        visible = visible_objects(wb, key, schema) if linked and refresh == "SUCCESS" else None
        safe = (limited and bool(visible and visible["tables"]) and refresh == "SUCCESS"
                and row.get("lifecycleState") == detail.get("lifecycleState") == "ACTIVE"
                and detail.get("sourceType") == row["sourceType"])
        checks = {op: safe and evidence(proof, op) for op in ("read", "write", "sql_tool")}
        if proof.get("broad_grants_reviewed") or user.endswith("_LOAD"):
            checks["sql_tool"] = False
        candidates.append(dict(key=key, name=detail.get("displayName"), source=row["sourceType"],
                               active=detail.get("lifecycleState"), refresh=refresh, linked=linked,
                               limited=limited, visible=visible, **checks))
    routes = {}
    for op in ("read", "write", "sql_tool"):
        matches = [c["key"] for c in candidates if c[op]]
        routes[op] = matches or "同じ ALH の専用ユーザーと外部カタログを検討"
    return {"候補": candidates, "推奨": routes, "追加DB": 0}


def validate_routes(cfg, adb, report):
    """経路ごとに別の実機証跡を要求する。選択だけでは実行を許可しない。"""
    routes = cfg.get("spark_routes", {})
    if not set(routes) <= {"read", "write"}:
        raise ValueError("Spark 経路は read / write で指定してください")
    result = {}
    for op, route in routes.items():
        kind = route.get("kind")
        if kind in ("auto_catalog", "dedicated_catalog"):
            ok = any(c["key"] == route.get("key") and c[op] for c in report["候補"])
        elif kind == "par" and op == "write":
            # 実行 PC と ADB の経路。Spark 側から実証できない。
            ok = False
        elif kind in ("jdbc", "connector"):
            ok = (route.get("adb") == adb and route.get("aidp") == cfg["aidp"]
                  and evidence(route, "driver", "executor", "checked_on", "read" if op == "read" else "write_replay"))
        else:
            raise ValueError("未対応の Spark 経路です")
        result[op] = {"方式": kind, "証跡あり": ok}
    return result


def selected(cfg):
    return cfg.get("spark_routes", {}).get("write", {}).get("kind") in ("dedicated_catalog", "auto_catalog")


def target(cfg, state, report, version):
    """最初の専用カタログ試験は同一 Notebook で既知行、追記、再読取を行う。"""
    from datetime import date
    from .catalog_db import names
    from .resource_manager import fingerprint

    route = cfg["spark_routes"]["write"]
    key = route["key"]
    owner, user, _ = names(cfg)
    matches = [c for c in report["候補"] if c["key"] == key]
    if len(matches) != 1 or key not in cfg.get("catalog_checks", {}):
        raise ValueError("外部カタログと検証記録を一意に照合できません。inspect-catalog で確認してください")
    item = matches[0]
    proof = cfg["catalog_checks"][key]
    name = item["name"]
    record = state.get("catalog_db", {})
    scope = dict(aidp=cfg["aidp"], adb=cfg["adb"], key=key, user=user, schema=owner,
                 table="DEMO_STAGE", operation="append", catalog=name)
    if (not record.get("installed") or record["adb"] != cfg["adb"]
            or not item["linked"] or not item["limited"] or item["active"] != "ACTIVE"
            or item["refresh"] != "SUCCESS" or "DEMO_STAGE" not in (item["visible"] or {}).get("tables", [])
            or any(proof.get(k) != v for k, v in scope.items())
            or not proof.get("checked_on") or date.fromisoformat(proof["checked_on"]) > date.today()
            or not re.fullmatch("[A-Za-z][A-Za-z0-9_]*", name or "")):
        raise ValueError("ALH・接続主体・カタログ・対象表・同期・確認日の照合に失敗しました")
    if route["kind"] == "auto_catalog" and not (item["read"] and item["write"]):
        raise ValueError("自動カタログには読取・追記の実績が必要です")
    if cfg.get("agent_plan") and any("SQL" in x for x in cfg["agent_plan"]["nodes"]):
        reader_key = route.get("reader_key")
        read = cfg["catalog_checks"].get(reader_key, {})
        if (reader_key == key or read.get("user") != names(cfg)[2] or read.get("schema") != owner
                or not any(c["key"] == reader_key and c["sql_tool"] for c in report["候補"])):
            raise ValueError("SQL Tool 用に投入主体とは別の Reader カタログと参照実績が必要です")
    if route.get("publish") != "admin_plsql":
        raise ValueError("公開用の承認済み ADMIN 接続が必要です。Spark 起動前に停止しました")
    return dict(table=f"`{name}`.`{owner}`.`DEMO_STAGE`", marker=record["marker"],
                batch=fingerprint([record["marker"], version])[:32], scope=scope)
