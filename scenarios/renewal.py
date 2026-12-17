"""契約更新リスク管理。契約・利用・サポートを同一週の顧客単位で結合する。"""

FILES = ("renewal_risk_accounts", "product_usage_by_account", "support_health_by_account")
TITLE = "契約更新リスク管理"
UNIT = "社"
METRIC = "対象 ARR（USD）"
KEY = "days_to_renewal"
LIMIT = 365
EXAMPLE = "specs/renewal.json"


def transform(spark, phase):
    week = "2026-07-27" if phase == "baseline" else "2026-08-03"
    return spark.sql(f"""
        select account_id alert_id, concat(account_name, ' / ', owner) entity_name,
               concat(account_id, '/', week_start) detail_id,
               concat(week_start, ' 更新まで', days_to_renewal, '日 / 利用 ', usage_delta_pct,
                      '% / 未解決 ', open_escalations, '件') reason,
               cast(arr_usd as bigint) metric_value, cast(days_to_renewal as int) days_left,
               cast(usage_delta_pct as double) usage_delta, cast(open_escalations as int) unresolved
        from renewal_risk_accounts
        join product_usage_by_account using (account_id, week_start, week_end, account_name, region, segment)
        join support_health_by_account using (account_id, week_start, week_end, account_name, region, segment)
        where week_start = '{week}'
    """)


def condition(n):
    return f"days_left <= {n} and usage_delta < 0 and unresolved >= 2"


def expected(phase, n):
    # 固定CSVで利用減少・未解決2件以上を満たす顧客（期限条件の適用前）。
    rows = [("acct_002", 105, 1800000), ("acct_011", 67, 1950000), ("acct_004", 140, 2100000)]
    if phase == "updated":
        rows = [("acct_011", 60, 1950000)]
    return {key: value for key, days, value in rows if days <= n}


def explain(phase, n):
    week = "2026-07-27" if phase == "baseline" else "2026-08-03"
    return (week + " の週", "契約・利用・サポート", "顧客と週で結合",
            f"更新まで{n}日以内、利用減少、未解決エスカレーション2件以上",
            "更新までの日数、利用増減率、未解決件数から担当者のフォロー順を決めます。")
