"""匿名化した観測値を判定する。通信、資格情報取得、権限変更は行わない。"""

from datetime import date
from graphlib import TopologicalSorter
from math import isfinite
import re
from statistics import mean, median


def require(condition, message):
    if not condition:
        raise ValueError(message)


def diagnose(routes, observations):
    """接続ごとの論理IDだけを報告する。生のエラーやヘッダーは返さない。"""
    rows = []
    for key, route in routes.items():
        require(re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", key) and
                all(route.get(k) for k in ("actor", "target", "method", "auth", "grant", "store", "check")),
                "接続定義不足")
        code = observations.get(key)
        result = "未確認"
        if type(code) is int and 100 <= code <= 599:
            result = "成功" if 200 <= code < 300 else "失敗"
        elif code == "network":
            result = "通信障害"
        else:
            code = None
        rows.append(dict(id=key, status=result, http=code))
    return rows


def layers(roles, selected):
    graph = {}
    for key, role in roles.items():
        require(all(role.get(k) for k in ("purpose", "source", "when", "permission", "failure", "output"))
                and type(role.get("required")) is bool and role["limit"] > 0, "担当定義不足")
        graph[key] = set(role["needs"])
    require(set(selected) <= roles.keys() and all(d <= roles.keys() for d in graph.values()), "担当未定義")
    sorter = TopologicalSorter(graph)
    sorter.prepare()
    needed = set(selected)
    for _ in graph:
        needed.update(*(graph[k] for k in list(needed)))
    batches = []
    while sorter.is_active():
        ready = sorter.get_ready()
        batch = sorted(needed.intersection(ready))
        if batch:
            batches.append(batch)
        sorter.done(*ready)
    return batches


def contains(text, value):
    # 数字の一部だけが一致する場合は根拠にしない。
    return bool(re.search(r"(?<![\d.])" + re.escape(str(value)) + r"(?![\d.])", text))


def events(obj, request):
    if isinstance(obj, list):
        for child in obj:
            yield from events(child, request)
    elif isinstance(obj, dict) and obj.get("request", request) == request:
        yield obj
        for name in ("outputs", "output", "traces", "trace", "tools", "tool_calls", "events"):
            yield from events(obj.get(name), request)


def tool_status(reply, request, tool, expected):
    if reply.get("http") != 200:
        return "通信障害"
    if reply.get("request") != request:
        return "要求不一致"
    matches = [item for item in events(reply, request) if item.get("tool_name") == tool]
    if not matches:
        return "証跡なし"
    if any(x.get("error") or x.get("status") in ("FAILED", "ERROR") for x in matches):
        return "SQL失敗"
    successes = [x for x in matches if x.get("status") == "SUCCEEDED"]
    if not successes or len(successes) != len(matches):
        return "実行未確認"
    values = [x["value"] for x in successes if x.get("value") not in (None, "")]
    if len(values) != len(successes):
        return "取得値未確認"
    if any(v != expected for v in values):
        return "取得値不一致"
    if not reply.get("answer", "").strip():
        return "空回答"
    return "成功" if contains(reply["answer"], expected) else "回答未反映"


def investigate(roles, step, replies):
    """同じ段で並行できる担当をまとめ、到着順に依存せず確定可否を決める。"""
    batches = layers(roles, step.get("roles", []))
    required = {key for batch in batches for key in batch if roles[key]["required"]}
    for batch in reversed(batches):
        for key in batch:
            if key in required:
                required.update(roles[key]["needs"])
    states, facts, times = {}, {}, {}
    for batch in batches:
        for key in batch:
            role = roles[key]
            rows = [r for r in replies if r.get("role") == key and r.get("request") == step["id"]]
            status = "欠落"
            if any(states[k] != "成功" for k in role["needs"]):
                status = "依存先未完了"
            elif rows:
                r = rows[0]
                if any(other != r for other in rows):
                    status = "矛盾"
                elif not 0 <= r["seconds"] <= role["limit"]:
                    status = "期限超過"
                elif not r.get("facts") or not set(role.get("fields", [])) <= r["facts"].keys():
                    status = "根拠なし"
                elif any(k in facts and facts[k] != v for k, v in r["facts"].items()):
                    status = "矛盾"
                else:
                    facts.update(r["facts"])
                    times[key] = r["seconds"]
                    status = "成功"
            states[key] = status
    return dict(ready=all(states[k] == "成功" for k in required) and "矛盾" not in states.values(),
                states=states, facts=facts, seconds=times, batches=batches)


def citation(scope, documents, ref):
    doc = documents.get(str(ref["number"]))
    if not doc or doc["case"] != scope["case"] or doc["version"] != scope["version"] or (
            scope["role"] not in doc["readers"] or date.fromisoformat(doc["date"]) > date.fromisoformat(scope["as_of"])):
        return "引用不可"
    if doc.get("evidence") != ref.get("evidence"):
        return "出典不一致"
    if not ref["quote"] or ref["quote"] not in doc["text"] or (
            "amount" in ref and not contains(ref["quote"], ref["amount"])):
        return "原文不一致"
    return "意味は要確認"


def stats(rows, target):
    require(target > 0, "目標時間")
    times = [r["seconds"] for r in rows if r.get("seconds") is not None]
    require(all(isfinite(t) and t >= 0 for t in times), "経過時間")
    return dict(count=len(rows), measured=len(times), mean=mean(times) if times else None,
                median=median(times) if times else None, maximum=max(times, default=None),
                within=sum(r["ok"] and r.get("seconds") is not None and r["seconds"] <= target
                           for r in rows) / len(rows) if rows else None,
                failed=sum(not r["ok"] for r in rows) / len(rows) if rows else None)


def check_release(old, new):
    require(old["app"] == new["expected_app"] and old["version"] == new["expected_version"],
            "改修対象不一致")
    fields = ("app", "alias", "job", "queue", "records")
    def names(item):
        return [str(item[k]).strip().casefold() for k in fields]
    a, b = names(old), names(new)
    shared = {x.strip().casefold() for x in old["shared"]}
    require(all(b) and len(set(b)) == len(b) and not (set(a) | shared).intersection(b), "旧版・共用名と衝突")
    return dict(dedicated=[new[k] for k in fields], retained=old["shared"])
