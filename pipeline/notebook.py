import inspect

from . import card, publish


def render(cfg, version, keys):
    cells = []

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
    web = f"{cfg['object_endpoint']}/n/{cfg['namespace']}/b/{cfg['bucket']}/o/"
    cell(
        "markdown",
        "# カード決済の調査候補を見つける\n"
        + cfg["showcase"]
        + "\n\n同じカードの %d 分以内の取引が %d 件以上なら調査候補です。時刻は UTC、金額は円です。"
        % (cfg["rule"]["window_minutes"], cfg["rule"]["min_transactions"]),
    )
    cell(
        "code",
        "import uuid\nspark.conf.set('spark.sql.session.timeZone', 'UTC')\n"
        f"inputs = {[prefix + key for key in keys]!r}\nsnapshot_id = {version!r}\n"
        f"base = {prefix!r} + 'runs/' + uuid.uuid4().hex\nrule = {cfg['rule']!r}",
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
        "## ADB に公開する\n同じ経路で試験用の1行を読み、成功したら Gold の集計と明細を実テーブルへ公開します。最後の件数を APEX と照合してください。",
    )
    safe = {k: cfg[k] for k in ("dsn", "credential_name", "credential_key")}
    cell(
        "code",
        inspect.getsource(publish.publish) + f"\npublish(spark, aidputils, {safe!r}, base + '/gold', "
        f"{prefix + 'transfer'!r}, {web + 'transfer'!r}, snapshot_id)",
    )
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}},
        "cells": cells,
    }


def preview(spec, scenario, directory):
    """実機がないときも 利用者 が同一の加工セルを実行・説明できるファイルを生成する。"""
    from .spec import snapshot

    directory.mkdir(parents=True, exist_ok=True)
    version, originals = snapshot(spec, scenario)
    inputs = []
    for name, body in originals.items():
        target = directory / (name + ".jsonl")
        target.write_bytes(body)
        inputs.append(str(target))
    nb = render(
        dict(
            spec,
            bucket="preview",
            namespace="preview",
            object_endpoint="https://example.invalid",
            dsn="",
            credential_name="",
            credential_key="",
        ),
        version,
        [],
    )
    start = (
        "from pyspark.sql import SparkSession\nimport tempfile\n"
        "spark = SparkSession.builder.master('local[2]').appName('AIDP demo').getOrCreate()\n"
        "spark.conf.set('spark.sql.session.timeZone', 'UTC')\n"
        "base = tempfile.mkdtemp(prefix='card-demo-')\n"
        f"inputs = {inputs!r}\nrule = {spec['rule']!r}\n"
    )
    nb["cells"][1]["source"] = start.splitlines(True)
    nb["cells"][-2]["source"] = [
        "## 実機での ADB 公開\n",
        "以下は実環境用の関数定義です。クラウドの run では接続情報を解決し、この関数を呼び出します。",
    ]
    nb["cells"][-1]["source"] = inspect.getsource(publish.publish).splitlines(True)
    import json

    dest = directory / "card.ipynb"
    dest.write_text(json.dumps(nb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"notebook": str(dest), "環境": "ローカル説明用", "snapshot": version}
