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
    from pipeline.spec import adapter
    business = adapter(spec["template"])
    key = business.module.KEY
    digits = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"
    if key == "days_to_renewal":
        pattern = rf"(?:契約)?(?:更新まで)?(?:({digits})日(?:から|を))?({digits})日(?:以内)?"
    else:
        pattern = rf"供給先(?:数)?(?:が|を)?(?:({digits})(?:件)?(?:から|を))?({digits})(?:件)?(?:以上)?(?:の設備)?"
    match = re.fullmatch(pattern + r"(?:だけに絞って|に(?:変更)?(?:して(?:ください)?)?)?[。.!]?", text.replace(" ", ""))
    if not match:
        raise ValueError("例「120日を90日にして」「供給先が1,000以上の設備だけに絞って」")
    before, after = match.groups()
    if before and int(before.replace(",", "")) != spec["rule"][key]:
        raise ValueError("元の値が現在の仕様と一致しません")
    after = int(after.replace(",", ""))
    new = copy.deepcopy(spec)
    new["rule"][key] = after
    new["expected"] = business.expectations(new)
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
