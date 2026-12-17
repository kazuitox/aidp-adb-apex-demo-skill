"""MVP が扱う単位つきの自然言語編集。自由なヒアリングと曖昧さの確認は START.md に従う。"""

import argparse
import copy
import json
import re
import unicodedata
from pathlib import Path

from pipeline.spec import specification


def amend(spec, request):
    text = unicodedata.normalize("NFKC", request).strip()
    match = re.fullmatch(
        r"(?:検知(?:条件|時間|件数)(?:を|は)?)?\s*(?:(\d+)\s*(分|件)(?:から|を))?\s*"
        r"(\d+)\s*(分|件)(?:以内|以上)?(?:に(?:して(?:ください)?|変更(?:して)?|する)?)?[。.!！]?",
        text,
    )
    if not match:
        raise ValueError("変更する条件を確認してください。例「5分を4分にして」「7件に変更」")
    before, unit_before, after, unit = match.groups()
    key = {"分": "window_minutes", "件": "min_transactions"}[unit]
    if before and (unit_before != unit or int(before) != spec["rule"][key]):
        raise ValueError("元の値または単位が現在の仕様と一致しません")
    new = copy.deepcopy(spec)
    new["rule"][key] = int(after)
    maximum, minimum = (1440, 1) if unit == "分" else (1000, 2)
    if not minimum <= int(after) <= maximum:
        raise ValueError("対応範囲外の条件です")
    from scenarios.card_velocity import expected_counts

    new["expected"] = {
        phase: list(expected_counts(new, "normal" if phase == "normal" else "burst"))
        for phase in ("normal", "burst", "replay")
    }
    new.setdefault("changes", []).append(
        {"request": request, "field": key, "before": spec["rule"][key], "after": int(after)}
    )
    return new


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source")
    p.add_argument("destination", type=Path)
    p.add_argument("request")
    args = p.parse_args()
    result = amend(specification(args.source), args.request)
    with args.destination.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
