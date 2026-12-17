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

        sample = specification(ROOT / "specs/card.json")
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "customer.json"
            # 利用者 との対話で抽出された事実を渡して、配備 CLI と同じ検証器で読み戻す。
            save_brief(
                ROOT / "examples/customer-memo.md",
                target,
                dict(sample, confirmed=["判断、検知条件、架空データ"], open_questions=[]),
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
                normal, burst, replay = [
                    run(spec, phase, root, spark) for phase in ("normal", "burst", "burst")
                ]
                self.assertEqual((normal["alerts"], normal["evidence"]), (0, 0))
                self.assertEqual((burst["alerts"], burst["evidence"]), (1, 6))
                self.assertEqual(burst["transactions"], [f"TEST-BURST-{i:04}" for i in range(6)])
                self.assertEqual(burst, replay)
                changed = amend(spec, "5分を4分にして")
                self.assertEqual(run(changed, "burst", root, spark)["alerts"], 0)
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
                " ALERT_ID varchar(100), TXN_ID varchar(100), CARD_ID varchar(80),"
                " EVENT_SEC bigint, AMOUNT_YEN bigint, TXN_COUNT bigint)"
            )
            stmt.close()
            db.close()
            spec = specification(ROOT / "specs/card.json")
            with tempfile.TemporaryDirectory() as directory:
                for scenario, expected in [("normal", (0, 0)), ("burst", (1, 6))]:
                    nb = preview(spec, scenario, Path(directory))
                    self.assertFalse(list(Path(directory).glob("*.jsonl")))
                    scope = {"spark": spark}
                    for cell in json.loads(Path(nb["notebook"]).read_text())["cells"]:
                        if cell["cell_type"] == "code":
                            exec("".join(cell["source"]), scope)
                    self.assertEqual(scope["raw"].count(), 16 + expected[1])
                    counts = scope["stage_gold"](spark, scope["base"] + "/gold", scenario, options)
                    self.assertEqual(counts, expected)
                    rows = spark.read.jdbc(url, "DEMO_STAGE").filter("BATCH_ID = '" + scenario + "'")
                    actual = {r.KIND: r["count"] for r in rows.groupBy("KIND").count().collect()}
                    self.assertEqual(actual, {"P": 1, **({"A": 1, "E": 6} if expected[0] else {})})
        finally:
            spark.stop()
