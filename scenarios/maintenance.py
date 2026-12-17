"""設備ごとの最新点検と作業指示の有無を照合する。"""

FILES = ("assets", "inspections", "work_orders")
TITLE = "設備保全・作業指示の確認"
UNIT = "設備"
METRIC = "供給先数（延べ）"
KEY = "min_customers"
LIMIT = 1000000
EXAMPLE = "specs/maintenance.json"


def transform(spark, phase):
    orders = spark.table("work_orders")
    if phase == "updated":
        extra = spark.createDataFrame(
            [("DEMO001", "A0006", "Inspection", "2025-12-31", "Open", "P1", "2.0", "")],
            orders.schema,
        )
        orders = orders.unionByName(extra)
    orders.createOrReplaceTempView("current_orders")
    return spark.sql("""
        with ranked as (
            select *, row_number() over(partition by asset_id order by
                to_date(inspection_date) desc, inspection_id desc) as rn from inspections
        )
        select asset_id alert_id, concat(asset_type, ' / ', region) entity_name,
               inspection_id detail_id, concat(inspection_date, ' / ', noted_defect, ' / 作業指示なし') reason,
               cast(customers_served as bigint) metric_value, noted_defect
        from assets join ranked using(asset_id)
        left anti join current_orders using(asset_id)
        where rn = 1
    """)


def condition(n):
    return f"noted_defect not in ('None', '') and metric_value >= {n}"


def expected(phase, n):
    rows = {"A0006": 1861, "A0007": 1231, "A0014": 115, "A0018": 216}
    if phase == "updated":
        del rows["A0006"]
    return {key: value for key, value in rows.items() if value >= n}


def explain(phase, n):
    return ("公式データのみ" if phase == "baseline" else "A0006 に練習用の作業指示を1件追加",
            "設備・点検・作業指示", "最新点検と指示を照合",
            f"最新点検で不具合あり、作業指示の履歴なし、供給先{n:,}以上",
            "供給先数と点検結果から確認順を決めます。指示の未登録だけで対応漏れとは断定しません。")
