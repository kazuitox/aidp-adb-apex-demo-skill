"""決済デモの業務処理。Notebook とローカル Spark で同じ関数を使う。"""


def datasets(spec, scenario):
    import json
    from datetime import datetime, timedelta, timezone

    fixture = spec["fixture"]
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def row(card, i, elapsed):
        time = (base + timedelta(seconds=elapsed)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"txn_id": f"{card}-{i:04}", "card_id": card, "event_utc": time, "amount_yen": 1000 + i}

    result = {
        "normal": [
            row(f"TEST-{c:04}", i, 2 * 86400 * i + c)
            for c in range(fixture["normal_cards"])
            for i in range(2)
        ]
    }
    if scenario == "burst":
        result["additional"] = [
            row("TEST-BURST", i, i * fixture["spacing_seconds"]) for i in range(fixture["burst_count"])
        ]
    return {
        key: "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode()
        for key, rows in result.items()
    }


def bronze(spark, inputs, path):
    from pyspark.sql import functions as F

    raw = spark.read.text(inputs).withColumn("source_file", F.input_file_name())
    raw.write.mode("overwrite").parquet(path)
    return spark.read.parquet(path)


def silver(spark, raw, path):
    from pyspark.sql import functions as F

    schema = "txn_id string, card_id string, event_utc string, amount_yen long"
    data = raw.select(F.from_json("value", schema, {"mode": "FAILFAST"}).alias("row")).select("row.*")
    data = (
        data.withColumn("card_id", F.upper(F.trim("card_id")))
        .withColumn("event_sec", F.to_timestamp("event_utc", "yyyy-MM-dd'T'HH:mm:ssX").cast("long"))
        .drop("event_utc")
        .distinct()
    )
    if data.filter(
        "txn_id is null or trim(txn_id) = '' or card_id is null or card_id = '' "
        "or event_sec is null or amount_yen is null or amount_yen < 0"
    ).take(1):
        raise ValueError("必須項目・日時・金額を確認してください")
    if data.groupBy("txn_id").count().filter("count > 1").take(1):
        raise ValueError("同一取引 ID に異なる内容があります")
    data.write.mode("overwrite").parquet(path)
    return spark.read.parquet(path)


def gold(spark, data, rule, path):
    from pyspark.sql import Window
    from pyspark.sql import functions as F

    seconds = rule["window_minutes"] * 60
    ordered = Window.partitionBy("card_id").orderBy("event_sec")
    frame = ordered.rangeBetween(-seconds, 0)
    windows = (
        data.withColumn("n", F.count("*").over(frame))
        .withColumn("start_sec", F.min("event_sec").over(frame))
        .filter(F.col("n") >= rule["min_transactions"])
        .select("card_id", "start_sec", "event_sec")
        .distinct()
    )
    previous = F.lag("event_sec").over(ordered)
    intervals = (
        windows.withColumn("opens", F.when(previous >= F.col("start_sec"), 0).otherwise(1))
        .withColumn("episode", F.sum("opens").over(ordered))
        .groupBy("card_id", "episode")
        .agg(F.min("start_sec").alias("first_sec"), F.max("event_sec").alias("last_sec"))
    )
    evidence = (
        data.join(intervals, "card_id")
        .filter("event_sec between first_sec and last_sec")
        .select(
            F.concat_ws("-", "card_id", "first_sec").alias("alert_id"),
            "txn_id",
            "card_id",
            "event_sec",
            "amount_yen",
        )
    )
    evidence.write.mode("overwrite").parquet(path + "/evidence")
    saved = spark.read.parquet(path + "/evidence")
    (
        saved.groupBy("alert_id", "card_id")
        .agg(F.count("*").alias("txn_count"), F.sum("amount_yen").alias("total_yen"))
        .write.mode("overwrite")
        .parquet(path + "/alerts")
    )
    return saved
