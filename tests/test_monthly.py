import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from interview import save_brief
from pipeline.data_plan import proposal
from pipeline.spec import ROOT, adapter, read, snapshot_id, specification
from pipeline.slides import write_slides
from scenarios import monthly


EXAMPLE = ROOT / "examples/monthly-facts.json"


def approved(choice="A", direction="減少"):
    facts = read(EXAMPLE)
    facts["confirmed"] = [f"案{choice}でAIDP内合成を確認"]
    facts["data_plan"]["direction"] = direction
    facts["data_approval"] = {"choice": choice, "code": proposal(facts)["確認コード"][choice]}
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "plan.json"
        save_brief(EXAMPLE, path, facts)
        return specification(path)


def notebook(spec, phase):
    cfg = dict(bucket="sample", namespace="test", dsn="tls", credential_name="loader", credential_key="password")
    return adapter("monthly").render(cfg, snapshot_id(spec, phase), phase, spec)


class Design(unittest.TestCase):
    def test_three_options_and_confirmation(self):
        draft = read(EXAMPLE)
        rows = proposal(draft)["比較"]
        self.assertEqual(proposal(draft)["画面の期待件数"], dict(baseline=2, updated=4, replay=4))
        self.assertEqual([x["合計行数"] for x in rows.values()], [700, 13000, 125000])
        with self.assertRaisesRegex(ValueError, "利用者"):
            adapter("monthly").validate(draft)
        for choice in "ABC":
            spec = approved(choice)
            self.assertEqual(len(spec["expected"]["baseline"]), 2)
            self.assertEqual(len(spec["expected"]["updated"]), 4)
            self.assertEqual(spec["expected"]["replay"], spec["expected"]["updated"])
            spec["data_plan"]["options"][0]["months"] += 1
            with self.assertRaisesRegex(ValueError, "利用者"):
                notebook(spec, "baseline")
        spec = approved()
        spec["data_approval"]["choice"] = "B"
        with self.assertRaises(ValueError):
            notebook(spec, "updated")
        draft["data_plan"]["options"].pop()
        with self.assertRaises(ValueError):
            proposal(draft)

    def test_confirmation_and_limits(self):
        draft = read(EXAMPLE)
        draft["data_approval"] = {"choice": "A", "code": proposal(draft)["確認コード"]["A"]}
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "confirmed"):
                save_brief(EXAMPLE, Path(folder) / "draft.json", draft)
        draft["data_plan"]["options"][2]["months"] = 60
        with self.assertRaisesRegex(ValueError, "25万行"):
            proposal(draft)
        changed = approved()
        changed["rule"]["change_pct"] = 60
        with self.assertRaisesRegex(ValueError, "再提示"):
            adapter("monthly").validate(changed)

    def test_deferred_and_reproducible(self):
        spec = approved("B")
        spec["dsn"] = "must-not-override"
        with patch("random.Random", side_effect=AssertionError("PC 生成")):
            nb = notebook(spec, "updated")
            with self.assertRaises(ValueError):
                adapter("monthly").local_run(spec, "baseline", None, None)
        text = json.dumps(nb)
        self.assertNotIn("must-not-override", text)
        self.assertNotIn("githubusercontent", text)
        self.assertIn('originals = generate(', text)
        self.assertIn("stage_gold", text)
        self.assertNotEqual(snapshot_id(spec, "updated"), snapshot_id(approved(), "updated"))
        plan = spec["data_plan"]
        first = monthly.generate(plan, plan["options"][0], "baseline")
        again = monthly.generate(plan, plan["options"][0], "baseline")
        self.assertEqual(first, again)
        self.assertNotEqual(first, monthly.generate(plan, plan["options"][0], "updated"))
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "slides.html"
            report = dict(alerts=2, evidence=2, total=240, details={"E00001": "a", "E00002": "b"})
            write_slides(target, spec, "baseline", report)
            self.assertIn("13,000 行", target.read_text())
            self.assertNotIn("GitHub", target.read_text())

    def test_notebook_on_spark(self):
        from pyspark.sql import SparkSession

        spark = (SparkSession.builder.master("local[2]").appName("monthly")
                 .config("spark.sql.shuffle.partitions", 2).config("spark.ui.enabled", "false").getOrCreate())
        self.addCleanup(spark.stop)
        for phase, direction in [("baseline", "減少"), ("updated", "減少"), ("updated", "減少"), ("updated", "増加")]:
            spec = approved(direction=direction)
            cells = notebook(spec, phase)["cells"]
            with tempfile.TemporaryDirectory() as folder:
                scope = {"spark": spark, "base": folder}
                for cell in cells[2:-2]:
                    if cell["cell_type"] == "code":
                        exec("".join(cell["source"]), scope)
                self.assertEqual(dict(scope["actual"]), spec["expected"][phase])
                frames = scope["raw"]
                frames["events"] = frames["events"].limit(1)
                with self.assertRaisesRegex(ValueError, "参照先"):
                    monthly.check_raw(frames, scope["size"], spec["data_plan"]["start"])
