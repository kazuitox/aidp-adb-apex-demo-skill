"""Local Spark と AIDP Notebook に共通の公開サンプル取込・加工。"""


def datasets(files):
    import hashlib
    import urllib.request

    result = {}
    for name, (url, checksum) in files.items():
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                body = response.read()
        except OSError as exc:
            raise RuntimeError(f"{name}: raw.githubusercontent.com への HTTPS 通信を確認してください") from exc
        if hashlib.sha256(body).hexdigest() != checksum:
            raise ValueError(f"{name}: Oracle 公開CSVの SHA-256 が一致しません")
        result[name] = body
    return result


def bronze(spark, originals, base):
    import csv
    import io

    frames = {}
    for name, body in originals.items():
        text = body.decode("utf-8-sig")
        path = base + "/raw/" + name
        spark.createDataFrame(text.splitlines(), "string").coalesce(1).write.mode("overwrite").text(path)
        rows = csv.reader(io.StringIO(text))
        header = next(rows)
        frame = spark.createDataFrame(list(rows), header)
        dest = base + "/bronze/" + name
        frame.write.mode("overwrite").parquet(dest)
        frames[name] = spark.read.parquet(dest)
    return frames


def silver(spark, frames, transform, phase, base):
    for name, frame in frames.items():
        frame.dropDuplicates().createOrReplaceTempView(name)
    dest = base + "/silver"
    transform(spark, phase).write.mode("overwrite").parquet(dest)
    return spark.read.parquet(dest)


def gold(spark, data, predicate, base):
    selected = data.filter(predicate).select("alert_id", "entity_name", "detail_id", "reason", "metric_value")
    path = base + "/gold/"
    selected.write.mode("overwrite").parquet(path + "evidence")
    detail = spark.read.parquet(path + "evidence")
    detail.createOrReplaceTempView("selected_evidence")
    totals = spark.sql("""
        select alert_id, entity_name, count(*) detail_count, sum(metric_value) total_value
        from selected_evidence group by alert_id, entity_name
    """)
    totals.write.mode("overwrite").parquet(path + "alerts")
    return detail
