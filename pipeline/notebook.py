import inspect

from . import samples, publish
from .spec import adapter


def publish_source():
    return inspect.getsource(publish.stage_gold) + "\n" + inspect.getsource(publish.publish)


def render(cfg, version, scenario):
    cells = []
    business = adapter(cfg["template"])
    business.validate(cfg)
    model = business.module
    n = cfg["rule"][model.KEY]
    from .data_plan import selected
    args = selected(cfg) if business.synthetic else ()
    period, inputs, join, rule, focus = model.explain(scenario, n, *args)
    predicate = model.condition(n, *args[:1])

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
    cell("markdown", f"# {model.TITLE} ｜ {period}\n{cfg['showcase']}\n\n{focus}")
    cell("code", "spark.conf.set('spark.sql.session.timeZone', 'UTC')\n"
         f"snapshot_id = {version!r}\nbase = {prefix!r} + 'runs/' + {run_prefix!r}")
    checks = ""
    verify = ""
    if business.synthetic:
        plan, option = args
        info = model.describe(plan, option)
        params = {key: plan[key] for key in ("entity", "measure", "event", "seed", "direction", "start",
                                              "initial", "added")}
        size = {key: option[key] for key in ("months", "entities")}
        cell("markdown", "## AIDP 内でテストデータを生成\n"
             f"{period}、{inputs}の3表、計{info['合計行数']:,}行。固定シードで通常の月次変動を再現します。"
             f"直近月の変動と事象を初回{plan['initial']}件、変化後はさらに{plan['added']}件設定します。"
             "実績だけ変化する対照例も含みます。各原本の SHA-256 を再実行時に比較できます。")
        cell("code", inspect.getsource(model.generate)
             + f"\nimport hashlib\nsize = {size!r}\noriginals = generate({params!r}, size, {scenario!r})\n"
             + "for name, body in originals.items(): print(name, hashlib.sha256(body).hexdigest())")
        checks = "\n" + inspect.getsource(model.check_raw) + f"\ncheck_raw(raw, size, {plan['start']!r})"
        expected = business.expected(cfg, scenario)
        verify = (f"\nactual = [(r.alert_id, r.metric_value) for r in ev.take({len(expected) + 1})]"
                  + f"\nif len(actual) != {len(expected)} or dict(actual) != {expected!r}:"
                  + "\n    raise ValueError('合成データの判定結果が期待値と異なるため公開を停止します')")
    else:
        cell("markdown", "## Oracle 公式 CSV の直接取込\n"
             f"{inputs}を Oracle GitHub の固定版から HTTPS で取得し、SHA-256 を検証します。"
             "ファイル名とバイト数を確認してください。")
        cell("code", inspect.getsource(samples.datasets)
             + f"\noriginals = datasets({business.files!r})\n"
             + "for name, body in originals.items(): print(name, len(body))")
    cell("markdown", "## Bronze\n専用バケットの raw に原文を保存し、各 CSV を文字列のまま Parquet に変換します。先頭2行で列を確認します。")
    cell("code", inspect.getsource(samples.bronze)
         + "\nraw = bronze(spark, originals, base)\nfor frame in raw.values(): frame.show(2)" + checks)
    cell("markdown", f"## Silver\n重複行を除去し、{join}。数値型と対象 ID を確認します。{period}。")
    cell("code", inspect.getsource(model.transform) + "\n" + inspect.getsource(samples.silver)
         + f"\ndata = silver(spark, raw, transform, {scenario!r}, base)\ndata.show(truncate=False)")
    cell("markdown", f"## Gold\n{rule}。対象別に集計し、{model.METRIC}と根拠明細を確認します。")
    cell("code", inspect.getsource(samples.gold)
         + f"\nev = gold(spark, data, {predicate!r}, base)\n"
         + "spark.read.parquet(base + '/gold/alerts').show()\nev.show(truncate=False)" + verify)
    if cfg.get("_catalog_stage"):
        cell("markdown", "## 外部カタログでステージに追記する\n既知行と列順を確認し、Gold の集計・明細・件数を追記します。再読取と同一 ID の SKIP を確認後、DB 側で別途公開します。")
        args = cfg["_catalog_stage"]
        cell("code", inspect.getsource(publish.catalog_append) + "\n" + inspect.getsource(publish.stage_catalog)
             + f"\ntry:\n    stage_catalog(spark, base + '/gold', {args['table']!r}, {args['batch']!r}, snapshot_id, {args['marker']!r})"
             + "\nexcept Exception:\n    raise RuntimeError('外部カタログ投入失敗。権限と LOAD 履歴を確認') from None")
    else:
        cell(
            "markdown",
            "## ADB に公開する\nGold の集計・明細と確認用1行を Spark JDBC で DEMO_STAGE に直接書き込みます。ADB が件数と指標を検証し、実テーブルを更新します。最後の件数を APEX と照合してください。",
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

    if adapter(spec["template"]).synthetic:
        raise ValueError("合成データの Notebook は承認後に AIDP の run で実行してください")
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
        "base = tempfile.mkdtemp(prefix='aidp-demo-')\n"
    )
    nb["cells"][1]["source"] = start.splitlines(True)
    nb["cells"][-2]["source"] = [
        "## 実機での ADB 公開\n",
        "以下は実環境用の関数定義です。クラウドの run では接続情報を解決し、この関数を呼び出します。",
    ]
    nb["cells"][-1]["source"] = publish_source().splitlines(True)
    import json

    dest = directory / (spec["template"] + ".ipynb")
    dest.write_text(json.dumps(nb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"notebook": str(dest), "環境": "ローカル説明用", "snapshot": version}
