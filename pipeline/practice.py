"""公開サンプルと合成データの共通アダプター。"""
import inspect
from importlib import import_module

from . import samples, oracle, screen
from .spec import ROOT, read


class Practice:
    SCENARIOS = ("baseline", "updated")
    prepare_database = staticmethod(oracle.schema)
    deploy = staticmethod(oracle.deploy)

    def __init__(self, name):
        self.module = import_module("scenarios." + name)
        self.EXAMPLE = getattr(self.module, "EXAMPLE", None)
        self.synthetic = hasattr(self.module, "generate")
        source = read(ROOT / "pipeline/sources.json")
        prefix = "https://raw.githubusercontent.com/oracle-samples/oracle-aidp-samples/" + source["commit"] + "/"
        self.files = {}
        for key in self.module.FILES:
            path, checksum = source["files"][key]
            self.files[key] = (prefix + path, checksum)

    def validate(self, spec):
        m = self.module
        if set(spec["rule"]) != {m.KEY}:
            raise ValueError(m.KEY)
        value = spec["rule"][m.KEY]
        if type(value) is not int or not 0 <= value <= m.LIMIT:
            raise ValueError(f"{m.KEY}: 0～{m.LIMIT} の整数を指定してください")

        if self.synthetic:
            from .data_plan import selected
            selected(spec)
        elif "data_plan" in spec or "data_approval" in spec:
            raise ValueError("公式サンプルに合成データ計画を指定できません")

    def transform_source(self):
        return inspect.getsource(samples) + inspect.getsource(self.module) + str(self.files)

    def expected(self, spec, phase):
        self.validate(spec)
        if phase not in self.SCENARIOS:
            raise ValueError(phase)
        args = [spec["data_plan"]] if self.synthetic else []
        return self.module.expected(phase, spec["rule"][self.module.KEY], *args)

    def expectations(self, spec):
        return {p: self.expected(spec, "updated" if p == "replay" else p)
                for p in (*self.SCENARIOS, "replay")}

    def preview(self, spec, scenario, directory):
        from .notebook import preview
        return preview(spec, scenario, directory)

    def render(self, cfg, version, scenario, spec):
        from .notebook import render
        fields = ["template", "rule", "showcase"]
        if self.synthetic:
            fields.extend(["data_plan", "data_approval", "decision", "assumptions"])
        return render(dict(cfg, **{k: spec[k] for k in fields}), version, scenario)

    def local_run(self, spec, scenario, root, spark):
        from .local import run
        return run(spec, scenario, root, spark)

    def report(self, spec, phase, rows):
        expected = self.expected(spec, phase)
        values = {key: amount for key, _, amount in rows}
        if len(rows) != len(expected) or values != expected:
            raise ValueError(f"公開結果が期待値と異なります {values} / {expected}")
        return dict(alerts=len(rows), evidence=len(rows), expected=expected,
                    details={key: detail for key, detail, _ in rows}, total=sum(values.values()))

    def verify_database(self, cfg, loader, spec, scenario, version):
        import oracledb
        with oracledb.connect(user="AIDP_DEMO", password=loader, **oracle.connection(cfg)) as conn:
            c = conn.cursor()
            if oracle.scalar(c, "select snapshot from demo_receipt where singleton=1") != version:
                raise RuntimeError("公開済みスナップショットが入力と異なります")
            c.execute("select alert_id, detail_id, metric_value from demo_evidence order by alert_id")
            report = self.report(spec, scenario, c.fetchall())
            if oracle.scalar(c, "select count(*) from demo_alerts") != report["alerts"]:
                raise ValueError("集計と明細の件数が不一致です")
            return dict(report, login="DEMO_VIEWER")

    def verify_screen(self, report, viewer, screenshot):
        screen.verify(report["screen"], viewer, report["details"], screenshot)

    def presentation(self, spec, scenario, report):
        m = self.module
        from .data_plan import selected
        args = selected(spec) if self.synthetic else ()
        period, inputs, join, rule, focus = m.explain(scenario, spec["rule"][m.KEY], *args)
        volume, origin = "3 CSV", "3 ファイル"
        if self.synthetic:
            info = m.describe(*args)
            volume = f'{info["合計行数"]:,} 行'
            origin = f'{info["対象マスタ"]:,}対象 × {info["月数"]}か月'
            inputs = "合成 ｜ " + inputs
        count = f'{report["alerts"]} {m.UNIT}'
        total = f'{report["total"]:,}'
        candidates = ", ".join(report["details"]) or "該当する対象はありません"
        first = next(iter(report["details"]), None)
        return {
            "title": m.TITLE, "lead": period + " ｜ " + rule, "focus": focus,
            "metrics": [("入力", volume, inputs), ("要確認対象", count, period),
                        (m.METRIC, total, "対象ごとの値を合算")],
            "flow_title": "AIDP でデータを統合し、APEX で判定根拠を確認",
            "trace": f"{period} ｜ {rule}",
            "storage": [("CSV 原本", "専用バケット", inputs, origin, "実行別に保存")],
            "aidp": [("Bronze", "原本を取込", "各 CSV の列を保持", "3 種類", "Parquet"),
                     ("Silver", "型を統一", join, "ID ごとに整理", "重複除去"),
                     ("Gold", "対象を抽出", "条件に合う対象と根拠を集計", count, "集計・明細")],
            "adb": [("実テーブル", "PL/SQL で公開" if report.get("transfer") else "JDBC で公開", m.METRIC, total, "検証後に更新"),
                    ("APEX", "対象を確認", "対象 ID で根拠を表示", first or "該当なし", "業務フォロー管理")],
            "outcome": f'{period} ｜ 要確認対象 {count}、根拠明細{report["evidence"]}件',
            "screen_title": m.TITLE,
            "preview": [("要確認対象", count), ("対象 ID", candidates), (m.METRIC, total)],
            "steps": [("対象件数を見る", f"{count} が対象です。"),
                      ("判定根拠を見る", f"{first} を選択します。" if first else candidates),
                      ("次の対応を決める", focus)],
        }
