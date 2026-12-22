"""デモ専用の DB・APEX アカウントを OS の資格情報ストアで管理する。"""
import re
import secrets
import string

ACCOUNTS = ("AIDP_DEMO", "DEMO_VIEWER")
WARNING = (
    "ADB の ADMIN パスワードは Terraform が自動生成し、Resource Manager の Terraform State に保存されます。"
    "スタックや過去のジョブの State を取得できる人は値を読み取れます。接続条件を満たせば DB 管理者として操作できます。"
    "State の読取権限を構築担当者に限定し、State を共有しないでください。"
    "AIDP_DEMO と DEMO_VIEWER は実行 PC の OS 資格情報ストアに保存し、デモ削除時に消去します。"
)


def warning(method):
    if method == "existing":
        return ("既存 DB の ADMIN は端末の OS 資格情報から SDK と接続検証に使い、Terraform State に保存しません。"
                "新規 DB 方式では ADMIN が State に保存され、取得者が読めます。State を共有しないでください。")
    return WARNING


def backend():
    import keyring

    store = keyring.get_keyring()
    if type(store).__module__ not in (
        "keyring.backends.macOS", "keyring.backends.Windows", "keyring.backends.SecretService"
    ):
        raise RuntimeError("OS の資格情報ストアを確認してください。平文ファイルへの保存はできません")
    return store


def service(state):
    return "aidp-demo-" + state["instance"]


def generate():
    groups = (string.ascii_uppercase, string.ascii_lowercase, string.digits, "_#!")
    while True:
        value = "".join(secrets.choice("".join(groups)) for _ in range(28))
        if all(any(c in group for c in value) for group in groups) and "admin" not in value.lower():
            return value


def prepare(state, save, requested=ACCOUNTS):
    store = backend()
    name = service(state)
    accounts = state.setdefault("local_accounts", [])
    values = []
    for account in requested:
        value = store.get_password(name, account)
        if account not in accounts and state.get("pending_account") != account:
            if value is not None:
                raise ValueError("未登録の同名資格情報があります。上書きしません")
            state["pending_account"] = account
            save()
        if state.get("pending_account") == account:
            if value is None:
                value = generate()
                store.set_password(name, account, value)
                if store.get_password(name, account) != value:
                    raise RuntimeError("OS 資格情報ストアへの保存を確認できません")
            accounts.append(account)
            state.pop("pending_account")
            save()
        if not value or not re.fullmatch(r"[a-zA-Z0-9_#!]{28}", value):
            raise ValueError("保存済みの資格情報を取得できません。作成した PC と OS ユーザーを確認してください")
        values.append(value)
    return values


def targets(state):
    names = list(state.get("local_accounts", []))
    if state.get("pending_account"):
        names.append(state["pending_account"])
    if any(name not in (*ACCOUNTS, "SINGLE_WALLET", "CATALOG_LOAD", "CATALOG_READER") for name in names):
        raise ValueError("対象外の資格情報が含まれています")
    return {"サービス": service(state), "アカウント": names} if names else None


def remove(state):
    target = targets(state)
    if target:
        store = backend()
        for account in target["アカウント"]:
            name = service(state)
            if store.get_password(name, account) is not None:
                store.delete_password(name, account)
                if store.get_password(name, account) is not None:
                    raise RuntimeError("OS 資格情報ストアからの削除を確認できません")
