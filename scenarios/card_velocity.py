"""カード決済 MVP。新しい案件で使うのは業務要件が一致した場合だけ。"""

from pipeline.card import datasets
from pipeline import card, notebook, oracle, screen
from pipeline import local

SCENARIOS = ("normal", "burst")
EXAMPLE = "specs/card.json"


def local_run(spec, scenario, root, spark):
    return local.run(spec, scenario, root, spark)


def validate(spec):
    for group, key, minimum, maximum in [
        ("rule", "window_minutes", 1, 1440),
        ("rule", "min_transactions", 2, 1000),
        ("fixture", "normal_cards", 1, 1000),
        ("fixture", "burst_count", 2, 1000),
        ("fixture", "spacing_seconds", 0, 86400),
    ]:
        n = spec[group][key]
        if type(n) is not int or not minimum <= n <= maximum:
            raise ValueError(f"{group}.{key} は {minimum}～{maximum} の整数です")


def transform_source():
    import inspect

    return inspect.getsource(card)


def expected_counts(spec, scenario):
    f = spec["fixture"]
    n = f["burst_count"]
    hit = (
        scenario == "burst"
        and n >= spec["rule"]["min_transactions"]
        and (spec["rule"]["min_transactions"] - 1) * f["spacing_seconds"]
        <= 60 * spec["rule"]["window_minutes"]
    )
    return (1, n) if hit else (0, 0)


def verify_database(cfg, loader, spec, scenario, version):
    import oracledb

    with oracledb.connect(user="CARD_DEMO", password=loader, dsn=cfg["dsn"]) as conn:
        c = conn.cursor()
        received = oracle.scalar(c, "select snapshot from demo_receipt where singleton=1")
        if received != version:
            raise RuntimeError("公開済みスナップショットが入力と異なります")
        count = oracle.scalar(c, "select count(*) from demo_alerts")
        expected = expected_counts(spec, scenario)
        rows = oracle.scalar(c, "select count(*) from demo_evidence")
        # 主キーと件数も照合するため、全 ID が期待する集合に含まれれば一致する。
        if (count, rows) != expected:
            raise ValueError(f"件数不一致 実測={(count, rows)} 期待={expected}")
        if rows and oracle.scalar(
            c,
            "select count(*) from demo_evidence where txn_id not in "
            "(select 'TEST-BURST-' || to_char(level - 1, 'FM0000') from dual connect by level <= :n)",
            n=rows,
        ):
            raise ValueError("根拠取引IDが入力と一致しません")

    return {
        "alerts": count,
        "evidence": rows,
        "expected": {"alerts": expected[0], "evidence": expected[1]},
        "login": "DEMO_VIEWER",
    }


def verify_screen(report, viewer, screenshot):
    screen.verify(report["screen"], viewer, report["alerts"], report["evidence"], screenshot)


def render(cfg, version, scenario, spec):
    settings = dict(cfg, fixture=spec["fixture"], rule=spec["rule"], showcase=spec["showcase"])
    return notebook.render(settings, version, scenario)


def preview(spec, scenario, directory):
    return notebook.preview(spec, scenario, directory)


def prepare_database(cfg, admin, loader, viewer):
    return oracle.schema(cfg, admin, loader, viewer)


def deploy(cfg, loader, release, wid):
    return oracle.deploy(cfg, loader, release, wid)


def expectations(spec):
    return {
        phase: list(expected_counts(spec, "normal" if phase == "normal" else "burst"))
        for phase in ("normal", "burst", "replay")
    }


def presentation(spec, scenario, report):
    fixture, rule = spec["fixture"], spec["rule"]
    normal = 2 * fixture["normal_cards"]
    extra = fixture["burst_count"] if scenario == "burst" else 0
    count = normal + extra
    alerts, rows = report["alerts"], report["evidence"]
    condition = f'{rule["window_minutes"]}分以内に{rule["min_transactions"]}件以上'
    transaction = "TEST-BURST-0000" if extra else "TEST-0000-0000"
    card_id = "TEST-BURST" if extra else "TEST-0000"
    interval = (extra - 1) * fixture["spacing_seconds"]
    focus = (f"追加した{extra}件は{fixture['spacing_seconds']}秒間隔です。"
             f"最初から最後までの{interval}秒と、判定の時間枠（{rule['window_minutes'] * 60}秒）を比べます。"
             if extra else "通常の取引は同じカードで2日間隔です。判定する時間枠に何件入るかを確認します。")
    detail = (f"{transaction} を含む{rows}件の決済時刻と金額を確認します。" if rows
              else "「該当する取引はありません」と表示されることを確認します。")
    return {
        "title": "短時間に集中したカード決済を見つける",
        "lead": f"同じカードで{condition}の決済を検出します。重複する検知区間は一つにまとめます。",
        "focus": focus,
        "flow_title": "AIDP で原本を整え、APEX で判定結果を確認",
        "metrics": [
            ("入力した取引", f"{count:,} 件", f"通常 {normal} 件 ＋ 追加 {extra} 件"),
            ("調査候補", f"{alerts} 件", "条件を満たした取引のまとまり"),
            ("根拠となる取引", f"{rows:,} 件", "調査候補に含まれる決済明細"),
        ],
        "trace": f"合成した取引 {transaction} が、検知条件の判定を経て画面にどう反映されるかをたどります。",
        "storage": [
            ("取引原本", "ファイルに保存", "AIDP で合成した決済日時と金額を格納", f"{count} 件", "JSON Lines"),
        ],
        "aidp": [
            ("Bronze", "原文を保存", "原本の取引 ID と入力元を保持", transaction, "原文・出所"),
            ("Silver", "形式を統一", "時刻を UTC にそろえ、同じ取引を除外", "00:00:00 UTC\n1,000 円", "日時・円建て金額"),
            ("Gold", "カード別に判定", condition, f"候補 {alerts} 件\n明細 {rows} 件", "集計・根拠明細"),
        ],
        "adb": [
            ("実テーブル", "集計を公開", "JDBC で受け取り、件数と合計金額を照合", f"明細 {rows} 件", "集計・明細"),
            ("APEX", "結果を確認", "アラート件数と根拠を表示", card_id if rows else "該当なし", "決済モニター"),
        ],
        "outcome": f"入力した{count}件から、調査候補{alerts}件と根拠明細{rows}件を確認します。",
        "screen_title": "カード決済モニター",
        "preview": [("アラート件数", f"{alerts} 件"), ("調査候補", card_id if rows else "該当なし"),
                    ("根拠となる取引", f"{transaction} を含む計{rows}件" if rows else "該当する取引はありません")],
        "steps": [
            ("アラート件数を見る", f"調査候補が{alerts}件と表示されます。"),
            ("調査候補を開く" if rows else "調査候補を確認",
             f"{card_id} のアラート ID を選択します。" if rows else f"今回は「{condition}」に該当するカードがありません。"),
            ("根拠を確かめる", detail),
        ],
    }
