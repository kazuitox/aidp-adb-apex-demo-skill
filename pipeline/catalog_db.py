"""共用 ALH の専用スキーマ、権限差分と DB 側公開。SQL は固定名と検証済み識別子だけで構成。"""
import re
import uuid

from . import oracle, passwords
from .resource_manager import fingerprint, require_approval
from .spec import ROOT

APP = "AIDP_DEMO"
COLUMNS = [("BATCH_ID", "VARCHAR2", 32), ("KIND", "VARCHAR2", 1), ("ALERT_ID", "VARCHAR2", 100),
           ("DETAIL_ID", "VARCHAR2", 100), ("ENTITY_NAME", "VARCHAR2", 80), ("REASON", "VARCHAR2", 500),
           ("METRIC_VALUE", "NUMBER", 18), ("DETAIL_COUNT", "NUMBER", 10)]


def names(cfg):
    if not re.fullmatch("[a-z][a-z0-9]{3,11}", cfg["demo_id"]):
        raise ValueError("demo_id を確認してください")
    prefix = "D_" + cfg["demo_id"].upper()
    return prefix + "_OWNER", prefix + "_LOAD", prefix + "_READ"


def rows(c, sql, **params):
    c.execute(sql, params)
    return c.fetchall()


def grants(owner, user, write=True, table="DEMO_STAGE"):
    required = {"CREATE SESSION": "create session", "SELECT": f"select on {owner}.{table}"}
    if write:
        required.update({"INSERT": f"insert on {owner}.{table}", "DWROLE": "DWROLE",
                         "EXECUTE": "execute on DBMS_CLOUD",
                         "READ": "read on directory DATA_PUMP_DIR", "WRITE": "write on directory DATA_PUMP_DIR"})
    return {k: f"grant {sql} to {user}" for k, sql in required.items()}


def privileges(c, owner, user, write=True, table="DEMO_STAGE"):
    required = grants(owner, user, write, table)
    try:
        roles = dict(rows(c, "select granted_role,default_role from dba_role_privs where grantee=:u", u=user))
        found = rows(c, """
          select grantee,privilege from dba_sys_privs where privilege='CREATE SESSION'
          and (grantee=:u or grantee in (select granted_role from dba_role_privs where grantee=:u))
          union all select grantee,privilege from dba_tab_privs
          where (grantee=:u or grantee in (select granted_role from dba_role_privs where grantee=:u))
          and ((owner=:o and table_name=:t and privilege in ('SELECT','INSERT','UPDATE','DELETE'))
          or (table_name='DATA_PUMP_DIR' and type='DIRECTORY' and privilege in ('READ','WRITE'))
          or (privilege='EXECUTE' and (owner,table_name) in
              (select table_owner,table_name from dba_synonyms where owner='PUBLIC' and synonym_name='DBMS_CLOUD')))
          """, u=user, o=owner, t=table)
    except Exception:
        return {"未確認": sorted(required), "SQL": []}
    direct = {p for g, p in found if g == user} | set(roles)
    missing = sorted(set(required) - direct)
    return {"直接": sorted(direct), "ロール経由": sorted([g, p] for g, p in found if g != user),
            "デフォルトロール": roles, "不足": missing, "SQL": [required[k] for k in missing],
            "要調査": bool(direct.intersection({"UPDATE", "DELETE", "DBA"})
                         or roles.get("DWROLE") == "NO")}


def identity(c, name):
    result = rows(c, "select user_id,authentication_type from dba_users where username=:u", u=name)
    return list(result[0]) if result else None


def structure(c, owner):
    cols = rows(c, """select column_name,data_type,case when data_type='NUMBER' then data_precision else char_length end
        from dba_tab_columns where owner=:o and table_name='DEMO_STAGE' order by column_id""", o=owner)
    pk = rows(c, """select b.column_name from dba_constraints a join dba_cons_columns b
        on a.owner=b.owner and a.constraint_name=b.constraint_name
        where a.owner=:o and a.table_name='DEMO_STAGE' and a.constraint_type='P'
        and a.status='ENABLED' and a.validated='VALIDATED' order by b.position""", o=owner)
    return cols == COLUMNS and [r[0] for r in pk] == ["BATCH_ID", "KIND", "DETAIL_ID"]


def inspect(c, cfg, state):
    owner, load, reader = names(cfg)
    binding = state.get("catalog_db", {})
    if (state.get("mode") != "aidp_new" or state["db_link"]["adb"] != cfg["adb"]
            or binding.get("adb", cfg["adb"]) != cfg["adb"] or state.get("business_schema")):
        raise ValueError("専用の新規 ALH が必要です。既存構成は移行しません")
    users = {u: identity(c, u) for u in (owner, load, reader, APP)}
    if any(binding.get("users", {}).get(u) != uid for u, uid in users.items()):
        raise ValueError("未登録または変更された DB ユーザーがあります")
    if users[owner] and users[owner][1] != "NONE":
        raise ValueError("所有者は NO AUTHENTICATION に限定します")
    if users[owner] and binding.get("installed") and not structure(c, owner):
        raise ValueError("ステージの列順、型または主キーが不一致です")
    quota = rows(c, "select max_bytes,bytes from dba_ts_quotas where username=:u and tablespace_name='DATA'", u=owner)
    rights = privileges(c, owner, load)
    if users[owner] and (not quota or any(limit != -1 and used >= limit for limit, used in quota)):
        rights["要調査"] = True
        rights["容量"] = "所有者の DATA クォータを確認してください"
    if users[load] and not rights.get("未確認"):
        extra = rows(c, """select privilege from dba_sys_privs where grantee=:u and privilege <> 'CREATE SESSION'
            union select granted_role from dba_role_privs where grantee=:u and granted_role <> 'DWROLE'
            union select owner||'.'||table_name||' '||privilege from dba_tab_privs where grantee=:u
              and not ((owner=:o and table_name='DEMO_STAGE' and privilege in ('SELECT','INSERT'))
                  or (type='DIRECTORY' and table_name='DATA_PUMP_DIR' and privilege in ('READ','WRITE'))
                  or (privilege='EXECUTE' and (owner,table_name) in
                      (select table_owner,table_name from dba_synonyms where owner='PUBLIC' and synonym_name='DBMS_CLOUD')))""",
                     u=load, o=owner)
        if extra:
            rights.update(要調査=True, 追加権限=sorted(x[0] for x in extra))
    return {"ALH": cfg["adb"], "所有者・投入・参照・APEX": users, "所有者 DATA 上限と使用量": quota,
            "構築": [] if binding.get("installed") else [
                "所有者 NO AUTHENTICATION / DATA 100M、投入・参照・APEX 専用ユーザー",
                "業務表、ステージ、受領履歴、公開 PL/SQL、既知行、APEX 用シノニム",
                "参照と APEX に CREATE SESSION と公開表 SELECT、APEX に受領表 SELECT"],
            "投入": rights, "注意": "DWROLE は広い権限を含み、DATA_PUMP_DIR は共有です。DB とストレージは有料。Spark 起動なし",
            "定義": fingerprint([(ROOT / "db" / f).read_text() for f in ("schema.sql", "catalog_publish.sql")])}


def install(c, cfg, state, save, plan):
    owner, load, reader = names(cfg)
    record = state.setdefault("catalog_db", {"adb": cfg["adb"], "users": {}, "marker": uuid.uuid4().hex})
    if not record.get("installed"):
        keys = passwords.prepare(state, save, ("CATALOG_LOAD", "CATALOG_READER", APP))
        for user, password in zip((owner, load, reader, APP), (None, *keys)):
            if user in record["users"]:
                continue
            auth = "no authentication quota 100M on data" if user == owner else f'identified by "{password}"'
            c.execute(f"create user {user} {auth}")
            record["users"][user] = identity(c, user)
            save()
        tables = (ROOT / "db/schema.sql").read_text().split("create or replace procedure")[0]
        tables = tables.replace("reason varchar2(500 char), metric_value number(18), detail_count number(10)",
                                "reason varchar2(500 char), metric_value number(18), detail_count number(10), "
                                "primary key(batch_id,kind,detail_id)")
        tables += """create table demo_batches (batch_id varchar2(32) primary key, snapshot varchar2(24),
            row_count number, total_value number, published_at timestamp with time zone)
        /"""
        for ddl in re.split(r"(?m)^\s*/\s*$", tables):
            if not ddl.strip():
                continue
            name = ddl.split()[2].upper()
            if not oracle.scalar(c, "select count(*) from dba_tables where owner=:o and table_name=:t", o=owner, t=name):
                c.execute(ddl.strip().replace("create table ", f"create table {owner}.", 1)
                          .replace("references demo_alerts", f"references {owner}.demo_alerts"))
        if not structure(c, owner):
            raise ValueError("ステージ構造の確認に失敗しました")
        c.execute((ROOT / "db/catalog_publish.sql").read_text().replace("@OWNER@", owner))
        if oracle.scalar(c, "select count(*) from dba_errors where owner=:o and name='DEMO_PUBLISH' and attribute='ERROR'", o=owner):
            raise ValueError("公開 PL/SQL のコンパイル失敗")
        for u in (reader, APP):
            c.execute(f"grant create session to {u}")
            for t in ("demo_alerts", "demo_evidence", "demo_receipt") if u == APP else ("demo_alerts", "demo_evidence"):
                c.execute(f"grant select on {owner}.{t} to {u}")
                if u == APP:
                    c.execute(f"create or replace synonym {APP}.{t} for {owner}.{t}")
        c.execute(f"""merge into {owner}.demo_stage d using (select :m id from dual) s
            on (d.batch_id=s.id) when not matched then insert(batch_id,kind,detail_id) values(s.id,'K',s.id)""",
                  m=record["marker"])
        c.connection.commit()
        record["installed"] = True
        save()
    for sql in plan["投入"]["SQL"]:
        c.execute(sql)


def setup(c, cfg, state, save, approval):
    plan = inspect(c, cfg, state)
    if plan["投入"].get("未確認") or plan["投入"].get("要調査"):
        state.pop("grant_plan", None)
        save()
        return plan
    subset = cfg.get("diagnostic_grants")
    if subset is not None:
        if not isinstance(subset, list) or len(subset) != 1 or subset[0] not in plan["投入"]["不足"]:
            raise ValueError("明示的な最小権限診断では不足項目を1つ指定してください")
        owner, load, _ = names(cfg)
        plan["投入"]["SQL"] = [grants(owner, load)[subset[0]]]
        plan["診断"] = "最小権限の切り分け。通常 run は不足解消まで保留"
    scope = {k: v for k, v in plan.items() if k != "所有者 DATA 上限と使用量"}
    stamp = fingerprint([state["instance"], cfg["aidp"], scope])
    if not approval:
        code = fingerprint([stamp, uuid.uuid4().hex])[:16]
        state["grant_plan"] = {"code": code, "stamp": stamp}
        save()
        return dict(plan, 承認コード=code)
    saved = state.get("grant_plan", {})
    require_approval(saved.get("code"), approval)
    if stamp != saved["stamp"]:
        raise ValueError("権限差分が変わりました。再承認が必要です")
    state.pop("grant_plan")
    save()
    install(c, cfg, state, save, plan)
    return inspect(c, cfg, state)


def publish(cfg, admin, owner, batch, snapshot, expected):
    import oracledb

    if not re.fullmatch("[0-9a-f]{32}", batch) or not re.fullmatch("[0-9a-f]{24}", snapshot):
        raise ValueError("バッチ識別子不正")
    # SQLcl は件数・一意数・合計のみ照合。ID ごとの値は別セッションで確認。
    query = f"""select 'ALH_CHECK_'||count(*)||'_'||count(distinct detail_id)||'_'||nvl(sum(metric_value),0) from {owner}.demo_stage
                where batch_id='{batch}' and kind='E'"""
    with oracledb.connect(user="ADMIN", password=admin, **oracle.connection(cfg)) as db:
        c = db.cursor()
        c.execute(f"select alert_id,metric_value from {owner}.demo_stage where batch_id=:b and kind='E'", b=batch)
        actual = c.fetchall()
        if len(actual) != len(expected) or dict(actual) != expected:
            raise ValueError("投入 ID・値が仕様と一致しません")
        output = oracle.sqlcl(oracle.login(cfg, "ADMIN", admin) + "set heading off\n" + query + ";")
        marker = f"ALH_CHECK_{len(expected)}_{len(expected)}_{sum(expected.values())}"
        if marker not in output.split():
            raise ValueError("SQLcl 独立照合失敗")
        try:
            c.callproc(owner + ".demo_publish", [batch, snapshot, len(expected), sum(expected.values())])
            db.commit()
        except Exception:
            db.rollback()
            raise
