import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from change_rule import amend
from pipeline.cloud import checked_plan, execute
from pipeline.environment import Unconfirmed, alloy_ready
from pipeline.notebook import render
from pipeline.spec import ROOT, datasets, snapshot, specification
from scenarios.card_velocity import expected_counts


class Contracts(unittest.TestCase):
    def setUp(self):
        self.spec = specification(ROOT / "specs/card.json")

    def test_conversation_edit_preserves_input(self):
        new = amend(self.spec, "5分を4分にして")
        self.assertEqual(datasets(self.spec, "burst"), datasets(new, "burst"))
        self.assertEqual(expected_counts(new, "burst"), (0, 0))
        self.assertNotEqual(snapshot(new, "burst")[0], snapshot(self.spec, "burst")[0])
        self.assertEqual(amend(self.spec, "７件に変更")["rule"]["min_transactions"], 7)
        for text in ("8分を4分にして", "もっと厳しく", "0分にして"):
            with self.assertRaises(ValueError):
                amend(self.spec, text)

    def test_discovery_without_card_or_compartment(self):
        from interview import discovery, save_brief

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memo = root / "memo.txt"
            memo.write_text("店舗の担当者が当日の補充を決めたい")
            facts = {
                "subject": "欠品",
                "decision": "当日の補充",
                "open_questions": ["どの棚を対象にするか"],
            }
            result = discovery(memo, root / "brief.json", facts)
            self.assertEqual(result["decision"], "当日の補充")
            self.assertNotIn("rule", result)
            self.assertNotIn("template", result)
            self.assertNotIn("compartment_id", result)
            with self.assertRaises(ValueError):
                save_brief(memo, root / "spec.json", facts)

    def test_notebook_cells_and_only_safe_fields(self):
        cfg = dict(
            bucket="demo",
            namespace="sample",
            object_endpoint="https://example.invalid",
            dsn="tls",
            credential_name="test_loader",
            credential_key="key",
            unused_password="secret-marker",
            **self.spec,
        )
        nb = render(cfg, "abc", ["raw/normal"])
        self.assertNotIn("secret-marker", json.dumps(nb))
        for cell in nb["cells"]:
            if cell["cell_type"] == "code":
                compile("".join(cell["source"]), cell["id"], "exec")
        self.assertEqual([c["cell_type"] for c in nb["cells"]], ["markdown", "code"] * 5)

    def test_destructive_plan_and_unconfirmed_alloy(self):
        with self.assertRaises(ValueError):
            checked_plan(
                [
                    {
                        "mode": "managed",
                        "address": "oci_objectstorage_bucket.demo",
                        "change": {"actions": ["delete", "create"]},
                    }
                ]
            )
        with self.assertRaises(Unconfirmed):
            alloy_ready({"procedures": {}}, "apply")

    def test_missing_target_resume_rechecks(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = Namespace(
                action="plan",
                scenario="normal",
                state=Path(tmp),
                env=str(ROOT / "env/oci.json"),
                spec=str(ROOT / "specs/card.json"),
            )
            cfg = json.loads(Path(args.env).read_text())
            args.env = str(Path(tmp) / "env.json")
            Path(args.env).write_text(json.dumps(cfg))
            self.assertEqual(execute(args, self.spec)["状態"], "ヒアリングで作成先を確認")
            args.action = "resume"
            self.assertEqual(execute(args, self.spec)["状態"], "ヒアリングで作成先を確認")
            cfg["compartment_id"] = "test-compartment"
            Path(args.env).write_text(json.dumps(cfg))
            with self.assertRaisesRegex(SystemExit, "⚠ 手動操作が必要です。構築を一時停止しています"):
                execute(args, self.spec)
            args.action = "status"
            state = execute(args, self.spec)
            self.assertIn("namespace", state["pause"]["理由"])
            self.assertNotIn("compartment_id", state["pause"]["理由"])
            self.assertEqual(state["completed"], [])
