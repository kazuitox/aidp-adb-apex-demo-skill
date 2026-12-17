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
