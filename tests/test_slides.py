import tempfile
import unittest
from pathlib import Path

from pipeline.slides import write_slides
from pipeline.spec import ROOT, specification


class Slides(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "slides.html"
        self.spec = specification(ROOT / "specs/renewal.json")

    def test_zero_result_and_rule_change(self):
        self.spec["rule"]["days_to_renewal"] = 30
        self.spec["audience"] = "<script>unsafe()</script>"
        for scenario in ("baseline", "updated"):
            write_slides(self.path, self.spec, scenario, {"alerts": 0, "evidence": 0, "total": 0, "details": {}})
            html = self.path.read_text()
            self.assertEqual(html.count("<section "), 4)
            self.assertIn("0 社", html)
            self.assertIn("30日以内", html)
            self.assertIn("該当する対象はありません", html)
            self.assertIn("APEX の画面例", html)
            self.assertNotIn("<script>unsafe()", html)

    def test_flow_groups_artifacts_by_resource(self):
        write_slides(self.path, self.spec, "updated", {"alerts": 1, "evidence": 1, "total": 1950000, "details": {"acct_011": "id"}})
        flow = self.path.read_text().split('<section id="s3">')[1].split("</section>")[0]
        groups = flow.split('<div class="resource ')[1:]
        self.assertEqual(len(groups), 3)
        for group, resource, artifacts in zip(groups, ["Object Storage", "AIDP", "ADB"],
                                             [["CSV 原本"], ["Bronze", "Silver", "Gold"], ["実テーブル", "APEX"]]):
            self.assertIn(f"<h3>{resource}</h3>", group)
            self.assertEqual([part.split("</h4>")[0] for part in group.split("<h4>")[1:]], artifacts)

    def test_verified_screen_is_embedded(self):
        shot = self.path.with_suffix(".png")
        shot.write_bytes(b"\x89PNG\r\n\x1a\nexample")
        report = dict(environment="oci", alerts=1, evidence=1, total=1950000, details={"acct_011": "id"}, apex_version="26.2", screen="private-url")
        env = dict(region="ap-tokyo-1", demo_id="test", compute_count=2, storage_gb=20, compute="Spark")
        write_slides(self.path, self.spec, "updated", report, environment=env, screenshot=shot)
        html = self.path.read_text()
        self.assertIn("data:image/png;base64,iVBOR", html)
        self.assertIn("ap-tokyo-1", html)
        self.assertIn("APEX 26.2", html)
        self.assertIn("根拠明細1件", html)
        self.assertNotIn("private-url", html)
        self.assertNotIn(str(shot), html)
