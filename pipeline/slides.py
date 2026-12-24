"""検証済みの件数と業務別の説明から、単体で開ける HTML を生成する。"""

import base64
from html import escape
from pathlib import Path
from string import Template

from .spec import adapter


def cards(items):
    return "".join(
        f"<article><h3>{escape(title)}</h3><p>{escape(body)}</p></article>"
        for title, body in items
    )


def flow_cards(items):
    return "".join(
        f"<article><h4>{escape(layer)}</h4><b>{escape(action)}</b><p>{escape(detail)}</p>"
        f"<strong>{escape(value)}</strong><small>{escape(output)}</small></article>"
        for layer, action, detail, value, output in items
    )


def write_slides(path, spec, scenario, report, *, environment=None, screenshot=None):
    content = adapter(spec["template"]).presentation(spec, scenario, report)
    live = environment is not None
    if live:
        png = screenshot.read_bytes()
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("APEX の検証画像を読み込めません")
        image = base64.b64encode(png).decode("ascii")
        screen = f'<a id="save" download="apex.png"><img alt="APEX の検証画面" src="data:image/png;base64,{image}"></a>'
        platform = "OCI Alloy" if report["environment"] == "alloy" else "OCI"
        scope = f'{platform}　{environment["region"]}　/　{environment["demo_id"]}'
        database = f'{environment["compute_count"]} ECPU ・ {environment["storage_gb"]} GB'
        compute = environment["compute"]
        apex = "APEX " + report["apex_version"]
        caption = "APEX 実画面 ｜ 画像を選ぶと PNG を保存できます"
    else:
        screen = '<div class="preview"><h3>' + escape(content["screen_title"]) + '</h3>'
        screen += cards(content["preview"]) + '</div>'
        scope = "ローカル検証 ｜ 構築予定の環境"
        database, compute, apex = "業務テーブル", "Spark", "APEX"
        caption = "画面例 ｜ ローカルの Spark・SQLite 検証結果"
    values = {
        "transfer": report.get("transfer", "PAR / COPY_DATA"),
        "input_method": ("AIDP 内で合意した規模のテストデータを生成し" if "data_plan" in spec
                         else "AIDP が Oracle GitHub から直接 CSV を取得し"),
        "scope": scope, "database": database, "compute": compute, "apex": apex, "caption": caption,
        "screen_label": "APEX の実画面" if live else "APEX の画面例",
        "audience": spec["audience"], "observation": spec["observation"], "decision": spec["decision"],
        "focus": content["focus"], "flow_title": content["flow_title"],
        "title": content["title"], "lead": content["lead"], "trace": content["trace"],
        "outcome": content["outcome"], "screen_title": content["screen_title"],
        "source": "ADB・APEX 照合済み" if live else "ローカル検証",
    }
    template = Template(Path(__file__).with_name("slides.html").read_text(encoding="utf-8"))
    html = template.substitute(
        {k: escape(str(v)) for k, v in values.items()},
        metrics="".join(
            f"<article><h3>{escape(label)}</h3><strong>{escape(value)}</strong><p>{escape(note)}</p></article>"
            for label, value, note in content["metrics"]
        ),
        steps=cards(content["steps"]), screen=screen,
        storage=flow_cards(content["storage"]),
        aidp=flow_cards(content["aidp"]),
        adb=flow_cards(content["adb"]),
    )
    temporary = path.with_suffix(".html.tmp")
    temporary.write_text(html, encoding="utf-8")
    temporary.replace(path)
    return str(path)


def materials(folder, plan, report, include):
    """既定の4枚とは別に、共有可能な模擬試験の資料だけを出力する。"""
    folder.mkdir(parents=True, exist_ok=False)
    design = plan["design"]
    pages = []

    def line(label, value):
        if isinstance(value, list):
            value = "、".join(map(str, value))
        return f"<h3>{escape(label)}</h3><div>{escape(str(value))}</div>"

    def table(columns, rows):
        header = "".join(f"<th>{escape(k)}</th>" for k in columns)
        body = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row)
                       + "</tr>" for row in rows)
        return f"<table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table>"

    def seconds(value):
        return "未計測" if value is None else f"{value:.2f}秒"

    def timing(name, values):
        return line(name, f'{values["count"]}件中 {values["measured"]}件を計測 ｜ '
                    f'平均 {seconds(values["mean"])} ／ 中央 {seconds(values["median"])} ／ '
                    f'最大 {seconds(values["maximum"])} ／ 目標内 {values["within"]:.1%} ／ '
                    f'失敗 {values["failed"]:.1%}')

    def add(key, title, body):
        pages.append((key, title, body))

    if "guide" in include:
        buttons = ""
        for step, row in zip(plan["steps"], report["steps"], strict=True):
            label = escape(step["question"])
            result = "模擬一致" if row["ok"] else "要確認"
            buttons += (f'<li><button type="button" aria-expanded="false">{label}</button>'
                        f'<div hidden>{line("確認する内容", " / ".join(map(str,step["expect"])))}'
                        f'<strong>{result}</strong></div></li>')
        add("guide", "操作ガイド", line("目的", design["goal"]) +
            "<p>新規セッションから順番に操作。同じ画面でボタンを押して確認点を表示します。"
            "ここでは実際の送信・保存は行いません。実演では保存前に条件・根拠を確認し、"
            "承認しない場合は保存せず終了します。</p><ol>" + buttons + "</ol>")
    if "business" in include:
        add("business", "業務判断", "".join(line(label, design[key]) for key, label in
            [("goal","目的"), ("finding","発見"), ("screen","画面"), ("counterexample","反例"),
             ("fixed","固定した条件"), ("choice","AI が選ぶ部分")]))
    if "engineering" in include:
        add("intro", "00　スキル紹介", '<p>要件を整理し、構築と検証を支援します。</p>'
            '<a href="https://github.com/kazuitox/aidp-adb-apex-demo-skill">GitHub で手順を読む</a>')
        add("background", "01　開発経緯", line("目的", design["goal"]) + line("データの関係", design["relations"]))
        for key, name, labels in [
            ("overview","02　OCI 全体図", ["データ加工", "業務データ・判断履歴", "質問・確認画面"]),
            ("flow","03　内部処理", ["AIDP で整形", "共用 ALH に公開", "APEX で照会"])]:
            add(key, name, '<div class="flow">' + ' → '.join('<b>'+label+'</b>' for label in labels)
                + '</div>' + line("矢印の意味", "加工結果を DB に投入し、画面に表示") +
                line("DB で扱うデータ", design["sources"]) + line("実演時の依存", report["execution"]))
        add("resources", "04　リソース一覧", line("計画", plan["resources"]))
        roles = [ (r["purpose"], r["source"], r["permission"], r["output"])
                  for r in plan.get("roles", {}).values()]
        add("implementation", "05　実装詳細", table(["担当", "参照元", "権限", "出力"], roles)
            + line("根拠と版", design["evidence"]))
    if "report" in include:
        metrics = "".join(timing(name, report["performance"][key])
                          for key, name in [("ai", "質問"), ("db", "保存・再照会")]
                          if report["performance"][key]["count"])
        routes = []
        for row in report["routes"]:
            route = plan["routes"][row["id"]]
            routes.append((route["actor"], route["method"] + " " + route["target"],
                           route["auth"], row["status"] + " " + str(row["http"] or "")))
        steps = []
        for step, row in zip(plan["steps"], report["steps"], strict=True):
            checks = list(row["reasons"])
            if "tool" in row:
                checks.append("Tool " + row["tool"])
            if "citations" in row:
                checks.extend(row["citations"])
            checks.extend(k + " " + v for k, v in row.get("roles", {}).items())
            steps.append((step["question"], seconds(row["seconds"]), "、".join(checks) or "一致"))
        conditions = plan.get("conditions", {})
        context = " ／ ".join(label + " " + str(conditions.get(key, "不明")) for key, label in
                             [("model","モデル"), ("level","推論"), ("concurrency","同時数"),
                              ("questions","質問集"), ("reset","初期化")])
        add("report", "検証結果", line("模擬試験", "合格" if report["ok"] else "要確認") +
            line("実機確認済み", "今回なし") + line("未検証", "実サービスでの接続・応答・保存") +
            line("本番検討案", plan.get("production", "未定")) + line("条件", context) +
            line("目標秒", plan["target"]) + metrics +
            table(["主体", "経路", "認証", "模擬結果"], routes) +
            table(["質問と操作", "経過", "照合"], steps) + line("保存件数", report["saved"]))
    if "history" in include:
        add("history", "開発実績", "".join(line(label, plan.get("history", {}).get(key, "不明"))
            for key, label in [("scope","集計対象"), ("zone","時刻帯"), ("waiting","返信待ち"),
                               ("hours","開発時間"), ("rounds","ラリー数")]))
    nav = " ".join(f'<a href="#{k}">{title}</a>' for k, title, _ in pages)
    body = "".join(f'<section id="{k}"><h2>{title}</h2>{content}<p><a href="#top">目次へ</a></p></section>'
                   for k, title, content in pages)
    html = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>実演資料</title>
<style>body{max-width:60rem;margin:auto;padding:4%;font:17px/1.7 sans-serif;color:#16334a;overflow-wrap:anywhere}
table{border-collapse:collapse;table-layout:fixed;width:100%;margin:1.2em 0;font-size:.92em}
td,th{padding:.45em;border:1px solid #c4d7d7;text-align:left}th{background:#e7f5f1}tr{break-inside:avoid}
div{white-space:pre-wrap}a,strong,h3{color:#006458}nav a{display:inline-block;padding:.5em}
button,b{font:inherit;text-align:left;max-width:100%;color:#fff;background:#174767;border:none;
padding:.7em;cursor:pointer;border-radius:.4em}li{margin:1em}section{border-top:2px solid #139783;margin-top:2rem}
.flow{display:flex;align-items:center;gap:.5rem}.flow b{flex:1;min-width:0}
@media print{section{break-before:page}div[hidden]{display:block}li{break-inside:avoid}}</style>
<body id="top"><strong>実装済みの模擬試験 ｜ 実機未検証 ｜ アプリ版 """ + escape(plan["version"]) + (
        f'</strong><nav>{nav}</nav>{body}') + """
<script>for(const b of document.querySelectorAll('button')) b.onclick=()=>{
const d=b.nextElementSibling;d.hidden=!d.hidden;b.setAttribute('aria-expanded',String(!d.hidden))}</script></body></html>"""
    (folder / "index.html").write_text(html, encoding="utf-8")
