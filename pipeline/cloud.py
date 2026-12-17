import base64
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from urllib.parse import urlsplit

from .spec import ROOT, adapter, digest, read, snapshot
from .workbench import Workbench

TF_KEYS = (
    "region",
    "profile",
    "demo_id",
    "compartment_id",
    "namespace",
    "admin_secret_id",
    "allowed_clients",
)
ADDRESSES = {
    "oci_ai_data_platform_ai_data_platform.demo",
    "oci_database_autonomous_database.demo",
    "oci_objectstorage_bucket.demo",
}
COST = (
    "ADB 2 ECPU・20 GB（自動拡張なし）、AIDP インスタンス、Spark ドライバーとワーカー各1台"
    "（各1 OCPU・16 GB、アイドル30分で停止）、非公開バケットの容量・リクエスト・転送、"
    "自動バックアップ。契約単価と起動時間で変動します。"
)
GUIDE = {
    "設定": "環境 JSON に表示された不足項目を設定してください。対象の秘密値は Vault に置き、OCID のみ指定します。",
    "基盤計画": "infra の Terraform 設定、対象コンパートメントでの参照権限、リージョンと CLI を確認してください。",
    "基盤作成": "同じ対象の Terraform state と実リソースを照合してください。途中失敗時は plan を再生成し差分を確認後に apply します。",
    "接続": "利用者 端末から ADB の TLS ポート、AIDP API と Object Storage の HTTPS へ到達できるか確認してください。Vault の3つの Secret Bundle の読取権限も確認してください。",
    "スキーマ": "ADB の ADMIN 権限、CARD_DEMO 用秘密と APEX バージョンを確認してください。対象は今回作成した ADB です。",
    "原本": "利用者 の対象デモバケットへの読書き権限を確認してください。",
    "計算環境": "Workbench で既定ワークスペースの利用権限、Compute の作成権限・Shape・サービス制限を確認してください。",
    "転送認証": "Workbench の Authorization and Access → Credential Store で、指定名の Secret Token に指定キーを登録します。値は CARD_DEMO の Vault シークレットと同じものです。実行ユーザーに利用権限を付与してください。",
    "ノートブック": "Job Runs の demo タスクで失敗セルを確認してください。Bronze はバケットの読取、Gold は書込、ADB は JDBC ドライバー・TLS 経路・ADB リソースプリンシパルのバケット読取を確認します。",
    "画面": "SQLCL_BIN を対応版に設定し、対象 ADB の CARD_DEMO ワークスペース、アプリの配備権限を確認してください。",
    "画面検証": "DEMO_VIEWER の Vault 資格情報、利用者 の HTTPS 接続経路と Chromium を確認してください。python -m playwright install chromium でブラウザーを準備した後、resume を実行します。",
    "照合": "対象 DB の DEMO_RECEIPT とアプリの解析スキーマを確認してください。受領した snapshot と入力が一致する必要があります。",
}


def persist(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def checked_plan(changes):
    for change in changes:
        if change["mode"] == "data":
            continue
        if change["address"] not in ADDRESSES or change["change"]["actions"] not in (["no-op"], ["create"]):
            raise ValueError("対象外・置換・変更・削除を含む計画です。自動適用を停止しました")


def terraform(directory, *args):
    proc = subprocess.run(
        [os.environ.get("TERRAFORM_BIN", "terraform"), *args], cwd=directory, text=True, capture_output=True
    )
    if proc.returncode:
        # tfvars は識別子のみ。診断の本文はローカル端末にだけ表示。
        print(proc.stderr, file=sys.stderr)
        raise RuntimeError("terraform " + args[0] + " が失敗しました")
    return proc.stdout


def require(cfg, keys):
    missing = [k for k in keys if not cfg.get(k)]
    if missing:
        raise ValueError("未設定: " + ", ".join(missing))


def provisioning(action, cfg, folder, state, save):
    require(cfg, TF_KEYS)
    target = {k: cfg[k] for k in TF_KEYS}
    stamp = digest(json.dumps(target, sort_keys=True).encode())
    directory = folder / "terraform"
    directory.mkdir(exist_ok=True)
    if action == "plan":
        shutil.copy2(ROOT / "infra/main.tf", directory / "main.tf")
        shutil.copy2(ROOT / "infra/.terraform.lock.hcl", directory / ".terraform.lock.hcl")
        persist(directory / "demo.tfvars.json", target)
        terraform(directory, "init", "-input=false", "-lockfile=readonly")
        terraform(directory, "plan", "-input=false", "-var-file=demo.tfvars.json", "-out=demo.tfplan")
        changes = json.loads(terraform(directory, "show", "-json", "demo.tfplan"))["resource_changes"]
        checked_plan(changes)
        state["plan"] = {"target": stamp, "sha256": digest((directory / "demo.tfplan").read_bytes())}
        save()
        return {
            "対象": target,
            "作成計画": {x["address"]: x["change"]["actions"] for x in changes},
            "課金範囲": COST,
        }
    if action == "apply":
        plan = state.get("plan", {})
        if plan.get("target") != stamp or plan.get("sha256") != digest(
            (directory / "demo.tfplan").read_bytes()
        ):
            raise ValueError("対象と一致する保存済み plan が必要です")
        print(f"{cfg['platform']} / {cfg['region']} / {cfg['compartment_id']} / {cfg['demo_id']}\n{COST}")
        terraform(directory, "apply", "-input=false", "demo.tfplan")
        state.pop("plan", None)
    outputs = json.loads(terraform(directory, "output", "-json"))
    return {k: outputs[k]["value"] for k in ("aidp", "adb", "bucket", "apex_url")}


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
        oci.secrets.SecretsClient(auth, signer=signer),
        oci.object_storage.ObjectStorageClient(
            auth, signer=signer, service_endpoint=cfg["object_endpoint"]
        ),
        signer,
    )


def real_run(cfg, spec, scenario, folder, state, stage, done, save):
    import oci

    business = adapter(spec["template"])

    require(
        cfg,
        (
            *TF_KEYS,
            "aidp_endpoint",
            "object_endpoint",
            "loader_secret_id",
            "viewer_secret_id",
            "shape",
            "spark_version",
            "credential_name",
            "credential_key",
        ),
    )
    for key in ("aidp_endpoint", "object_endpoint"):
        url = urlsplit(cfg[key])
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.query
            or url.fragment
            or url.path.strip("/")
        ):
            raise ValueError("HTTPS エンドポイントが必要です: " + key)
    stage("接続")
    infra = provisioning("outputs", cfg, folder, state, save)
    cfg = dict(cfg, **infra, template=spec["template"])
    db, vault, store, signer = clients(cfg)
    adb = db.get_autonomous_database(infra["adb"]).data
    if (
        adb.compartment_id != cfg["compartment_id"]
        or (adb.freeform_tags or {}).get("DemoOwner") != cfg["demo_id"]
    ):
        raise ValueError("ADB の所有タグまたはコンパートメントが一致しません")
    tls = [
        p.value
        for p in adb.connection_strings.profiles
        if p.tls_authentication == "SERVER" and p.consumer_group == "LOW"
    ]
    if not tls:
        raise RuntimeError("ADB に TLS（SERVER / LOW）の接続記述子がありません")
    cfg["dsn"] = tls[0]

    def secret(key):
        value = vault.get_secret_bundle(cfg[key]).data.secret_bundle_content.content
        return base64.b64decode(value, validate=True).decode()

    admin, loader, viewer = [secret(k) for k in ("admin_secret_id", "loader_secret_id", "viewer_secret_id")]
    done()
    stage("スキーマ")
    release, wid = business.prepare_database(cfg, admin, loader, viewer)
    done()
    stage("原本")
    version, files = snapshot(spec, scenario)
    keys = []
    for name, body in files.items():
        key = f"raw/{name}-{digest(body)}.jsonl"
        try:
            store.put_object(cfg["namespace"], cfg["bucket"], key, body, if_none_match="*")
        except oci.exceptions.ServiceError as e:
            if e.status != 412:
                raise
            existing = store.get_object(cfg["namespace"], cfg["bucket"], key).data.content
            if existing != body:
                raise ValueError("保存済み原本が異なります")
        keys.append(key)
    done()
    notebook = business.render(cfg, version, keys, spec)
    persist(folder / (spec["template"] + ".ipynb"), notebook)
    wb = Workbench(cfg, infra["aidp"], signer)
    stage("転送認証")
    if not wb.select("/credentials", "displayName", cfg["credential_name"]):
        raise ValueError(
            f"Credential Store に {cfg['credential_name']} がありません。キーは {cfg['credential_key']} です"
        )
    done()
    stage("計算環境")
    cluster = wb.prepare(state, save)
    done()
    stage("ノートブック")
    state.setdefault("run_token", uuid.uuid4().hex)
    save()
    run_id = wb.submit(notebook, cluster, version, state, save)
    done()
    stage("画面")
    app_id = business.deploy(cfg, loader, release, wid)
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
        "screen": f"{base}/ords/f?p={app_id}:1",
        **observations,
        "showcase": spec["showcase"],
        "verified": "ADB 件数・取引ID・APEX メタデータ照合済み。画面表示は未確認",
    }
    stage("画面検証")

    screenshot = folder / ("screen-" + state["run_token"] + ".png")
    business.verify_screen(report, viewer, screenshot)
    report.update(
        verified="ADB・APEX メタデータ・ログイン後の件数と根拠明細を照合", screenshot=str(screenshot)
    )
    done()
    persist(folder / ("result-" + state["run_token"] + ".json"), report)
    state.pop("pending_run", None)
    state.pop("run_token", None)
    return report


def execute(args, spec):
    cfg = read(args.env)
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

        if args.action == "status":
            return state
        action = args.action
        scenario = args.scenario
        if action == "resume":
            action = state.get("action")
            if not action:
                raise ValueError("再開対象はありません")
            scenario = state["scenario"]
            if state.get("spec_hash") != digest(json.dumps(spec, sort_keys=True).encode()):
                raise ValueError("保存した仕様と異なります。再開時は元の --spec を指定してください")
        else:
            if state.get("pending_run") or state.get("run_token"):
                raise ValueError("前回のランを resume で照合してください")
            state.update(
                action=action,
                scenario=scenario,
                spec_hash=digest(json.dumps(spec, sort_keys=True).encode()),
                completed=[],
            )
        stage("設定")
        try:
            if not cfg.get("compartment_id"):
                state["stage"] = "ヒアリングで作成先を確認"
                state.pop("pause", None)
                save()
                return {
                    "状態": state["stage"],
                    "プロファイル": cfg.get("profile"),
                    "進められる工程": "業務ヒアリング、仕様保存、Notebook 生成、ローカル検証",
                    "再開方法": "案件の作成先が決まったら環境設定を更新し、同じ --env と --spec で resume を実行",
                }
            require(cfg, TF_KEYS)
            binding = [cfg[k] for k in ("region", "compartment_id", "namespace", "demo_id")]
            if state.get("target", binding) != binding:
                raise ValueError("保存先は別の対象に紐付いています。別の --state を指定してください")
            state["target"] = binding
            done()
            if action in ("plan", "apply"):
                stage("基盤計画" if action == "plan" else "基盤作成")
                result = provisioning(action, cfg, folder, state, save)
                done()
            else:
                result = real_run(cfg, spec, scenario, folder, state, stage, done, save)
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
            title = (
                "環境アダプターの確認待ち"
                if isinstance(exc, Unconfirmed)
                else "⚠ 手動操作が必要です。構築を一時停止しています"
            )
            raise SystemExit(title + "\n" + json.dumps(state["pause"], ensure_ascii=False, indent=2))
