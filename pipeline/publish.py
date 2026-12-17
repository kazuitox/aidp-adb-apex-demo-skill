"""最終 Notebook セルに埋め込む Spark JDBC 公開処理。"""


def stage_gold(spark, gold_path, batch, options):
    from pyspark.sql import functions as F

    detail = spark.read.parquet(gold_path + "/evidence")
    totals = spark.read.parquet(gold_path + "/alerts").withColumnRenamed("total_yen", "amount_yen")
    counts = totals.count(), detail.count()
    combined = detail.withColumn("kind", F.lit("E")).unionByName(
        totals.withColumn("kind", F.lit("A")), allowMissingColumns=True
    )
    # Oracle の引用符付き列名と既存テーブルの大文字列名を一致させる。
    columns = ["batch_id", "kind", "alert_id", "txn_id", "card_id", "event_sec", "amount_yen", "txn_count"]
    payload = combined.withColumn("batch_id", F.lit(batch)).select(
        *[F.col(c).alias(c.upper()) for c in columns]
    )
    # 空の Gold でも同じ JDBC 経路を検証する。P 行は公開対象外。
    probe = spark.range(1).select(
        F.lit(batch).alias("BATCH_ID"), F.lit("P").alias("KIND"),
        F.lit("-").alias("ALERT_ID"), F.lit("-").alias("CARD_ID"),
    )
    # JDBC ドライバーによって文字列の NULL を CLOB としてバインドするため、
    # 公開に使わない文字列列だけに固定値を指定する。
    staged = payload.unionByName(probe, allowMissingColumns=True)
    (
        staged.withColumn(
            "TXN_ID", F.when(F.col("KIND") == "E", F.col("TXN_ID")).otherwise(F.lit("-"))
        )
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
        "user": "CARD_DEMO",
        "password": aidputils.secrets.get(name=cfg["credential_name"], key=cfg["credential_key"]),
    }
    jvm = spark._jvm
    props = jvm.java.util.Properties()
    for key in ("user", "password"):
        props.setProperty(key, options[key])
    conn = jvm.oracle.jdbc.OracleDriver().connect(options["url"], props)
    try:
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
        print("ADB 公開完了", snapshot_id, "アラート", n_alerts, "根拠", n_rows)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
