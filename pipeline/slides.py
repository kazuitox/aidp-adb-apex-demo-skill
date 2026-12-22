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
        "transfer": report.get("transfer", "Spark JDBC"),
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
