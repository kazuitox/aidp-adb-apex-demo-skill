import tempfile
import unittest
from pathlib import Path

from pyspark.sql import SparkSession

from pipeline.local import run
from pipeline.spec import ROOT, specification


class Acceptance(unittest.TestCase):
    def test_replay_and_change(self):
        from change_rule import amend
        from interview import save_brief

        sample = specification(ROOT / "specs/renewal.json")
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "customer.json"
            # 利用者 との対話で抽出された事実を渡して、配備 CLI と同じ検証器で読み戻す。
            save_brief(
                ROOT / "examples/renewal.md",
                target,
                dict(sample, confirmed=["判断、検知条件、公開データ"], open_questions=[]),
            )
            spec = specification(target)
        self.assertEqual(spec["rule"], sample["rule"])
        spark = (
            SparkSession.builder.master("local[2]")
            .appName("acceptance")
            .config("spark.ui.enabled", "false")
            .config("spark.sql.shuffle.partitions", 2)
            .getOrCreate()
        )
        try:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for name, initial, updated, edit, changed in [
                    ("renewal", 2, 1, "120日を90日にして", 1),
                    ("maintenance", 4, 3, "供給先が1,000以上の設備だけに絞って", 2),
                ]:
                    spec = specification(ROOT / f"specs/{name}.json")
                    first, second, replay = [
                        run(spec, phase, root, spark) for phase in ("baseline", "updated", "updated")
                    ]
                    self.assertEqual(first["alerts"], initial)
                    self.assertEqual(second["alerts"], updated)
                    self.assertEqual(second, replay)
                    self.assertEqual(run(amend(spec, edit), "baseline", root, spark)["alerts"], changed)
                    if name == "renewal":
                        self.assertEqual((first["total"], second["total"]), (3750000, 1950000))
                    else:
                        self.assertEqual(set(first["details"]) - set(second["details"]), {"A0006"})
        finally:
            spark.stop()

    def test_notebook_generation_and_jdbc(self):
        import json
        import uuid

        from pipeline.notebook import preview

        spark = (
            SparkSession.builder.master("local[2]")
            .appName("notebook-jdbc")
            .config("spark.ui.enabled", "false")
            .config("spark.sql.shuffle.partitions", 2)
            .getOrCreate()
        )
        try:
            url = "jdbc:derby:memory:demo" + uuid.uuid4().hex + ";create=true"
            options = {"url": url, "driver": "org.apache.derby.jdbc.EmbeddedDriver"}
            db = spark._jvm.java.sql.DriverManager.getConnection(url)
            stmt = db.createStatement()
            stmt.execute(
                "create table DEMO_STAGE (BATCH_ID varchar(32) not null, KIND varchar(1) not null,"
                " ALERT_ID varchar(100), DETAIL_ID varchar(100), ENTITY_NAME varchar(80),"
                " REASON varchar(500), METRIC_VALUE bigint, DETAIL_COUNT bigint)"
            )
            stmt.close()
            db.close()
            spec = specification(ROOT / "specs/renewal.json")
            with tempfile.TemporaryDirectory() as directory:
                for scenario, expected in [("baseline", (2, 2)), ("updated", (0, 0)), ("maintenance", (3, 3))]:
                    if scenario == "updated":
                        spec["rule"]["days_to_renewal"] = 30
                    if scenario == "maintenance":
                        spec = specification(ROOT / "specs/maintenance.json")
                    nb = preview(spec, "baseline" if scenario == "baseline" else "updated", Path(directory))
                    self.assertFalse(list(Path(directory).glob("*.jsonl")))
                    scope = {"spark": spark}
                    for cell in json.loads(Path(nb["notebook"]).read_text())["cells"]:
                        if cell["cell_type"] == "code":
                            exec("".join(cell["source"]), scope)
                    self.assertEqual(len(scope["raw"]), 3)
                    from pipeline.publish import stage_gold
                    path = scope["base"] + "/gold"
                    transfer = spark.read.parquet(path + "/transfer")
                    self.assertEqual(len(transfer.inputFiles()), 1)
                    self.assertEqual(transfer.count(), sum(expected) + 1)
                    self.assertEqual(transfer.where("KIND = 'P'").count(), 1)
                    counts = stage_gold(spark, path, scenario, options)
                    self.assertEqual(counts, expected)
                    rows = spark.read.jdbc(url, "DEMO_STAGE").filter("BATCH_ID = '" + scenario + "'")
                    actual = {r.KIND: r["count"] for r in rows.groupBy("KIND").count().collect()}
                    self.assertEqual(actual, {"P": 1, **({"A": expected[0], "E": expected[1]} if expected[0] else {})})
        finally:
            spark.stop()
