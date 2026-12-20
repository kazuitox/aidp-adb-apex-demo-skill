import sqlite3

from . import samples
from .spec import adapter, snapshot_id


def run(spec, scenario, root, spark):
    business = adapter(spec["template"])
    if business.synthetic:
        raise ValueError("合成データは AIDP 内で生成します。run を使用してください")
    model = business.module
    version = snapshot_id(spec, scenario)
    out = root / version
    out.mkdir(parents=True, exist_ok=True)
    base = str(out)
    raw = samples.bronze(spark, samples.datasets(business.files), base)
    data = samples.silver(spark, raw, model.transform, scenario, base)
    evidence = samples.gold(spark, data, model.condition(spec["rule"][model.KEY]), base)
    with sqlite3.connect(root / (spec["template"] + ".db")) as db:
        db.execute("create table if not exists evidence(alert_id,entity_name,detail_id primary key,reason,metric_value)")
        db.execute("delete from evidence")
        db.executemany("insert into evidence values(?,?,?,?,?)", [tuple(r) for r in evidence.collect()])
        rows = db.execute("select alert_id, detail_id, metric_value from evidence order by alert_id").fetchall()
        report = business.report(spec, scenario, rows)
    return dict(report, target="local-spark-sqlite", scenario=scenario, snapshot=version)
