"""最終 Notebook セルに埋め込む Spark JDBC 公開処理。"""


def stage_gold(spark, gold_path, batch, options):
    from pyspark.sql import functions as F

    detail = spark.read.parquet(gold_path + "/evidence")
    totals = spark.read.parquet(gold_path + "/alerts").withColumnRenamed("total_value", "metric_value")
    counts = totals.count(), detail.count()
    combined = detail.withColumn("kind", F.lit("E")).unionByName(
        totals.withColumn("kind", F.lit("A")), allowMissingColumns=True
    )
    # Oracle の引用符付き列名と既存テーブルの大文字列名を一致させる。
    columns = ["batch_id", "kind", "alert_id", "detail_id", "entity_name", "reason", "metric_value", "detail_count"]
    payload = combined.withColumn("batch_id", F.lit(batch)).select(
        *[F.col(c).alias(c.upper()) for c in columns]
    )
    # 空の Gold でも同じ JDBC 経路を検証する。P 行は公開対象外。
    probe = spark.range(1).select(
        F.lit(batch).alias("BATCH_ID"), F.lit("P").alias("KIND"),
        F.lit("-").alias("ALERT_ID"), F.lit("-").alias("ENTITY_NAME"),
    )
    # JDBC ドライバーによって文字列の NULL を CLOB としてバインドするため、
    # 公開に使わない文字列列だけに固定値を指定する。
    staged = payload.unionByName(probe, allowMissingColumns=True)
    (
        staged.withColumn(
            "DETAIL_ID", F.when(F.col("KIND") == "E", F.col("DETAIL_ID")).otherwise(F.lit("-"))
        )
        .fillna({"REASON": "-"})
        .write.format("jdbc")
        .options(**options)
        .option("dbtable", "DEMO_STAGE")
        .option("numPartitions", "1")
        .option("batchsize", "1000")
        .mode("append")
        .save()
    )
    return counts


def publish(spark, aidputils, cfg, gold_path, snapshot_id):
    import uuid

    batch = uuid.uuid4().hex
    options = {
        "url": "jdbc:oracle:thin:@" + cfg["dsn"],
        "driver": "oracle.jdbc.OracleDriver",
        "user": "AIDP_DEMO",
        "password": aidputils.secrets.get(name=cfg["credential_name"], key=cfg["credential_key"]),
    }
    jvm = spark._jvm
    props = jvm.java.util.Properties()
    for key in ("user", "password"):
        props.setProperty(key, options[key])
    conn = jvm.oracle.jdbc.OracleDriver().connect(options["url"], props)
    try:
        if "?TNS_ADMIN=" in cfg["dsn"]:
            if spark.sparkContext.master.startswith("local"):
                raise RuntimeError("分散 JDBC の検証にローカル実行は使えません")
            sql = ("select upper(user) as WHO, lower(sys_context('USERENV','NETWORK_PROTOCOL')) as TRANSPORT, "
                   "lower(sys_context('USERENV','SERVICE_NAME')) as SERVICE from dual")
            statement = conn.createStatement()
            try:
                result = statement.executeQuery(sql)
                if (not result.next() or result.getString(1) != "AIDP_DEMO" or result.getString(2) != "tcps"
                        or "_low" not in result.getString(3)):
                    raise RuntimeError("ドライバーの認証・TCPS・LOW が一致しません")
            finally:
                statement.close()
            worker = spark.read.format("jdbc").options(**options).option("query", sql).load().collect()
            if (len(worker) != 1 or worker[0][0] != "AIDP_DEMO" or worker[0][1] != "tcps"
                    or "_low" not in worker[0][2]):
                raise RuntimeError("Spark JDBC 読み取りの認証・TCPS・LOW が一致しません")
        conn.setAutoCommit(False)
        # Spark は別接続でステージングを確定する。公開処理はこのバッチのみ参照する。
        n_alerts, n_rows = stage_gold(spark, gold_path, batch, options)
        call = conn.prepareCall("begin demo_publish(?,?,?,?); end;")
        try:
            call.setString(1, batch)
            call.setString(2, snapshot_id)
            call.setInt(3, n_alerts)
            call.setInt(4, n_rows)
            call.execute()
        finally:
            call.close()
        conn.commit()
        print("ADB 公開完了", snapshot_id, "対象", n_alerts, "根拠", n_rows)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def check_routes(report):
    for op, route in report["経路"].items():
        if not route["証跡あり"]:
            raise ValueError(f"{op} の実機証跡不足。同じ ALH の接続・権限・Wallet を確認してください")
        if op == "write" and route["方式"] != "jdbc":
            raise ValueError("標準 Notebook の公開は JDBC 専用です。選択経路のステージング実装を先に検証してください")


def spark_target(cfg, adb):
    """端末の接続別名やパスを Spark JDBC 設定に流用しない。"""
    import re

    if not getattr(adb, "is_mtls_connection_required", False):
        return cfg["dsn"]
    proof = cfg.get("spark_mtls") or {}
    if proof.get("mode") == "CATALOG":
        raise ValueError("外部カタログの読取・追記は JDBC 公開の証明になりません")
    path = proof.get("wallet_dir", "")
    if (proof.get("mode") != "JDBC" or proof.get("adb") != adb.id
            or proof.get("aidp") != cfg["aidp"]
            or not re.fullmatch(r"/opt/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*", path)
            or not all(isinstance(proof.get(k), str) and proof[k].strip()
                       for k in ("driver", "executor", "write_replay", "checked_on", "secure_mount"))):
        raise ValueError("AIDP 専用 Wallet 配置とドライバー・実ワーカー・再実行の検証記録が必要です")
    return adb.db_name.lower() + "_low?TNS_ADMIN=" + path
