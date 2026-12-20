"""月次の増減と関連事象を照合するデモ。CSV は Notebook 内でのみ生成する。"""
from datetime import date

TITLE = "月次変動の要確認対象"
METRIC = "直近実績の合計"
UNIT = "件"
KEY = "change_pct"
LIMIT = 100
FILES = ()


def describe(plan, option):
    for field in ("entity", "measure", "event"):
        label = plan.get(field)
        if not isinstance(label, str) or not label.strip() or len(label) > 24 or not label.isprintable():
            raise ValueError(field)
    if plan["direction"] not in ("増加", "減少"):
        raise ValueError("増加・減少を指定してください")
    start = date.fromisoformat(plan["start"])
    size, months = option["entities"], option["months"]
    if (start.day != 1 or type(size) is not int or type(months) is not int
            or not 10 <= size <= 20000 or not 2 <= months <= 60 or size * months > 250000):
        raise ValueError("月初開始、10〜20,000対象、2〜60か月、履歴25万行以内で設計してください")
    initial, added = plan["initial"], plan["added"]
    if (type(initial) is not int or type(added) is not int
            or min(initial, added) < 1 or initial + added > min(8, size - 2)):
        raise ValueError("初回と追加は各1件以上、合計8件以内です")
    year, month = divmod(start.year * 12 + start.month - 1 + months - 1, 12)
    end = date(year, month + 1, 1)
    return {"用途": option["purpose"], "期間": f"{start:%Y-%m}〜{end:%Y-%m}",
            "月数": months, "対象マスタ": size, "実績": size * months,
            "事象集計": size * months, "合計行数": size * (1 + 2 * months)}


def generate(plan, option, phase):
    import csv
    import io
    import random
    from datetime import date

    rng = random.Random(plan["seed"])
    start = date.fromisoformat(plan["start"])
    size, months = option["entities"], option["months"]
    count = plan["initial"] + (plan["added"] if phase == "updated" else 0)
    sign = 1 if plan["direction"] == "増加" else -1
    files = {}

    def writer(name, columns):
        files[name] = io.StringIO()
        out = csv.writer(files[name], lineterminator="\n")
        out.writerow(columns)
        return out

    master = writer("entities", ["entity_id", "entity_name", "measure", "event_name"])
    actual = writer("activity", ["entity_id", "period", "amount"])
    events = writer("events", ["entity_id", "period", "event_count"])
    for i in range(1, size + 1):
        key = f"E{i:05d}"
        master.writerow([key, plan["entity"] + key, plan["measure"], plan["event"]])
        base = (1 + i % 10) * 100
        for offset in range(months):
            year, month = divmod(start.year * 12 + start.month - 1 + offset, 12)
            period = date(year, month + 1, 1).isoformat()
            amount = base * rng.randint(90, 110) // 100
            issues = rng.randint(0, 1)
            if offset == months - 2:
                amount = base
            if offset == months - 1:
                # 対照群として実績だけが変動する対象を1件残す。
                if i <= count or i == size:
                    amount = base * (100 + sign * (40 + (i - 1) % 3 * 20)) // 100
                if i <= count:
                    issues = 2 + i % 3
            actual.writerow([key, period, amount])
            events.writerow([key, period, issues])
    return {name: stream.getvalue().encode("utf-8") for name, stream in files.items()}


def check_raw(frames, option, start):
    from pyspark.sql import functions as F

    size, months = option["entities"], option["months"]
    master = frames["entities"]
    if master.count() != size or master.select("entity_id").distinct().count() != size:
        raise ValueError("対象マスタの件数または重複を確認してください")
    keys = ["entity_id", "period"]
    periods = F.sequence(F.to_date(F.lit(start)), F.add_months(F.to_date(F.lit(start)), months - 1),
                         F.expr("interval 1 month"))
    grid = master.select("entity_id", F.explode(periods).alias("period")).withColumn("period", F.col("period").cast("string"))
    for name, frame in frames.items():
        missing = F.lit(False)
        for column in frame.columns:
            missing = missing | F.col(column).isNull() | (F.trim(F.col(column)) == "")
        if frame.filter(missing).take(1):
            raise ValueError(name + " に欠損があります")
        if name != "entities":
            if frame.count() != size * months or grid.join(frame, keys, "left_anti").take(1):
                raise ValueError(name + " の参照先・重複・期間が不正です")
    print("対象数", size, "履歴各", size * months, "行。欠損・重複・参照整合性を確認済み")


def transform(spark, phase):
    return spark.sql("""
        with history as (
            select *, lag(cast(amount as bigint)) over(partition by entity_id order by period) as prior_amount,
                   row_number() over(partition by entity_id order by period desc) as rn
            from activity join events using(entity_id, period) join entities using(entity_id)
        )
        select entity_id alert_id, entity_name, concat(entity_id, '/', period) detail_id,
               concat(period, ' ', measure, ' 前月 ', prior_amount, ' → 当月 ', amount,
                      ' / ', event_name, ' ', event_count, '件') reason,
               cast(amount as bigint) metric_value, cast(event_count as int) issues,
               (cast(amount as bigint) - prior_amount) * 100 / prior_amount as delta
        from history where rn = 1
    """)


def condition(n, plan):
    return ("delta" if plan["direction"] == "増加" else "-delta") + f" >= {n} and issues >= 2"


def expected(phase, n, plan):
    count = plan["initial"] + (plan["added"] if phase == "updated" else 0)
    sign = 1 if plan["direction"] == "増加" else -1
    result = {}
    for i in range(1, count + 1):
        pct = (40, 60, 80)[(i - 1) % 3]
        if pct >= n:
            result[f"E{i:05d}"] = (i + 1) * (100 + sign * pct)
    return result


def explain(phase, n, plan, option):
    period = describe(plan, option)["期間"]
    return (period, f'{plan["entity"]}・{plan["measure"]}・{plan["event"]}', "対象ID・月で結合し前月と比較",
            f'{plan["measure"]}が前月比{n}%以上{plan["direction"]}し、{plan["event"]}が2件以上',
            '直近月の変動と事象が重なる対象を確認します。変動のみの対象は除外します。')
