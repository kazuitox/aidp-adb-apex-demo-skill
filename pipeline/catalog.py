"""外部カタログの読取診断。接続プロパティや資格情報は記録しない。"""
import re
from urllib.parse import quote, urlencode


def evidence(record, *keys):
    return all(isinstance(record.get(key), str) and record[key].strip() for key in keys)


def visible_objects(wb, key):
    """対象業務スキーマだけを調べ、他スキーマの名前は保存しない。"""
    schemas = wb.items("/schemas?" + urlencode({"catalogKey": key}))
    business = [s for s in schemas if s["displayName"].upper() == "AIDP_DEMO"]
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
                   and user not in ("", "ADMIN", "SYS", "SYSTEM", "AIDP_DEMO") and proof.get("least_privilege") is True
                   and all(str(props.get(k, user)).upper() == user for k in ("user", "userName", "username")))
        visible = visible_objects(wb, key) if linked and refresh == "SUCCESS" else None
        safe = (limited and bool(visible and visible["tables"]) and refresh == "SUCCESS"
                and row.get("lifecycleState") == detail.get("lifecycleState") == "ACTIVE"
                and detail.get("sourceType") == row["sourceType"])
        checks = {op: safe and evidence(proof, op) for op in ("read", "write", "sql_tool")}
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
        elif kind in ("jdbc", "connector"):
            ok = (route.get("adb") == adb and route.get("aidp") == cfg["aidp"]
                  and evidence(route, "driver", "executor", "checked_on", "read" if op == "read" else "write_replay"))
        else:
            raise ValueError("未対応の Spark 経路です")
        result[op] = {"方式": kind, "証跡あり": ok}
    return result
