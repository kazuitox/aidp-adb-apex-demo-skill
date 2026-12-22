"""実行端末専用の SINGLE Wallet。Spark への転送・共有はしない。"""
import io
import os
import re
import tempfile
import zipfile
from pathlib import Path

from . import passwords
from .spec import ROOT

FILES = ("single.zip", "ewallet.pem", "tnsnames.ora")


def directory(state):
    instance = state["instance"]
    if not re.fullmatch("[0-9a-f]{32}", instance):
        raise ValueError("Wallet のデモ識別子が不正です")
    root = Path.home() / ".local" / "share" / "aidp-demo-wallets"
    target = root / instance
    if (target.resolve() != target or ROOT in target.parents
            or any((p / ".git").exists() for p in (target, *target.parents))):
        raise ValueError("Wallet 保存先は Git 管理外の専用ディレクトリが必要です")
    return target


def verify(path, partial=False):
    if path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        raise ValueError("Wallet 保存先の所有者・権限が不正です")
    names = set()
    for f in path.iterdir():
        if (f.name not in FILES or f.is_symlink() or not f.is_file() or f.stat().st_nlink != 1
                or f.stat().st_uid != os.getuid() or f.stat().st_mode & 0o077):
            raise ValueError("Wallet 保存先に対象外のファイルがあります")
        names.add(f.name)
    if not partial and names != set(FILES):
        raise ValueError("Wallet が不足しています")


def prepare(client, adb, state, save):
    import oci

    dest = directory(state)
    alias = adb.db_name.lower() + "_low"
    if not re.fullmatch("[a-z0-9_]+", alias) or re.search(r'["\r\n]', str(dest)):
        raise ValueError("接続別名・保存先を確認してください")
    record = {"adb": adb.id, "alias": alias}
    if state.get("wallet", record) != record or (dest.exists() and not state.get("wallet")):
        raise ValueError("既存 Wallet を流用・上書きできません")
    password, = passwords.prepare(state, save, ("SINGLE_WALLET",))
    if not dest.exists():
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if dest.parent.stat().st_uid != os.getuid() or dest.parent.stat().st_mode & 0o077:
            raise ValueError("Wallet 親ディレクトリは所有者限定にしてください")
        state["wallet"] = record
        save()
        req = oci.database.models.GenerateAutonomousDatabaseWalletDetails(generate_type="SINGLE", password=password)
        with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
            content = client.generate_autonomous_database_wallet(adb.id, req).data.content
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                if z.testzip() or any(z.namelist().count(k) != 1 for k in FILES[1:]):
                    raise ValueError("SINGLE Wallet の整合性を確認できません")
                for name in FILES:
                    p = Path(temp) / name
                    p.touch(mode=0o600, exist_ok=False)
                    p.write_bytes(content if name == FILES[0] else z.read(name))
            check_alias(Path(temp), alias)
            os.rename(temp, dest)
    verify(dest)
    check_alias(dest, alias)
    return dict(dsn=alias, wallet_location=str(dest), config_dir=str(dest), wallet_password=password)


def check_alias(dest, alias):
    tns = (dest / "tnsnames.ora").read_text()
    entries = re.findall(r"(?ims)^\s*" + re.escape(alias) + r"\s*=\s*(.*?)(?=^\w+\s*=|\Z)", tns)
    if len(entries) != 1:
        raise ValueError("対象 DB の LOW 別名がありません")
    text = re.sub(r"\s+", "", entries[0]).lower()
    if not all(x in text for x in ("(protocol=tcps)", "(port=1522)", "(ssl_server_dn_match=yes)")):
        raise ValueError("LOW の TCPS / 1522・サーバー認証を確認できません")


def remove(state):
    if state.get("wallet"):
        path = directory(state)
        if path.exists():
            verify(path, partial=True)
            for name in FILES:
                (path / name).unlink(missing_ok=True)
            path.rmdir()
