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
