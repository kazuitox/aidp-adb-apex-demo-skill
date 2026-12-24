import os
import re
import shutil
import subprocess
import tempfile

from .spec import ROOT


def scalar(cursor, sql, **kwargs):
    cursor.execute(sql, kwargs)
    return cursor.fetchone()[0]


def sqlcl(script, cwd=ROOT):
    exe = os.environ.get("SQLCL_BIN") or shutil.which("sql") or shutil.which("sqlcl")
    if not exe:
        raise RuntimeError("SQLcl がありません。SQLCL_BIN に対応版の実行ファイルを指定してください")
    result = subprocess.run(
        [exe, "-S", "/nolog"],
        input="set echo off\nset define off\n"
        "whenever sqlerror exit failure rollback\n" + script + "\nexit\n",
        text=True,
        capture_output=True,
        cwd=cwd,
        env=dict(os.environ, LANG="en_US.UTF-8"),
    )
    if result.returncode or re.search(r"(?m)^\s*(?:ORA-|SP2-|Error |Unknown Command)", result.stdout):
        # 接続行は秘密を含む可能性があるため、出力をそのまま保存しない。
        codes = re.findall(r"(?:ORA-|SP2-)\d+", result.stdout + result.stderr)
        raise RuntimeError("SQLcl の実行失敗 " + ", ".join(codes))
    return result.stdout


def ensure_business_user(c, cfg, loader_pass):
    exists = scalar(c, "select count(*) from dba_users where username='AIDP_DEMO'")
    workspace = scalar(c, "select count(*) from apex_workspaces where workspace='AIDP_DEMO'")
    record = cfg.get("_schema_record")
    if record:
        state, save = record
        if state.get("mode") != "aidp_new" or state["db_link"]["adb"] != cfg["adb"]:
            raise ValueError("専用 ALH の確認が必要です")
        previous = state.get("business_schema")
        if exists or workspace or previous:
            if not exists or not previous or previous["adb"] != cfg["adb"]:
                raise ValueError("同名スキーマ・Workspace の所有を確認できません")
            if previous["uid"] != scalar(c, "select user_id from dba_users where username='AIDP_DEMO'"):
                raise ValueError("業務ユーザーの識別子が変わりました")
            if workspace and previous.get("workspace") != scalar(
                    c, "select workspace_id from apex_workspaces where workspace='AIDP_DEMO'"):
                raise ValueError("同名 Workspace を流用できません")
    if not exists:
        c.execute('create user AIDP_DEMO identified by "' + loader_pass + '" quota 100M on data')
        if record:
            state["business_schema"] = dict(adb=cfg["adb"], name="AIDP_DEMO",
                uid=scalar(c, "select user_id from dba_users where username='AIDP_DEMO'"))
            save()
    c.execute("grant create session, create table, create procedure to AIDP_DEMO")


def schema(cfg, admin_pass, loader_pass, viewer_pass):
    import oracledb

    if any(c in loader_pass for c in '"\r\n\0') or not loader_pass:
        raise ValueError("スキーマのパスワードに改行・二重引用符は使えません")
    with oracledb.connect(user="ADMIN", password=admin_pass, **connection(cfg)) as admin:
        c = admin.cursor()
        version = scalar(c, "select version_no from apex_release")
        release = ".".join(version.split(".")[:2])
        if release not in ("26.1", "26.2"):
            raise RuntimeError(f"対象 APEX {version} 用のエクスポートが必要です。対応版は 26.1 / 26.2")
        shared = cfg.get("_catalog_stage")
        if not shared:
            ensure_business_user(c, cfg, loader_pass)
            c.execute("grant execute on DBMS_CLOUD to AIDP_DEMO")
        else:
            state, save = cfg["_schema_record"]
            old = state["catalog_db"].get("workspace")
            current = scalar(c, "select max(workspace_id) from apex_workspaces where workspace='AIDP_DEMO'")
            if current != old:
                raise ValueError("未登録の Workspace を流用できません")
        if not scalar(c, "select count(*) from apex_workspaces where workspace='AIDP_DEMO'"):
            c.execute(
                "begin apex_instance_admin.add_workspace(p_workspace=>'AIDP_DEMO',p_primary_schema=>'AIDP_DEMO'); end;"
            )
        wid = scalar(c, "select workspace_id from apex_workspaces where workspace='AIDP_DEMO'")
        if cfg.get("_schema_record"):
            state, save = cfg["_schema_record"]
            state["catalog_db" if shared else "business_schema"]["workspace"] = wid
            save()
        c.callproc("apex_util.set_security_group_id", [wid])
        if (
            scalar(
                c,
                "select count(*) from apex_workspace_apex_users where workspace_id=:wid and user_name='DEMO_VIEWER'",
                wid=wid,
            )
            == 0
        ):
            c.execute(
                "begin apex_util.create_user(p_user_name=>'DEMO_VIEWER',p_web_password=>:pw,"
                "p_default_schema=>'AIDP_DEMO',p_change_password_on_first_use=>'N'); end;",
                pw=viewer_pass,
            )
        admin.commit()
    if shared:
        return release, wid
    with oracledb.connect(user="AIDP_DEMO", password=loader_pass, **connection(cfg)) as conn:
        c = conn.cursor()
        if scalar(c, "select sys_context('USERENV','CURRENT_SCHEMA') from dual") != "AIDP_DEMO":
            raise ValueError("業務専用スキーマ以外にテーブルは作成できません")
        for ddl in re.split(r"(?m)^/\s*$", (ROOT / "db/schema.sql").read_text()):
            ddl = ddl.strip()
            if not ddl:
                continue
            table = re.match(r"create table (\w+)", ddl)
            if table and scalar(
                c, "select count(*) from user_tables where table_name=:t", t=table[1].upper()
            ):
                continue
            c.execute(ddl)
        if scalar(c, "select count(*) from user_errors where name='DEMO_PUBLISH' and attribute='ERROR'"):
            raise RuntimeError("DEMO_PUBLISH のコンパイルエラー。USER_ERRORS を確認してください")
    return release, wid


def deploy(cfg, loader_pass, release, wid):
    app = "app" if release == "26.2" else "app-26.1"
    from .spec import adapter

    with tempfile.TemporaryDirectory(prefix="aidp-apex-") as work:
        source = shutil.copytree(ROOT / app, os.path.join(work, app))
        customize(source, adapter(cfg["template"]).module)
        return import_app(cfg, loader_pass, wid, app, work)


def customize(source, model):
    from pathlib import Path

    entity, metric = {
        "days_to_renewal": ("顧客・担当者", "ARR（USD）"),
        "min_customers": ("設備・地域", "供給先数"),
        "change_pct": ("対象名", "直近実績"),
    }[model.KEY]
    for path in Path(source).rglob("*.apx"):
        text = path.read_text(encoding="utf-8")
        text = text.replace("業務フォロー管理", model.TITLE)
        text = text.replace("顧客・担当者 / 設備・地域", entity)
        text = text.replace("ARR（USD）/ 供給先数", metric)
        text = text.replace("指標合計", model.METRIC)
        path.write_text(text, encoding="utf-8")


def import_app(cfg, loader_pass, wid, app, work):
    import oracledb

    if "Validation successful" not in sqlcl("apex validate -input " + app, work):
        raise RuntimeError(
            f"SQLcl が {app} を検証できません。SQLcl の apex validate 対応を確認してください"
        )
    with oracledb.connect(user="AIDP_DEMO", password=loader_pass, **connection(cfg)) as conn:
        c = conn.cursor()
        c.execute(
            "select application_id from apex_applications where workspace='AIDP_DEMO' and alias='AIDP-DEMO'"
        )
        row = c.fetchone()
        if not row:
            c.callproc("apex_util.set_security_group_id", [wid])
            c.callproc("apex_application_install.generate_application_id")
        app_id = (
            row[0] if row else scalar(c, "select apex_application_install.get_application_id from dual")
        )
        sqlcl(
            login(cfg, "AIDP_DEMO", loader_pass)
            + f"apex import -input {app} -workspaceid {int(wid)} -schema AIDP_DEMO -id {int(app_id)} -alias AIDP-DEMO", work
        )
        if (
            scalar(
                c,
                "select count(*) from apex_application_pages where application_id=:a and page_id=1",
                a=app_id,
            )
            != 1
        ):
            raise RuntimeError("APEX の配備先にダッシュボードが見つかりません")
        if scalar(c, """select count(*) from apex_applications where application_id=:a
                and workspace='AIDP_DEMO' and owner='AIDP_DEMO'""", a=app_id) != 1:
            raise ValueError("APEX 解析スキーマが一致しません")
        for table in ("demo_alerts", "demo_evidence"):
            c.execute(f"select 1 from {table} where 1=0")
        return int(app_id)


def connection(cfg):
    return cfg.get("_client_connect", {"dsn": cfg["dsn"]})


def login(cfg, user, password):
    if re.search(r'["\r\n\x00]', password):
        raise ValueError("SQLcl 認証形式を確認してください")
    settings = connection(cfg)
    folder = settings.get("wallet_location")
    setup = f'set cloudconfig "{folder}/single.zip"\n' if folder else ""
    return setup + f'connect {user}/"{password}"@{settings["dsn"]}\n'


def diagnostics(cfg, admin, state, save):
    import oracledb

    result = state["db_checks"] = {}

    def passed(key, value=True):
        result[key] = value
        save()
        if not value:
            raise ValueError("接続確認に失敗した項目 " + key)

    with oracledb.connect(user="ADMIN", password=admin, **connection(cfg)) as conn:
        c = conn.cursor()
        passed("ADMIN", scalar(c, "select user from dual") == "ADMIN")
        passed("Python SELECT 1", scalar(c, "select 1 from dual") == 1)
        passed("TCPS LOW", scalar(c, """select count(*) from dual
            where lower(sys_context('USERENV','NETWORK_PROTOCOL'))='tcps'
            and lower(sys_context('USERENV','SERVICE_NAME')) like '%\\_low%' escape '\\'""") == 1)
        passed("APEX", scalar(c, "select version_no from apex_release"))
        passed("APEX VALID", scalar(c, "select count(*) from dba_registry where comp_id='APEX' and status='VALID'") == 1)
        passed("APEX_ADMINISTRATOR_ROLE", scalar(c, "select count(*) from session_roles where role='APEX_ADMINISTRATOR_ROLE'") == 1)
        passed("APEX_INSTANCE_ADMIN", scalar(c, """select count(*) from all_procedures
            where object_name='APEX_INSTANCE_ADMIN' and procedure_name='ADD_WORKSPACE'""") > 0)
        if cfg.get("aidp_ai") or cfg.get("agent"):
            passed("CREATE USER", scalar(c, "select count(*) from session_privs where privilege='CREATE USER'") == 1)
    output = sqlcl(login(cfg, "ADMIN", admin) +
                   "set heading off\nselect 1 from dual;\nselect 'CHECK_'||user from dual;")
    passed("SQLcl SELECT 1", bool(re.search(r"(?m)^\s*1\s*$", output)) and "CHECK_ADMIN" in output)
    result["APEX 管理画面"] = "未確認"
    save()
    if cfg.get("verify_admin_ui") is True:
        from .screen import admin_check
        admin_check(cfg["apex_url"], admin)
        passed("APEX 管理画面", "ログイン・Create Workspace 確認済み")
    return result
