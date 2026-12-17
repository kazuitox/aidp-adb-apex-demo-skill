import sqlite3

from . import card
from .spec import snapshot


def run(spec, scenario, root, spark):
    version, inputs = snapshot(spec, scenario)
    out = root / version
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, body in inputs.items():
        path = out / (name + ".jsonl")
        path.write_bytes(body)
        paths.append(str(path))
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    raw = card.bronze(spark, paths, str(out / "bronze"))
    data = card.silver(spark, raw, str(out / "silver"))
    evidence = card.gold(spark, data, spec["rule"], str(out / "gold")).collect()
    with sqlite3.connect(root / "preview.db") as db:
        db.execute(
            "create table if not exists evidence(alert_id,txn_id primary key,card_id,event_sec,amount_yen)"
        )
        db.execute("delete from evidence")
        db.executemany("insert into evidence values(?,?,?,?,?)", [tuple(r) for r in evidence])
        counts = db.execute("select count(distinct alert_id), count(*) from evidence").fetchone()
    return {
        "target": "local-spark-sqlite",
        "scenario": scenario,
        "snapshot": version,
        "alerts": counts[0],
        "evidence": counts[1],
        "transactions": sorted(r.txn_id for r in evidence),
    }
