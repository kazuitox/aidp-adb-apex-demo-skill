import fcntl
import json
import re
import shlex
import sys
import uuid
from urllib.parse import urlsplit

from . import gold_transfer, agent, catalog, catalog_db, passwords, lakehouse, oracle, publish, wallet
from .resource_manager import inspect_state, KINDS, TF_KEYS, kinds, Manager, bundle, config_hash, fingerprint, require_approval
from .slides import write_slides
from .spec import ROOT, adapter, digest, read, snapshot_id
from .workbench import Workbench, compute_config, execute_notebook

CONFIG_KEYS = (*TF_KEYS, "profile")
ADDRESSES = {kind + ".demo" for kind in KINDS} | {"random_password.admin"}
PLAN_FIELDS = {
    "oci_ai_data_platform_ai_data_platform.demo": (
        "display_name", "default_workspace_name", "is_enable_ai_feature",
    ),
    "oci_database_autonomous_database.demo": (
        "display_name", "db_workload", "db_version", "compute_model", "compute_count", "data_storage_size_in_gb",
        "data_storage_size_in_tbs", "is_auto_scaling_enabled", "is_auto_scaling_for_storage_enabled", "license_model",
    ),
    "oci_objectstorage_bucket.demo": ("name", "access_type"),
}
COST = (
    "Default Master Catalog Compute 最低 230 AIDP Units/時間（対象契約を確認）。ADB の計算・ストレージ・バックアップ、AIDP インスタンスと Spark の稼働、"
    "Object Storage の保管・リクエスト・転送。契約単価と起動時間で変動します。"
)
GUIDE = {
    "DB公開": "PAR 失効・ロード状態・受領記録を確認。未確定時は再送せず docs/gold-transfer.md を参照。外部カタログは SQLcl で照合。",
    "カタログ確認": "対象 ALH と外部カタログの対応、権限、同期、各経路を確認してください。",
    "Wallet": "SINGLE Wallet 生成権限、端末の資格情報ストア、保存先権限を確認してください。秘密値を共有しないでください。",
    "DB検証": "db_checks で ADMIN、TCPS/LOW、Python、SQLcl、APEX 権限と管理画面を個別に確認してください。",
    "Spark経路": "外部カタログの設定と、専用 Compute のドライバー・ワーカーの検証記録を確認してください。",
    "端末の資格情報": "構築に使用した OS ユーザーで資格情報ストアのロックを解除し、同じ端末で再開してください。",
    "AI Agent": "対象 Workspace の AI Compute、Volume、モデル権限、CANVAS の検証結果と Deployment の状態を確認してください。",
    "削除前確認": "Stack の OCID、所有タグ、Terraform state と削除計画を照合し、差分があれば destroy-plan を再実行してください。",
    "AIDP整理": "対象ワークスペースの Job Runs、Notebook・Compute の削除権限を確認してください。",
    "バケット整理": "実行履歴、オブジェクトの変更、未完了アップロードと保持規則を確認してください。差分は destroy-plan で再提示します。",
    "Destroy": "Resource Manager の Destroy ジョブログと残存リソースを確認してください。対象変更時は destroy-plan を再実行します。",
    "削除確認": "Terraform state、対象サービスの参照権限と削除状態を確認してください。",
    "スタック削除": "Stack の状態・削除権限を確認し、同じ進捗から再開してください。",
    "設定": "環境 JSON に表示された不足項目を設定してください。パスワードを環境設定に記載しないでください。",
    "基盤計画": "Resource Manager のスタック・ジョブ権限、Terraform と OCI Provider の対応版、リージョンを確認してください。",
    "基盤作成": "Resource Manager のジョブと実リソースを照合してください。最終失敗・tainted なら再 Apply、置換、untaint、State 編集をせず証跡と復旧計画を確認します。",
    "接続": "利用者 端末から ADB の TLS ポート、AIDP API への HTTPS 接続と Resource Manager の State 取得権限を確認してください。",
    "スキーマ": "ADB の ADMIN 権限、AIDP_DEMO 用秘密と APEX バージョンを確認してください。対象は今回作成した ADB です。",
    "計算環境": "Workbench で既定ワークスペースの利用権限、Compute の作成権限・Shape・サービス制限を確認してください。",
    "ノートブック": "Job Runs の demo タスクで失敗セルを確認してください。合成時は承認した規模・原本の整合性・判定結果を、公式サンプルの直接取込時は raw.githubusercontent.com:443 への通信と SHA-256 を確認します。原本・各層と転送先のバケット権限を確認します。",
    "画面": "SQLCL_BIN を対応版に設定し、対象 ADB の AIDP_DEMO ワークスペース、アプリの配備権限を確認してください。",
    "説明資料": "検証画像と進捗フォルダの書き込み権限を確認してください。",
    "画面検証": "DEMO_VIEWER の OS 保存資格情報、利用者 の HTTPS 接続経路と Chromium を確認してください。python -m playwright install chromium でブラウザーを準備した後、resume を実行します。",
    "照合": "対象 DB の DEMO_RECEIPT とアプリの解析スキーマを確認してください。受領した snapshot と入力が一致する必要があります。",
}


def persist(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def required_keys(cfg):
    return [k for k in CONFIG_KEYS if k != "allowed_clients" or lakehouse.mode(cfg) in ("standard", "terraform_dw")]


def checked_plan(changes, method="standard"):
    expected = {k + ".demo" for k in kinds(method)}
    if method != "existing":
        expected.add("random_password.admin")
    actual = [c["address"] for c in changes if c["mode"] == "managed"]
    if sorted(actual) != sorted(expected):
        raise ValueError("方式と Plan のリソース集合が一致しません")
    for change in changes:
        if change["mode"] == "data":
            continue
        after = change["change"].get("after") or {}
        if method == "aidp_new" and change["address"] == "oci_ai_data_platform_ai_data_platform.demo":
            if (after.get("is_enable_ai_feature") is not True or after.get("vector_db_id") is not None
                    or after.get("vector_db_admin_secret_id") is not None):
                raise ValueError("AI 新規方式で DB OCID・Secret の指定は禁止です")
        if change["address"] not in ADDRESSES or change["change"]["actions"] not in (["no-op"], ["create"]):
            raise ValueError("対象外・置換・変更・削除を含む計画です。自動適用を停止しました")


def require(cfg, keys):
    missing = [k for k in keys if not cfg.get(k)]
    if missing:
        raise ValueError("未設定: " + ", ".join(missing))


def agent_summary(cfg):
    if lakehouse.mode(cfg) == "standard":
        return {"課金範囲": COST, "Gold 投入": gold_transfer.NOTICE}
    return {
        **lakehouse.terms(cfg),
        "Gold 投入候補": ("既存 DB は読取のみ" if lakehouse.mode(cfg) == "existing" else
                      "外部カタログ。専用ユーザーの DWROLE と共有 DATA_PUMP_DIR を別承認" if catalog.selected(cfg)
                      else gold_transfer.NOTICE),
        "AI Agent": cfg.get("agent_plan"),
        "課金範囲": COST + "AI Compute、Generative AI 推論、Embedding、Rerank、ツールは利用分を追加。",
    }


def creation_summary(cfg, changes):
    resources = {}
    for item in changes:
        address = item["address"]
        if address not in PLAN_FIELDS or item["mode"] != "managed":
            continue
        change = item["change"]
        resources[address] = {
            "操作": change["actions"],
            "仕様": {k: change["after"][k] for k in PLAN_FIELDS[address] if k in change["after"]},
        }
    return {
        "対象": {k: cfg[k] for k in ("platform", "region", "compartment_id", "profile", "demo_id")},
        "基盤リソース": resources,
        "構築時の追加項目": {"既存 DB": "AI 接続と読取確認のみ"} if lakehouse.mode(cfg) == "existing" else {
            "AIDP Compute": compute_config(cfg),
            "AIDP 実行設定": ["ノートブック", "ジョブ"],
            "ADB / APEX": ["解析スキーマ", "ワークスペース", "デモアプリ"],
        },
        "認証情報の注意": passwords.warning(lakehouse.mode(cfg)),
        **agent_summary(cfg),
    }


def provisioning(action, cfg, folder, state, save, approval=None):
    method = lakehouse.mode(cfg)
    require(cfg, (*required_keys(cfg), "shape", "spark_version", "aidp_endpoint"))
    if state.get("recovery_required"):
        raise ValueError("最終失敗を記録済みです。自動再 Apply・置換を停止しました")
    if state.get("stack_id") and not state.get("mode") and method != "standard":
        raise ValueError("旧 AI スタックです。自動移行せず元の版で管理してください")
    if state.get("mode") and (state["mode"] != method or state.get("existing_adb_id") != cfg.get("existing_adb_id")):
        raise ValueError("作成方式または既存 DB は変更できません")
    warning = passwords.warning(method)
    terms = lakehouse.terms(cfg)
    if (folder / "terraform" / "terraform.tfstate").exists() or (
        not state.get("instance") and (state.get("approved_compute") or state.get("plan"))
    ):
        raise ValueError("旧ローカル Terraform 環境です。新規スタックには別の demo_id を指定してください")
    endpoint = urlsplit(cfg["aidp_endpoint"])
    if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username or endpoint.query
            or endpoint.fragment or endpoint.path.strip("/")):
        raise ValueError("AIDP の署名先は HTTPS のサービスエンドポイントに限定します")
    if action == "plan":
        if state.get("apply_started"):
            raise ValueError("Apply 開始済み。再計画・置換を停止しました")
        state.setdefault("instance", uuid.uuid4().hex)
        state.update(mode=method, existing_adb_id=cfg.get("existing_adb_id"))
        if not state.get("stack_id"):
            code = fingerprint([cfg, state["instance"], config_hash(bundle(method)), warning, terms])[:16]
            if not approval:
                state["stack_approval"] = code
                save()
                return {
                    "対象": {k: cfg[k] for k in ("region", "compartment_id", "profile", "demo_id")},
                    "操作": "専用 Resource Manager スタックを1件作成し、Plan を実行",
                    "作成候補": list(kinds(method)),
                    "認証情報の注意": passwords.warning(lakehouse.mode(cfg)),
                    **agent_summary(cfg),
                    "承認コード": code,
                    "次の操作": "スタック作成の許可後に plan --approve を実行。基盤作成は別途承認",
                }
            require_approval(code, approval)
            require_approval(state.get("stack_approval"), approval)
        state.pop("plan", None)
        save()
    if not state.get("instance"):
        raise ValueError("専用スタックの plan が必要です")
    stamp = fingerprint([cfg, warning, terms, config_hash(bundle(method))])
    if action == "apply":
        plan = state.get("plan", {})
        if plan.get("target") != stamp or plan.get("compute") != compute_config(cfg):
            raise ValueError("対象と一致する保存済み plan が必要です")
        require_approval(plan.get("approval"), approval)
    manager = Manager(cfg, state, save)
    if action == "plan":
        job_id, changes = manager.plan()
        state.pop("orm_job")
        save()
        checked_plan(changes, method)
        summary = creation_summary(cfg, changes)
        code = fingerprint([manager.stack, job_id, stamp, summary])[:16]
        state["plan"] = {"target": stamp, "compute": compute_config(cfg), "approval": code, "id": job_id}
        save()
        return dict(summary, Stack=manager.stack, Plan=job_id, 承認コード=code)
    if action == "apply":
        manager.check()
        if method != "standard":
            state["monitor_endpoint"] = cfg["aidp_endpoint"]
            lakehouse.begin(manager)
        if not state.get("apply_job"):
            state["apply_started"] = True
            save()
            state["apply_job"] = manager.job("APPLY", plan["id"])
            state.pop("orm_job", None)
            save()
        state["approved_endpoint"] = cfg["aidp_endpoint"]
        state["approved_compute"] = plan["compute"]
        state["approved_agent"] = cfg.get("agent_plan")
        save()
    if not state.get("apply_job") or (action == "outputs" and not state.get("resource_ids")):
        raise ValueError("承認済みの Apply とリソース照合が必要です")
    outputs = manager.outputs(include_admin=action == "outputs")
    if action == "apply":
        state["resource_ids"] = manager.resource_ids
        if method != "standard":
            outputs.update(実測=state["observed_db"], 監視=state["ai_status"])
        state.pop("plan")
        save()
    return outputs


def clients(cfg):
    import oci

    auth = oci.config.from_file(profile_name=cfg["profile"])
    auth["region"] = cfg["region"]
    signer = oci.signer.Signer(
        auth["tenancy"],
        auth["user"],
        auth["fingerprint"],
        auth["key_file"],
        pass_phrase=auth.get("pass_phrase"),
    )
    return (
        oci.database.DatabaseClient(auth, signer=signer),
        signer,
    )


def real_run(cfg, spec, scenario, folder, state, stage, done, save):
    business = adapter(spec["template"])
    if state.setdefault("demo_template", spec["template"]) != spec["template"]:
        raise ValueError("別の題材には固有の demo_id と専用スタックを使ってください")

    require(
        cfg,
        (
            *required_keys(cfg),
            "aidp_endpoint",
            "shape",
            "spark_version",
        ),
    )
    url = urlsplit(cfg["aidp_endpoint"])
    if (url.scheme != "https" or not url.hostname or url.username
            or url.query or url.fragment or url.path.strip("/")):
        raise ValueError("HTTPS エンドポイントが必要です: aidp_endpoint")
    if state.get("mode") in ("aidp_new", "terraform_dw") and state["action"] == "run":
        signature = fingerprint([{k: v for k, v in cfg.items() if k != "agent_plan"}, spec, scenario, state["resource_ids"], state["observed_db"]])
        if signature != state.get("run_signature"):
            raise ValueError("AI 追加実行の承認対象が一致しません")
    if state.get("approved_endpoint") != cfg["aidp_endpoint"]:
        raise ValueError("承認時と AIDP 接続先が異なります")
    if state.get("approved_agent") != cfg.get("agent_plan"):
        raise ValueError("承認時と AI Agent の構成が異なります。計画を再確認してください")
    proposed_compute = compute_config(cfg)
    if state.get("approved_compute") != proposed_compute:
        raise ValueError("承認時と Compute 構成が異なります。新しい plan を提示して承認を得てください")
    stage("接続")
    infra, admin = provisioning("outputs", cfg, folder, state, save)
    cfg = dict(cfg, **infra, template=spec["template"])
    db, signer = clients(cfg)
    adb = db.get_autonomous_database(infra["adb"]).data
    method = state.get("mode", "standard")
    if adb.id != infra["adb"] or adb.compartment_id != cfg["compartment_id"]:
        raise ValueError("ADB の OCID またはコンパートメントが一致しません")
    if method in ("standard", "terraform_dw") and (
        (adb.freeform_tags or {}).get("DemoOwner") != cfg["demo_id"]
        or (adb.freeform_tags or {}).get("DemoInstance") != state["instance"]
    ):
        raise ValueError("ADB の所有タグが一致しません")
    if method == "aidp_new":
        lakehouse.check_shared(state, infra)
    cfg.pop("_client_connect", None)
    cfg.pop("_catalog_stage", None)
    if catalog.selected(cfg) and method != "aidp_new" and state.get("action") == "run":
        raise ValueError("カタログ投入は新規共用 ALH に限定します")
    if getattr(adb, "is_mtls_connection_required", False):
        done()
        stage("Wallet")
        cfg["_client_connect"] = wallet.prepare(db, adb, state, save)
        cfg["dsn"] = cfg["_client_connect"]["dsn"]
    else:
        tls = [p.value for p in adb.connection_strings.profiles
               if p.tls_authentication == "SERVER" and p.consumer_group == "LOW"]
        if not tls:
            raise RuntimeError("ADB に TLS（SERVER / LOW）の接続記述子がありません")
        cfg["dsn"] = tls[0]
    done()
    if method != "standard" or "_client_connect" in cfg or state["action"] == "verify-db":
        stage("DB検証")
        cfg.setdefault("verify_admin_ui", method == "aidp_new" or state.get("action") == "verify-db")
        checks = oracle.diagnostics(cfg, admin, state, save)
        done()
        if method in ("aidp_new", "terraform_dw"):
            stage("カタログ確認")
            wb = Workbench(cfg, infra["aidp"], signer)
            checks["外部カタログ"] = wb.catalog_review(adb.id)
            state["catalog_review"] = checks["外部カタログ"]
            save()
            done()
        if method == "existing" or state.get("action") == "verify-db":
            return {"検証": checks, "業務書込": False, "実測": state.get("observed_db")}
    version = snapshot_id(spec, scenario)
    use_catalog = catalog.selected(cfg)
    kind = cfg.get("spark_routes", {}).get("write", {}).get("kind", "par")
    if not use_catalog and (kind != "par" or state.get("catalog_db")):
        raise ValueError("投入方式を確認してください。旧 JDBC の移行は docs/gold-transfer.md を参照")
    route = "catalog" if use_catalog else "par"
    if state.get("run_token") and state.get("run_route") != route:
        raise ValueError("処理中の旧版や別経路のジョブは移行できません。元の設定と版で完了してください")
    if method in ("aidp_new", "terraform_dw") and use_catalog:
        stage("Spark経路")
        import oracledb
        with oracledb.connect(user="ADMIN", password=admin, **oracle.connection(cfg)) as db_conn:
            plan = catalog_db.inspect(db_conn.cursor(), cfg, state)
        if plan["構築"] or any(plan["投入"].get(k) for k in ("不足", "未確認", "要調査")):
            raise ValueError("catalog-setup で権限・構造を一括確認してください")
        cfg["_catalog_stage"] = catalog.target(cfg, state, state["catalog_review"], version)
        publish.check_routes(state["catalog_review"], cfg.get("_catalog_stage"))
        done()
    elif method in ("aidp_new", "terraform_dw"):
        # 読取経路が明示されていれば従来の証跡確認を維持する。
        routes = state["catalog_review"]["経路"]
        publish.check_routes({"経路": {k: v for k, v in routes.items() if k != "write"}})
    stage("端末の資格情報")
    loader, viewer = passwords.prepare(state, save)
    done()
    if method == "aidp_new":
        cfg["_schema_record"] = (state, save)
    stage("スキーマ")
    release, wid = business.prepare_database(cfg, admin, loader, viewer)
    cfg.pop("_schema_record", None)
    done()
    wb = Workbench(cfg, infra["aidp"], signer)
    stage("計算環境")  # Alloy の起動前確認
    done()
    stage("ノートブック")
    state["run_route"] = route
    state.setdefault("run_token", uuid.uuid4().hex)
    if state["run_token"] not in state.setdefault("runs", []):
        state["runs"].append(state["run_token"])
    cfg["run_prefix"] = state["run_token"]
    save()
    notebook = business.render(cfg, version, scenario, spec)
    persist(folder / (spec["template"] + ".ipynb"), notebook)
    if state.get("spark_failed"):
        raise RuntimeError("前回の失敗原因を確認後、run で再承認してください")
    try:
        run_id = execute_notebook(wb, notebook, version, state, save)
    except BaseException:
        if not any(state.get(k) for k in ("pending_run", "creating_spark", "sending_run", "successful_run", "stop_spark")):
            state["spark_failed"] = True
            save()
        raise
    done()
    stage("DB公開")
    if not use_catalog:
        gold_transfer.transfer(Manager(cfg, state, save), cfg, loader, version, business.expected(spec, scenario))
    else:
        target = cfg["_catalog_stage"]
        from datetime import datetime, timezone
        state["catalog_trial"] = dict(target["scope"], batch=target["batch"], run=run_id,
            checked_on=datetime.now(timezone.utc).isoformat(), checks=["read", "append", "reread", "skip"])
        save()
        catalog_db.publish(cfg, admin, catalog_db.names(cfg)[0], target["batch"], version,
                           business.expected(spec, scenario))
        state["catalog_trial"]["published"] = True
        save()
    done()
    agent_result = None
    if cfg.get("agent_plan"):
        stage("AI Agent")
        agent_result = agent.deploy(wb, state, save, cfg["agent_plan"], spec["design"]["ai"]["canvas"])
        done()
    stage("画面")
    app_id = business.deploy(cfg, loader, release, wid)
    if method == "aidp_new":
        state["app_binding"] = dict(adb=adb.id, workspace=wid, app=app_id, schema="AIDP_DEMO")
        save()
    done()
    stage("照合")
    observations = business.verify_database(cfg, loader, spec, scenario, version)
    done()
    base = infra["apex_url"].split("/ords")[0]
    if "/ords" not in infra["apex_url"]:
        raise ValueError("Terraform が返した APEX URL の ORDS パスを特定できません")
    report = {
        "environment": cfg["platform"],
        "snapshot": version,
        "run": run_id,
        "apex_version": release,
        "閲覧用資格情報": {"サービス": passwords.service(state), "アカウント": "DEMO_VIEWER"},
        "screen": f"{base}/ords/f?p={app_id}:1",
        **observations,
        "showcase": spec["showcase"],
        "verified": "ADB 件数・根拠ID・APEX メタデータ照合済み。画面表示は未確認",
    }
    report["transfer"] = "外部カタログ" if use_catalog else "PAR / COPY_DATA"
    if agent_result:
        report["agent"] = agent_result
    stage("画面検証")

    screenshot = folder / ("screen-" + state["run_token"] + ".png")
    business.verify_screen(report, viewer, screenshot)
    report.update(
        verified="ADB・APEX メタデータ・ログイン後の件数と根拠明細を照合", screenshot=str(screenshot)
    )
    done()
    stage("説明資料")
    compute = state["approved_compute"]
    sizing = compute["driverConfig"]["driverShapeConfig"]
    environment = {
        "region": cfg["region"], "demo_id": cfg["demo_id"],
        "compute_count": adb.compute_count, "storage_gb": adb.data_storage_size_in_gbs or adb.data_storage_size_in_tbs * 1024,
        "compute": (f'Spark {compute["clusterRuntimeConfig"]["sparkVersion"]} ｜ Driver・Worker 各1台'
                    f'（各 {sizing["ocpus"]} OCPU・{sizing["memoryInGBs"]} GB）'),
    }
    report["slides"] = write_slides(
        folder / ("slides-" + state["run_token"] + ".html"), spec, scenario, report,
        environment=environment, screenshot=screenshot,
    )
    done()
    persist(folder / ("result-" + state["run_token"] + ".json"), report)
    state.pop("gold_par", None)
    state.pop("run_route", None)
    state.pop("successful_run", None)
    state.pop("pending_run", None)
    state.pop("run_token", None)
    return report


def execute(args, spec):
    cfg = read(args.env)
    cfg.pop("_schema_record", None)
    cfg.pop("_catalog_stage", None)
    name = cfg.get("demo_id") or "unconfigured"
    if not re.fullmatch(r"[a-z][a-z0-9]{3,11}", name) or cfg["platform"] not in ("oci", "alloy"):
        raise ValueError("環境名または demo_id が不正です")
    folder = args.state.resolve() / cfg["platform"] / name
    if ROOT == folder or ROOT in folder.parents:
        raise ValueError("クラウドの進捗・Terraform state はリポジトリ外に保存してください")
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status = folder / "progress.json"
        state = read(status) if status.exists() else {"completed": []}

        def save():
            persist(status, state)

        def stage(label):
            state["stage"] = label
            save()
            if cfg["platform"] == "alloy":
                from .environment import alloy_ready

                alloy_ready(cfg, label)

        def done():
            if state["stage"] not in state["completed"]:
                state["completed"].append(state["stage"])
            save()

        if state.get("gold_par", {}).get("pending") and args.action != "status":
            if (args.action != "resume" or state.get("target") !=
                    [cfg[k] for k in ("region", "compartment_id", "namespace", "demo_id")]):
                raise ValueError("同じ環境で resume を実行し Gold PAR の失効を確認してください")
            try:
                gold_transfer.recover(Manager(cfg, state, save))
            except Exception:
                raise SystemExit("Gold PAR の失効未確認。対象・権限を確認し resume してください") from None
        if args.action in ("catalog-setup", "load-history", "probe-copy", "cleanup-copy", "recover-copy", "stop-spark"):
            from .catalog_ops import operate
            try:
                return operate(args, cfg, state, save)
            except Exception as exc:
                message = str(exc) if type(exc) is ValueError and args.action not in ("probe-copy", "cleanup-copy", "recover-copy") else type(exc).__name__
                raise SystemExit("診断・準備を停止しました。対象・権限・進捗を確認してください " + message) from None
        if args.action in ("inspect-ai", "inspect-catalog"):
            if (state.get("mode") not in ("aidp_new", "existing", "terraform_dw")
                    or state.get("target") != [cfg[k] for k in ("region", "compartment_id", "namespace", "demo_id")]
                    or state.get("approved_endpoint", state.get("monitor_endpoint")) != cfg["aidp_endpoint"]):
                raise ValueError("監視先が承認済み AI 構成と一致しません")
            if cfg["platform"] == "alloy":
                from .environment import alloy_ready
                alloy_ready(cfg, "AI Agent")
            try:
                manager = Manager(cfg, state, save)
                manager.check()
                if args.action == "inspect-catalog":
                    if not state.get("resource_ids") or state.get("cleanup_started") or state.get("deleted"):
                        raise ValueError("構築済みの AI 環境が必要です")
                    if state["mode"] != lakehouse.mode(cfg) or state.get("existing_adb_id") != cfg.get("existing_adb_id"):
                        raise ValueError("作成方式が一致しません")
                    if cfg["platform"] == "alloy":
                        alloy_ready(cfg, "カタログ確認")
                    ids, _ = inspect_state(manager, manager.tf_state())
                    if ids != state["resource_ids"]:
                        raise ValueError("構築時の対象と一致しません")
                    aidp = ids.get("aidp") or state["sdk_aidp"]
                    lakehouse.owned_platform(manager, aidp)
                    adb = ids.get("adb") or state.get("existing_adb_id")
                    if state["mode"] == "aidp_new":
                        adb = lakehouse.linked(manager, aidp).id
                    wb = Workbench(dict(cfg, aidp=aidp), aidp, manager.ai.base_client.signer)
                    report = wb.catalog_review(adb)
                    state["catalog_review"] = report
                    save()
                    return report
                result = lakehouse.observe(manager)
                tainted = any(i.get("status") == "tainted" for r in manager.tf_state()["resources"] for i in r["instances"])
            except Exception as exc:
                raise SystemExit("AI 読取診断を停止しました。所有情報・参照権限・作業要求を確認してください " + type(exc).__name__) from None
            return {"監視": result, "tainted": tainted, "実測": state.get("observed_db")}
        if args.action == "status":
            return state
        if state.get("deleted"):
            raise ValueError("削除済みです。新しいデモには別の demo_id を使用してください")
        action = args.action
        if action in ("destroy", "destroy-plan") and state.get("agent", {}).get("pending"):
            raise ValueError("AI 作成結果が未確定です。元の run を resume して照合してください")
        if any(state.get(k) for k in ("stop_spark", "creating_spark", "sending_run")) and action != "resume":
            raise ValueError("専用 Spark の停止未確認。resume または stop-spark で確認してください")
        if state.get("copy_probe", {}).get("pending"):
            raise ValueError("診断 PAR の失効を recover-copy で確認してください")
        restart_gold = (action == "run" and state.get("successful_run") and state.get("gold_par")
                        and state["gold_par"]["phase"] in ("issuing", "copying"))
        scenario = args.scenario
        if action == "run" and state.get("mode") in ("aidp_new", "terraform_dw") and state.get("resource_ids"):
            if (state.get("pending_run") and not restart_gold) or state.get("cleanup_started") or state.get("orm_job"):
                raise ValueError("実行中の処理を resume してください")
            signature = fingerprint([cfg, spec, scenario, state["resource_ids"], state.get("observed_db")])
            if not args.approve:
                code = fingerprint([signature, uuid.uuid4().hex])[:16]
                state["run_approval"] = {"signature": signature, "code": code}
                save()
                return {"承認コード": code, "実測": state.get("observed_db"), "対象": state["resource_ids"],
                        "承認済み AI 構成": state.get("approved_agent"), "Spark": state.get("approved_compute"),
                        "共用 DB": state.get("db_link", {}).get("adb"), "経路確認": state.get("catalog_review"),
                        "追加実行": "SINGLE Wallet・DB 認証、スキーマと APEX、Spark、採用時のみ AI Compute・Agent 配備・推論費用",
                        "シナリオ": scenario, "Spark 経路": cfg.get("spark_routes", {}).get("write", {}).get("kind", "par"),
                        "Gold 転送": None if catalog.selected(cfg) else gold_transfer.NOTICE,
                        "カタログ公開": ("既知行・追記・再読取・SKIP、SQLcl 照合、ADMIN で専用公開処理を実行"
                                      if catalog.selected(cfg) else None)}
            check = state.get("run_approval", {})
            require_approval(check.get("code"), args.approve)
            if signature != check["signature"]:
                raise ValueError("実行内容が変化しました。再承認してください")
            state.pop("run_approval")
            state["run_signature"] = signature
        if action == "resume":
            action = state.get("action")
            if not action:
                raise ValueError("再開対象はありません")
            scenario = state["scenario"]
            if action == "run" and state.get("mode") in ("aidp_new", "terraform_dw"):
                signature = fingerprint([cfg, spec, scenario, state.get("resource_ids"), state.get("observed_db")])
                if not state.get("resource_ids") or state.get("run_signature") != signature:
                    raise ValueError("追加実行の承認が必要です。run で対象を再提示してください")
            if state.get("spec_hash") != digest(json.dumps(spec, sort_keys=True).encode()):
                raise ValueError("保存した仕様と異なります。再開時は元の --spec を指定してください")
        else:
            if state.get("deletion", {}).get("destroy_job") and action != "destroy":
                raise ValueError("削除結果の確認を resume してください")
            if (state.get("apply_job") and state.get("plan") and not state.get("db_link")
                    and not state.get("sdk_aidp") and state.get("mode") in ("aidp_new", "existing")):
                raise ValueError("Apply 後の所有照合を resume してください")
            if state.get("apply_job") and state.get("plan") and action not in ("destroy-plan", "destroy"):
                raise ValueError("Apply 後の監視は resume で再開してください")
            if state.get("orm_job"):
                raise ValueError("進行中の Resource Manager ジョブを resume してください")
            if state.get("cleanup_started") and action not in ("destroy-plan", "destroy"):
                raise ValueError("削除処理を再開してください")
            if action in ("apply", "destroy") or (action == "plan" and getattr(args, "approve", None)):
                key = "plan" if action == "apply" else "deletion"
                code = state.get("stack_approval") if action == "plan" else state.get(key, {}).get("approval")
                require_approval(code, getattr(args, "approve", None))
                state["authorization"] = args.approve
            else:
                state.pop("authorization", None)
            if action not in ("destroy-plan", "destroy"):
                state.pop("deletion", None)
            if restart_gold:
                # 新規実行の承認後だけ別バッチへ進む。同じ COPY を再送しない。
                for key in ("gold_par", "successful_run", "pending_run", "run_token", "run_route"):
                    state.pop(key, None)
            if action not in ("destroy-plan", "destroy") and state.get("pending_run"):
                raise ValueError("前回のランを resume で照合してください")
            if action == "run":
                state.pop("spark_failed", None)
            state.update(
                action=action,
                scenario=scenario,
                spec_hash=digest(json.dumps(spec, sort_keys=True).encode()),
                completed=[],
            )
        stage("設定")
        try:
            if not cfg.get("region") or not cfg.get("compartment_id"):
                state["stage"] = "ヒアリングで作成先を確認"
                state.pop("pause", None)
                save()
                return {
                    "状態": state["stage"],
                    "プロファイル": cfg.get("profile"),
                    "進められる工程": "業務ヒアリング、仕様保存、Notebook 生成、ローカル検証",
                    "再開方法": "リージョンとコンパートメントが決まったら環境設定を更新し、同じ --env と --spec で resume を実行",
                }
            if action in ("destroy-plan", "destroy"):
                require(cfg, ("demo_id", "namespace", "profile", "aidp_endpoint"))
            else:
                require(cfg, required_keys(cfg))
                cfg["agent_plan"] = agent.settings(cfg, spec)
                if cfg["agent_plan"] and cfg["platform"] == "alloy":
                    from .environment import alloy_ready

                    alloy_ready(cfg, "AI Agent")
            binding = [cfg[k] for k in ("region", "compartment_id", "namespace", "demo_id")]
            if state.get("target", binding) != binding:
                raise ValueError("保存先は別の対象に紐付いています。別の --state を指定してください")
            state["target"] = binding
            done()
            if action in ("destroy-plan", "destroy"):
                from .cleanup import destroy, preview

                if state.get("approved_agent") and cfg["platform"] == "alloy":
                    from .environment import alloy_ready

                    alloy_ready(cfg, "AI Agent")
                stage("削除前確認")
                if not state.get("stack_id"):
                    raise ValueError("このデモが作成したスタックの記録がありません")
                if state.get("workspace") and state.get("approved_endpoint") != cfg["aidp_endpoint"]:
                    raise ValueError("AIDP 接続先が作成時と異なります")
                manager = Manager(cfg, state, save)
                if action == "destroy-plan":
                    result = preview(manager)
                else:
                    def cleanup_stage(label):
                        if state["stage"] != label:
                            done()
                            stage(label)

                    result = destroy(manager, state.get("authorization"), cleanup_stage)
                done()
            elif action in ("plan", "apply"):
                stage("基盤計画" if action == "plan" else "基盤作成")
                result = provisioning(action, cfg, folder, state, save, state.get("authorization"))
                done()
            else:
                result = real_run(cfg, spec, scenario, folder, state, stage, done, save)
            state.pop("authorization", None)
            state.update(action=None, last_result=result, stage="完了")
            state.pop("pause", None)
            save()
            return result
        except Exception as exc:
            from .environment import Unconfirmed

            step = state["stage"]
            safe_error = (
                str(exc)
                if isinstance(exc, (ValueError, RuntimeError, FileNotFoundError))
                else type(exc).__name__
            )
            if step in ("端末の資格情報", "Wallet", "DB検証"):
                safe_error = step + " の処理に失敗しました。秘密値を含む詳細は保存しません"
            if hasattr(exc, "status"):
                safe_error = f"HTTP {exc.status} {getattr(exc, 'code', '')}"
            if hasattr(exc, "args") and exc.args and hasattr(exc.args[0], "full_code"):
                safe_error = exc.args[0].full_code
            resume = shlex.join(
                [
                    sys.executable,
                    "demo.py",
                    "resume",
                    "--env",
                    args.env,
                    "--spec",
                    args.spec,
                    "--state",
                    str(args.state),
                ]
            )
            state["pause"] = {
                "完了済み工程": state["completed"],
                "操作対象": step,
                "理由": safe_error,
                "手順": GUIDE[step],
                "再開方法": resume,
            }
            if isinstance(exc, Unconfirmed):
                state["pause"]["手順"] = (
                    "Codex が対象環境の公式資料と doctor の読み取り結果を照合し、該当工程の方式・根拠・日付を確認します。"
                )
            save()
            if state.get("sending_run") or state.get("creating_spark"):
                raise SystemExit("作成応答未確定。課金継続の可能性があります。resume で同じ要求を照合してください") from None
            if state.get("stop_spark"):
                raise SystemExit("Spark 停止未確認。課金継続の可能性があります。resume でランを照合し、停止を確認してください") from None
            if (step in ("Spark経路", "カタログ確認") or isinstance(exc, TimeoutError)
                    or (step == "基盤作成" and not state.get("recovery_required") and "resume" in safe_error)):
                raise SystemExit("検証・監視を保留しています。再作成しません。\n" + json.dumps(state["pause"], ensure_ascii=False, indent=2))
            title = (
                "環境アダプターの確認待ち"
                if isinstance(exc, Unconfirmed)
                else "⚠ 手動操作が必要です。構築を一時停止しています"
            )
            raise SystemExit(title + "\n" + json.dumps(state["pause"], ensure_ascii=False, indent=2))
