class Unconfirmed(RuntimeError):
    pass


STEPS = {
    "DB公開": "transfer",
    "カタログ確認": "workbench",
    "DB検証": "apex",
    "Spark経路": "transfer",
    "Wallet": "wallet",
    "AI Agent": "agent",
    "基盤計画": "infra",
    "基盤作成": "infra",
    "接続": "infra",
    "スキーマ": "apex",
    "転送認証": "workbench",
    "計算環境": "workbench",
    "画面": "apex",
    "画面検証": "apex",
}


def alloy_ready(cfg, action):
    # Alloy が提供する手順は、実際に判明した工程だけ共通処理に接続する。
    # 証跡は互換方式を選ぶ根拠であり、対象上の実行結果は別途 result に保存する。
    needed = (STEPS[action],) if action in STEPS else ("infra",) if action in ("plan", "apply") else ()
    if action == "ノートブック":
        needed = ("storage", "transfer")
    if action in ("基盤計画", "基盤作成", "接続"):
        needed = ("infra", "resource_manager")
    if action in ("削除前確認", "AIDP整理", "バケット整理", "Destroy", "削除確認", "スタック削除"):
        needed = ("resource_manager", "cleanup")
    pending = []
    for step in needed:
        entry = cfg.get("procedures", {}).get(step, {})
        if (
            entry.get("mode") != "oci-compatible"
            or not entry.get("evidence")
            or not entry.get("checked_on")
        ):
            pending.append(step)
    if pending:
        raise Unconfirmed(
            "提供元の仕様または読取プローブ結果を docs/compatibility.md と環境設定に記録する工程: "
            + ", ".join(pending)
        )
