"""公式 CSV や Notebook を使わず架空の入力で SQL と JDBC を通す。"""

from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from pyspark.sql import SparkSession

from pipeline.publish import stage_gold
from pipeline.samples import gold
from scenarios import maintenance, renewal


class PracticeReplay(unittest.TestCase):
    def test_local_transform_and_jdbc(self):
        spark = (SparkSession.builder.master("local[2]").appName("offline-practice")
                 .config("spark.ui.enabled", "false").config("spark.sql.shuffle.partitions", 2)
                 .getOrCreate())
        try:
            def view(name, columns, rows):
                spark.createDataFrame(rows, columns.split()).createOrReplaceTempView(name)

            keys = "account_id week_start week_end account_name region segment "
            accounts = [("x", "2026-07-27", "end", "X", "R", "S"),
                        ("y", "2026-07-27", "end", "Y", "R", "S"),
                        ("y", "2026-08-03", "end", "Y", "R", "S")]
            view("renewal_risk_accounts", keys + "owner arr_usd days_to_renewal",
                 [row + ("test", 20, days) for row, days in zip(accounts, (99, 50, 43))])
            view("product_usage_by_account", keys + "usage_delta_pct", [row + (-1,) for row in accounts])
            view("support_health_by_account", keys + "open_escalations", [row + (3,) for row in accounts])
            view("assets", "asset_id asset_type region customers_served", [("A0006","test","R",200)])
            view("inspections", "asset_id inspection_id inspection_date noted_defect",
                 [("A0006","x","2030-01-01","X")])
            view("work_orders", "id asset_id kind day status priority hours note",
                 [("w","other","test","day","Open","p","1","")])
            for module, threshold, changed, expected in [(renewal,120,90,[2,1,1,1]),
                                                          (maintenance,100,201,[1,0,0,0])]:
                counts = []
                for phase, n in [("baseline",threshold), ("updated",threshold),
                                 ("updated",threshold), ("baseline",changed)]:
                    frame = module.transform(spark, phase)
                    counts.append(frame.filter(module.condition(n)).count())
                self.assertEqual(counts, expected)
            with TemporaryDirectory() as folder:
                gold(spark, renewal.transform(spark, "baseline"), renewal.condition(120), folder)
                url = "jdbc:derby:memory:t" + uuid4().hex + ";create=true"
                opts = dict(url=url, driver="org.apache.derby.jdbc.EmbeddedDriver")
                self.assertEqual(stage_gold(spark, folder + "/gold", "one", opts), (2, 2))
                self.assertEqual(spark.read.jdbc(url, "DEMO_STAGE").count(), 5)
        finally:
            spark.stop()
