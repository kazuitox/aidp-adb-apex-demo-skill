"""試作案件だけで使う架空の試算。デモ構築用の原本は生成しない。"""

from datetime import date


def estimate(inputs):
    """整数金額、出金後に当日入金する簡易試算。未定の発売日は推測しない。"""
    paid = date.fromisoformat(inputs["payment"])
    due = date.fromisoformat(inputs["due"])
    launch = date.fromisoformat(inputs["planned"])
    actual = inputs.get("actual")
    return dict(margin=inputs["sales"] - inputs["cost"],
                shortage=max(0, inputs["cost"] - inputs["cash"] - (inputs["sales"] if paid < due else 0)),
                test_gap=(date.fromisoformat(inputs["next_test"]) - launch).days,
                delay=(date.fromisoformat(actual) - launch).days if actual else None,
                remaining=max(0, inputs["restriction"] - inputs["purchase"]),
                reserved=inputs["reserved"])
