"""OCI または登録済み sovereign region でコンパートメントを指定して読み取る。"""

from datetime import datetime, timezone


def inspect(cfg):
    import oci

    keys = ("profile", "region", "compartment_id")
    missing = [k for k in keys if not cfg.get(k)]
    if missing:
        return {"対象未指定": missing, "API呼出": 0}
    auth = oci.config.from_file(profile_name=cfg["profile"])
    auth["region"] = cfg["region"]
    compartment = cfg["compartment_id"]
    findings = {}

    def probe(name, operation):
        try:
            operation()
            findings[name] = {"status": "読み取り成功"}
        except oci.exceptions.ServiceError as e:
            findings[name] = {
                "status": "読み取り失敗",
                "http": e.status,
                "code": e.code,
                "request_id": e.request_id,
            }
        except Exception as e:
            findings[name] = {"status": "接続・設定を要確認", "error_type": type(e).__name__}

    # 行の内容を保存しない。各 API の成功と制約だけを返す。
    probe("ADB", lambda: oci.database.DatabaseClient(auth).list_autonomous_databases(compartment, limit=1))
    probe(
        "AIDP",
        lambda: oci.ai_data_platform.AiDataPlatformClient(auth).list_ai_data_platforms(
            compartment_id=compartment, limit=1
        ),
    )
    if cfg.get("namespace") and cfg.get("object_endpoint"):
        probe(
            "Object Storage",
            lambda: oci.object_storage.ObjectStorageClient(
                auth, service_endpoint=cfg["object_endpoint"]
            ).list_buckets(cfg["namespace"], compartment, limit=1),
        )
    else:
        findings["Object Storage"] = {"status": "namespace または object_endpoint が未設定"}
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "platform": cfg["platform"],
        "region": cfg["region"],
        "compartment_id": compartment,
        "read_checks": findings,
        "scope": "コンパートメントの一覧読取。作成権限、Notebook 実行、ロード、画面は各工程で検証",
    }
