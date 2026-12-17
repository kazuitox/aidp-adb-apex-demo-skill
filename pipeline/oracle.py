import os
import re
import shutil
import subprocess

from .spec import ROOT


def scalar(cursor, sql, **kwargs):
    cursor.execute(sql, kwargs)
    return cursor.fetchone()[0]


def sqlcl(script):
    exe = os.environ.get("SQLCL_BIN") or shutil.which("sql") or shutil.which("sqlcl")
    if not exe:
        raise RuntimeError("SQLcl がありません。SQLCL_BIN に対応版の実行ファイルを指定してください")
    result = subprocess.run(
        [exe, "-S", "/nolog"],
        input="set echo off\nset define off\n"
        "whenever sqlerror exit failure rollback\n" + script + "\nexit\n",
        text=True,
        capture_output=True,
        cwd=ROOT,
    )
    if result.returncode or re.search(r"(?m)^\s*(?:ORA-|SP2-|Error |Unknown Command)", result.stdout):
        # 接続行は秘密を含む可能性があるため、出力をそのまま保存しない。
        codes = re.findall(r"(?:ORA-|SP2-)\d+", result.stdout + result.stderr)
        raise RuntimeError("SQLcl の実行失敗 " + ", ".join(codes))
    return result.stdout


def schema(cfg, admin_pass, loader_pass, viewer_pass):
    import oracledb

    dsn = cfg["dsn"]
    if any(c in loader_pass for c in '"\r\n\0') or not loader_pass:
        raise ValueError("スキーマのパスワードに改行・二重引用符は使えません")
    with oracledb.connect(user="ADMIN", password=admin_pass, dsn=dsn) as admin:
        c = admin.cursor()
        version = scalar(c, "select version_no from apex_release")
        release = ".".join(version.split(".")[:2])
        if release not in ("26.1", "26.2"):
            raise RuntimeError(f"対象 APEX {version} 用のエクスポートが必要です。対応版は 26.1 / 26.2")
        if not scalar(c, "select count(*) from dba_users where username='CARD_DEMO'"):
            c.execute('create user CARD_DEMO identified by "' + loader_pass + '" quota 100M on data')
        c.execute("grant create session, create table, create procedure to CARD_DEMO")
        c.execute("grant execute on dbms_cloud to CARD_DEMO")
        if not scalar(
            c,
            "select count(*) from dba_credentials where owner='ADMIN' and credential_name='OCI$RESOURCE_PRINCIPAL'",
        ):
            c.execute("begin dbms_cloud_admin.enable_resource_principal(); end;")
        if not scalar(
            c,
            "select count(*) from dba_tab_privs where grantee='CARD_DEMO' and owner='ADMIN' and table_name='OCI$RESOURCE_PRINCIPAL'",
        ):
            c.execute("begin dbms_cloud_admin.enable_resource_principal(username=>'CARD_DEMO'); end;")
        if not scalar(c, "select count(*) from apex_workspaces where workspace='CARD_DEMO'"):
            c.execute(
                "begin apex_instance_admin.add_workspace(p_workspace=>'CARD_DEMO',p_primary_schema=>'CARD_DEMO'); end;"
            )
        wid = scalar(c, "select workspace_id from apex_workspaces where workspace='CARD_DEMO'")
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
                "p_default_schema=>'CARD_DEMO',p_change_password_on_first_use=>'N'); end;",
                pw=viewer_pass,
            )
        admin.commit()
    with oracledb.connect(user="CARD_DEMO", password=loader_pass, dsn=dsn) as conn:
        c = conn.cursor()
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
    import oracledb

    app = "app" if release == "26.2" else "app-26.1"
    if "Validation successful" not in sqlcl("apex validate -input " + app):
        raise RuntimeError(
            f"SQLcl が {app} を検証できません。SQLcl の apex validate 対応を確認してください"
        )
    with oracledb.connect(user="CARD_DEMO", password=loader_pass, dsn=cfg["dsn"]) as conn:
        c = conn.cursor()
        c.execute(
            "select application_id from apex_applications where workspace='CARD_DEMO' and alias='CARD-DEMO'"
        )
        row = c.fetchone()
        if not row:
            c.callproc("apex_util.set_security_group_id", [wid])
            c.callproc("apex_application_install.generate_application_id")
        app_id = (
            row[0] if row else scalar(c, "select apex_application_install.get_application_id from dual")
        )
        sqlcl(
            f'connect CARD_DEMO/"{loader_pass}"@{cfg["dsn"]}\n'
            f"apex import -input {app} -workspaceid {int(wid)} -schema CARD_DEMO -id {int(app_id)} -alias CARD-DEMO"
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
        return int(app_id)
