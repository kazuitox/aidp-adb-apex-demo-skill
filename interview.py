"""ヒアリングの記録と、合意した題材の実行仕様への変換。Codex が 利用者 に代わって操作する。"""

import argparse
import json
import os
import tempfile
from pathlib import Path

from pipeline.spec import ROOT, adapter, digest, read, specification

BUSINESS_FIELDS = (
    "template",
    "rule",
    "data_plan",
    "subject",
    "audience",
    "observation",
    "decision",
    "raw_data",
    "processing",
    "showcase",
    "screen",
    "assumptions",
    "confirmed",
    "open_questions",
)


def save_new(destination, data, validator=None):
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        draft = Path(directory) / "draft.json"
        draft.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if validator:
            validator(draft)
        os.link(draft, destination)


def discovery(memo, destination, facts):
    # 未定の項目は空のまま。業務の種類や技術パラメーターを推定値で補わない。
    brief = {key: facts[key] for key in BUSINESS_FIELDS if key in facts}
    brief.update(status="ヒアリング中", memo_sha256=digest(memo.read_bytes()))
    save_new(destination, brief)
    return brief


def save_brief(memo, destination, facts):
    business = adapter(facts.get("template"))
    spec = read(ROOT / business.EXAMPLE) if business.EXAMPLE else {"template": facts["template"]}
    for key in ("audience", "observation", "decision", "showcase", "assumptions", "rule"):
        spec[key] = facts[key]
    for key in ("data_plan", "data_approval", "design", "subject", "screen", "raw_data", "processing"):
        if key in facts:
            spec[key] = facts[key]
    spec["source"] = {
        "memo_sha256": digest(memo.read_bytes()),
        "confirmed": facts["confirmed"],
        "open_questions": facts.get("open_questions", []),
    }
    if not isinstance(spec["source"]["confirmed"], list):
        raise ValueError("confirmed は確認済みの業務事項の配列です")
    if business.synthetic and not any(isinstance(s, str) and s.strip() for s in facts["confirmed"]):
        raise ValueError("生成方法と選択した案について利用者の回答を confirmed に記録してください")
    spec["expected"] = business.expectations(spec)
    save_new(destination, spec, specification)
    return spec


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memo", type=Path)
    parser.add_argument("--propose-data", action="store_true")
    parser.add_argument("--confirm-data", help="利用者が設計と規模を承認した案の確認コード")
    parser.add_argument("--facts", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--build-spec", action="store_true", help="合意済みの template を使い実行仕様を生成"
    )
    args = parser.parse_args()
    facts = read(args.facts)
    if args.propose_data:
        from pipeline.data_plan import proposal
        print(json.dumps(proposal(facts), ensure_ascii=False, indent=2))
        raise SystemExit
    if not args.memo or not args.out:
        parser.error("--memo と --out を指定してください")
    if args.build_spec:
        if adapter(facts.get("template")).synthetic:
            if not args.confirm_data:
                parser.error("利用者が選択・確認した案の --confirm-data が必要です")
            facts["data_approval"] = {"choice": args.confirm_data.split("-")[0], "code": args.confirm_data}
        print(json.dumps(save_brief(args.memo, args.out, facts)["expected"], ensure_ascii=False))
    else:
        discovery(args.memo, args.out, facts)
        print("ヒアリング記録を保存しました", args.out)
