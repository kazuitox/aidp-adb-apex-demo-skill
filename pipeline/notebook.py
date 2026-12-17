import inspect

from . import card, publish


def publish_source():
    return inspect.getsource(publish.stage_gold) + "\n" + inspect.getsource(publish.publish)


def render(cfg, version, scenario):
    cells = []
    fixture = {k: cfg["fixture"][k] for k in ("normal_cards", "burst_count", "spacing_seconds")}
    rule = {k: cfg["rule"][k] for k in ("window_minutes", "min_transactions")}

    def cell(kind, body):
        content = {
            "cell_type": kind,
            "id": f"step-{len(cells)}",
            "metadata": {},
            "source": body.splitlines(True),
        }
        if kind == "code":
            content.update(execution_count=None, outputs=[])
        cells.append(content)

    prefix = f"oci://{cfg['bucket']}@{cfg['namespace']}/"
    run_prefix = cfg.get("run_prefix", "preview")
    cell(
        "markdown",
        "# カード決済の調査候補を見つける\n"
        + cfg["showcase"]
        + "\n\n同じカードの %d 分以内の取引が %d 件以上なら調査候補です。時刻は UTC、金額は円です。"
        % (cfg["rule"]["window_minutes"], cfg["rule"]["min_transactions"]),
    )
    cell(
        "code",
        "spark.conf.set('spark.sql.session.timeZone', 'UTC')\n"
        f"snapshot_id = {version!r}\n"
        f"base = {prefix!r} + 'runs/' + {run_prefix!r}\nrule = {rule!r}",
    )
    cell(
        "markdown",
        "## 合成データの生成\n仕様の件数と間隔から架空の決済を生成し、実行ごとに原本を保存します。"
        "normal は通常分、burst は通常分と追加分です。出力名と行数を確認します。",
    )
    cell(
        "code",
        inspect.getsource(card.datasets)
        + f"\noriginals = datasets({{'fixture': {fixture!r}}}, {scenario!r})\n"
        + "inputs = []\n"
        "for name, body in originals.items():\n"
        "    path = base + '/raw/' + name\n"
        "    lines = body.decode('utf-8').splitlines()\n"
        "    spark.createDataFrame(lines, 'string').coalesce(1).write.text(path)\n"
        "    inputs.append(path)\n"
        "    print(name, len(lines), '件')",
    )
    for title, desc, func, action in [
        (
            "Bronze",
            "取引の原文と入力ファイル名を Parquet に保存します。先頭の行で原本を確認します。",
            card.bronze,
            "raw = bronze(spark, inputs, base + '/bronze')\nraw.show(2, truncate=False)",
        ),
        (
            "Silver",
            "日時と金額の型を揃え、同一取引を取り除きます。カード ID と取引件数を確認します。",
            card.silver,
            "data = silver(spark, raw, base + '/silver')\ndata.groupBy('card_id').count().show()",
        ),
        (
            "Gold",
            "期間内の取引を数え、重なる検知を統合します。集計と根拠明細を別々に保存し、件数を照合します。",
            card.gold,
            "ev = gold(spark, data, rule, base + '/gold')\nspark.read.parquet(base + '/gold/alerts').show()\nev.orderBy('event_sec').show()",
        ),
    ]:
        cell("markdown", "## " + title + "\n" + desc)
        cell("code", inspect.getsource(func) + "\n" + action)
    cell(
        "markdown",
        "## ADB に公開する\nGold の集計・明細と確認用1行を Spark JDBC で DEMO_STAGE に直接書き込みます。ADB が件数と金額を検証し、実テーブルを更新します。最後の件数を APEX と照合してください。",
    )
    safe = {k: cfg[k] for k in ("dsn", "credential_name", "credential_key")}
    cell(
        "code",
        publish_source() + f"\npublish(spark, aidputils, {safe!r}, base + '/gold', snapshot_id)",
    )
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}},
        "cells": cells,
    }


def preview(spec, scenario, directory):
    """実機がないときも 利用者 が同一の加工セルを実行・説明できるファイルを生成する。"""
    from .spec import snapshot_id

    directory.mkdir(parents=True, exist_ok=True)
    version = snapshot_id(spec, scenario)
    nb = render(
        dict(
            spec,
            bucket="preview",
            namespace="preview",
            dsn="",
            credential_name="",
            credential_key="",
        ),
        version,
        scenario,
    )
    start = (
        "from pyspark.sql import SparkSession\nimport tempfile\n"
        "spark = SparkSession.builder.master('local[2]').appName('AIDP demo').getOrCreate()\n"
        "spark.conf.set('spark.sql.session.timeZone', 'UTC')\n"
        "base = tempfile.mkdtemp(prefix='card-demo-')\n"
        f"rule = {spec['rule']!r}\n"
    )
    nb["cells"][1]["source"] = start.splitlines(True)
    nb["cells"][-2]["source"] = [
        "## 実機での ADB 公開\n",
        "以下は実環境用の関数定義です。クラウドの run では接続情報を解決し、この関数を呼び出します。",
    ]
    nb["cells"][-1]["source"] = publish_source().splitlines(True)
    import json

    dest = directory / "card.ipynb"
    dest.write_text(json.dumps(nb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"notebook": str(dest), "環境": "ローカル説明用", "snapshot": version}
