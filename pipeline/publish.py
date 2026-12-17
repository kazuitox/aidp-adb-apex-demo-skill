"""この関数のソースを最終 Notebook セルに埋め込む。"""


def publish(spark, aidputils, cfg, gold_path, storage_path, https_path, snapshot_id):
    import uuid

    from pyspark.sql import functions as F

    batch = uuid.uuid4().hex
    password = aidputils.secrets.get(name=cfg["credential_name"], key=cfg["credential_key"])
    jvm = spark._jvm
    props = jvm.java.util.Properties()
    props.setProperty("user", "CARD_DEMO")
    props.setProperty("password", password)
    conn = jvm.oracle.jdbc.OracleDriver().connect("jdbc:oracle:thin:@" + cfg["dsn"], props)
    conn.setAutoCommit(False)
    columns = ["batch_id", "kind", "alert_id", "txn_id", "card_id", "event_sec", "amount_yen", "txn_count"]

    def copy(frame, folder):
        frame.coalesce(1).write.mode("errorifexists").parquet(storage_path + "/" + folder)
        stmt = conn.prepareCall(
            "begin dbms_cloud.copy_data(table_name=>'DEMO_STAGE',"
            "credential_name=>'OCI$RESOURCE_PRINCIPAL',file_uri_list=>?,"
            "format=>json_object('type' value 'parquet')); end;"
        )
        try:
            stmt.setString(1, https_path + "/" + folder + "/part-*.parquet")
            stmt.execute()
        finally:
            stmt.close()

    try:
        detail = spark.read.parquet(gold_path + "/evidence").withColumn("kind", F.lit("E"))
        totals = (
            spark.read.parquet(gold_path + "/alerts")
            .withColumnRenamed("total_yen", "amount_yen")
            .withColumn("kind", F.lit("A"))
        )
        combined = detail.unionByName(totals, allowMissingColumns=True).withColumn("batch_id", F.lit(batch))
        payload = combined.select(*columns)
        # 一行だけの実ファイルで認証・経路・Parquet 型対応を同時に確かめる。
        probe = spark.createDataFrame([(batch, "P", "probe", "probe", "probe", 0, 0, 0)], payload.schema)
        copy(probe, batch + "/probe")
        check = conn.prepareStatement("select count(*) from demo_stage where batch_id=? and kind='P'")
        check.setString(1, batch)
        rows = check.executeQuery()
        rows.next()
        if rows.getInt(1) != 1:
            raise ValueError("Parquet 転送試験で1行を確認できません")
        check.close()
        n_alerts, n_rows = totals.count(), detail.count()
        if n_alerts or n_rows:
            copy(payload, batch + "/data")
        call = conn.prepareCall("begin demo_publish(?,?,?,?); end;")
        call.setString(1, batch)
        call.setString(2, snapshot_id)
        call.setInt(3, n_alerts)
        call.setInt(4, n_rows)
        call.execute()
        call.close()
        conn.commit()
        print("ADB 公開完了", snapshot_id, "アラート", n_alerts, "根拠", n_rows)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
