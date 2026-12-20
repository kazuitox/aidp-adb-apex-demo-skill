"""合成データの設計、規模の選択と利用者の確認を結び付ける。"""
import inspect
import json

from .spec import adapter, digest


def proposal(facts):
    model = adapter(facts["template"]).module
    plan = facts.get("data_plan") or {}
    if not hasattr(model, "generate") or plan.get("method") != "aidp_synthetic":
        raise ValueError("題材とデータ生成方式が一致しません")
    options = plan.get("options")
    if not isinstance(options, list) or len(options) != 3:
        raise ValueError("件数・期間を比較できる3案が必要です")
    if plan.get("recommended") not in ("A", "B", "C") or not plan.get("reason", "").strip():
        raise ValueError("推奨案と理由が必要です")
    if type(plan.get("seed")) is not int:
        raise ValueError("固定シードが必要です")
    rows = {}
    for key, option in zip("ABC", options):
        if not option.get("purpose", "").strip():
            raise ValueError("各案の用途が必要です")
        rows[key] = model.describe(plan, option)
    if len({(o["entities"], o["months"]) for o in options}) != 3:
        raise ValueError("3案の件数または期間を変えてください")
    threshold = facts["rule"].get(model.KEY)
    if type(threshold) is not int or not 0 <= threshold <= model.LIMIT:
        raise ValueError("判定条件を確認してください")
    counts = {phase: len(model.expected(phase, threshold, plan)) for phase in ("baseline", "updated")}
    counts["replay"] = counts["updated"]
    result = {"画面の期待件数": counts, "方式": "AIDP Notebook 内で合成", "設計": plan, "比較": rows,
              "条件": facts["rule"], "判断": facts["decision"], "見せ場": facts["showcase"],
              "仮定": facts["assumptions"], "題材": facts["template"]}
    raw = json.dumps(result, sort_keys=True) + inspect.getsource(model)
    result["確認コード"] = {k: k + "-" + digest((raw + k).encode())[:16] for k in rows}
    return result


def selected(spec):
    codes = proposal(spec)["確認コード"]
    approval = spec.get("data_approval", {})
    key = approval.get("choice")
    if key not in codes or approval.get("code") != codes[key]:
        raise ValueError("データ設計・規模の選択と利用者の確認が必要です。変更時は再提示してください")
    plan = spec["data_plan"]
    return plan, plan["options"]["ABC".index(key)]
