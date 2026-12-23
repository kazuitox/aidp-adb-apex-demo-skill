"""連続試験の状態と承認境界。実環境の保存先には接続しない。"""

from copy import deepcopy
from datetime import date, datetime
import json
import sqlite3
from uuid import uuid4

from .evidence import require


def transition(previous, change):
    state = deepcopy(previous)
    op = change.get("op", "inherit")
    if op == "reset":
        return dict(original=deepcopy(previous["original"]), offer={}, counter={}, criteria={},
                    current=deepcopy(previous["original"]), as_of=previous["start"], start=previous["start"])
    if op in ("inherit", "compare"):
        return state
    if op == "date":
        state["as_of"] = date.fromisoformat(change["value"]).isoformat()
        return state
    area = change.get("area")
    require(area in ("offer", "counter", "criteria", "current"), "変更対象を確認")
    if op == "clear":
        state[area].pop(change["key"])
    else:
        require(op in ("set", "change") and change.get("values"), "変更内容を確認")
        if op == "change":
            require(change["values"].keys() <= state[area].keys(), "変更前の条件を確認")
        state[area].update(deepcopy(change["values"]))
    return state


class Decisions:
    """利用者・セッションは認証済みの呼出側から与える。試験終了時に破棄するメモリDB。"""

    def __init__(self, original, start, writers):
        self.initial = transition(dict(original=original, start=start), {"op": "reset"})
        self.writers = set(writers)
        self.sessions = {}
        self.db = sqlite3.connect(":memory:")
        self.db.execute("create table decisions(id text primary key, actor text, session text, body text)")

    def current(self, identity):
        return deepcopy(self.sessions.get(identity, (self.initial, None))[0])

    def accept(self, identity, state, proposal=None):
        require(all(identity) and len(identity) == 2, "利用者とセッションが必要")
        item = None
        if proposal:
            require(all(proposal.get(k) for k in ("reason", "evidence", "version", "conditions")), "提案の根拠不足")
            item = dict(id=uuid4().hex, proposal=deepcopy(proposal), state=deepcopy(state))
        self.sessions[identity] = (deepcopy(state), item)
        return deepcopy(item)

    def recall(self, identity, key):
        row = self.db.execute("select body from decisions where id=? and actor=? and session=?",
                              (key, *identity)).fetchone()
        return json.loads(row[0]) if row else None

    def confirm(self, identity, item, approved, at):
        require(identity[0] in self.writers and approved is True, "明示承認または権限なし")
        require(item and self.sessions.get(identity, (None, None))[1] == item and
                item["proposal"].get("status") == "proposed" and at, "失効または保留")
        require(datetime.fromisoformat(at).tzinfo is not None, "判断日時の時刻帯が必要")
        body = dict(item, actor=identity[0], at=at, approved=True)
        with self.db:
            self.db.execute("insert into decisions values(?,?,?,?) on conflict(id) do nothing",
                            (item["id"], *identity, json.dumps(body, ensure_ascii=False)))
        found = self.recall(identity, item["id"])
        require(found and all(found[k] == v for k, v in item.items()), "再照会不一致")
        return found
