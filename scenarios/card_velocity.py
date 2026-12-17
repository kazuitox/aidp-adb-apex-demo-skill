"""カード決済 MVP。新しい案件で使うのは業務要件が一致した場合だけ。"""

import json
from datetime import datetime, timedelta, timezone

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


def datasets(spec, scenario):
    fixture = spec["fixture"]
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def row(card, i, elapsed):
        time = (base + timedelta(seconds=elapsed)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"txn_id": f"{card}-{i:04}", "card_id": card, "event_utc": time, "amount_yen": 1000 + i}

    result = {
        "normal": [
            row(f"TEST-{c:04}", i, 2 * 86400 * i + c)
            for c in range(fixture["normal_cards"])
            for i in range(2)
        ]
    }
    if scenario == "burst":
        result["additional"] = [
            row("TEST-BURST", i, i * fixture["spacing_seconds"]) for i in range(fixture["burst_count"])
        ]
    return {
        key: "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode()
        for key, rows in result.items()
    }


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
        c.execute("select txn_id from demo_evidence order by txn_id")
        txns = [row[0] for row in c]
    expected = expected_counts(spec, scenario)
    if (count, len(txns)) != expected:
        raise ValueError(f"件数不一致 実測={(count, len(txns))} 期待={expected}")
    if txns != [f"TEST-BURST-{i:04}" for i in range(expected[1])]:
        raise ValueError("根拠取引IDが入力と一致しません")

    return {
        "alerts": count,
        "evidence": txns,
        "expected": {"alerts": expected[0], "evidence": expected[1]},
        "login": "DEMO_VIEWER",
    }


def verify_screen(report, viewer, screenshot):
    screen.verify(report["screen"], viewer, report["alerts"], report["evidence"], screenshot)


def render(cfg, version, keys, spec):
    return notebook.render(dict(cfg, rule=spec["rule"], showcase=spec["showcase"]), version, keys)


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
