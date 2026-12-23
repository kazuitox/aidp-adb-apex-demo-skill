"""匿名の案件仕様と模擬観測値で実演を再生する。"""

from .agent import check_invocation
from .decision import Decisions, transition
from .evidence import check_release, citation, contains, diagnose, investigate, layers, require, stats


def validate(plan):
    steps = plan["steps"]
    require(steps and len({s["id"] for s in steps}) == len(steps), "手順ID重複")
    require(all(plan["design"].get(k) for k in ("goal", "finding", "sources", "relations", "counterexample",
                                              "evidence", "screen", "fixed", "choice")), "設計不足")
    require(set(plan["design"]["sources"]) <= set(plan["available"]), "必要原本不足")
    if "variants" in plan:
        require(len(set(plan["variants"].values())) > 1, "反例に異なる期待値が必要")
    for i, step in enumerate(steps):
        if step.get("save"):
            require(i and steps[i-1].get("propose") and i == len(steps)-1, "保存は提案の直後")
        require(step["question"] and step["expect"], "質問と期待値が必要")
        layers(plan.get("roles", {}), step.get("roles", []))
        if "tool" in step:
            require(step["tool"] and step.get("value") not in (None, ""), "Tool期待値不足")
    if "release" in plan:
        check_release(plan["release"]["old"], plan["release"]["new"])
    diagnose(plan.get("routes", {}), {})


def variants(cases, results):
    return bool(cases) and all(results.get(k) == v for k, v in cases.items())


def assess(plan, step, obs, state):
    answer = obs.get("answer", "")
    reasons = []
    detail = {}
    if obs.get("request") != step["id"] or not answer.strip() or obs.get("error"):
        reasons.append("未応答または要求不一致")
    if not all(contains(answer, term) for term in step["expect"]):
        reasons.append("業務期待値不一致")
    if not all(field in state[k] and state[k][field] == value for k, fields in step.get("state", {}).items()
               for field, value in fields.items()):
        reasons.append("条件不一致")
    if "tool" in step:
        attempts = obs.get("attempts", [])
        status, count = check_invocation(step, attempts)
        detail.update(tool=status, attempts=count)
        if status != "成功" or not contains(answer, step["value"]):
            reasons.append("Toolまたは最終回答不一致")
    group = investigate(plan.get("roles", {}), step, obs.get("results", []))
    detail.update(roles=group["states"], batches=group["batches"], role_seconds=group["seconds"])
    if not group["ready"] or any(not contains(answer, v) for v in group["facts"].values()):
        reasons.append("調査未完了または回答未反映")
    if step.get("rag"):
        scope = dict(plan["scope"], as_of=state["as_of"])
        refs = obs.get("citations", [])
        detail["rerank"] = obs.get("rerank") if obs.get("rerank") in ("ok", "fallback") else "failed"
        checks = [citation(scope, plan["documents"], r) for r in refs]
        detail["citations"] = checks
        if (not refs or any(c != "意味は要確認" for c in checks)
                or any(r.get("evidence") not in plan["design"]["evidence"] for r in refs)
                or detail["rerank"] == "failed" or
                (detail["rerank"] == "fallback" and not plan.get("fallback"))):
            reasons.append("検索根拠不足")
    if "calculate" in step or "fact_checks" in step:
        from scenarios.trial import estimate

        require(plan.get("calculator") == "trial", "案件用の試算方式を確認")
        inputs = dict(plan["inputs"], **state["current"])
        computed = estimate(inputs)
        for key, pattern in step.get("fact_checks", {}).items():
            expected = pattern.replace("{}", str(computed[key]))
            if group["facts"].get(key) != expected or not contains(answer, expected):
                reasons.append("担当と試算の不一致")
        for key in step.get("calculate", {}):
            label = plan["formats"][key].replace("{}", str(computed[key]))
            if computed[key] != step["calculate"][key] or not contains(answer, label):
                reasons.append("計算不一致")
    return reasons, detail


def replay(plan, data):
    validate(plan)
    db = Decisions(plan.get("original", {}), plan["as_of"], plan.get("writers", []))
    identity = (data["actor"], data["session"])
    rows, item = [], None
    routes = diagnose(plan.get("routes", {}), data.get("http", {}))
    connected = all(r["status"] == "成功" for r in routes if plan["routes"][r["id"]].get("required"))
    varied = variants(plan["variants"], data.get("variants", {})) if "variants" in plan else None
    unknown = set(data["responses"]) - {s["id"] for s in plan["steps"]}
    ready = connected and varied is not False and not unknown
    for step in plan["steps"]:
        obs = data["responses"].get(step["id"], {})
        state = db.current(identity)
        kind = "db" if step.get("save") else "ai"
        detail, reasons = {}, []
        if (obs.get("actor", identity[0]), obs.get("session", identity[1])) != identity:
            reasons.append("利用者またはセッション不一致")
        elif kind == "db":
            try:
                require(ready and item and obs.get("request") == step["id"] and
                        obs.get("proposal_id") == item["proposal"]["id"] and
                        obs.get("actor") == identity[0] and obs.get("session") == identity[1],
                        "前提未達")
                require(all(contains(item["proposal"]["reason"], x) for x in step["expect"]), "保存前の照合不一致")
                found = db.confirm(identity, item, obs.get("approved"), obs.get("at"))
                require(found == db.recall(identity, found["id"]) and
                        all(contains(found["proposal"]["reason"], x) for x in step["expect"]), "不一致")
            except ValueError:
                reasons.append("保存・照合未完了")
        else:
            try:
                candidate = transition(state, step.get("change", {}))
                reasons, detail = assess(plan, step, obs, candidate)
                proposal = obs.get("proposal") if step.get("propose") else None
                if step.get("propose"):
                    require(proposal and proposal.get("id") and proposal["reason"] == obs["answer"] and
                            proposal["version"] == plan["version"] and
                            proposal["conditions"] == candidate and
                            set(proposal["evidence"]) == set(plan["design"]["evidence"]), "提案不一致")
                if not reasons:
                    item = db.accept(identity, candidate, proposal)
            except ValueError:
                reasons.append("条件・提案を再確認")
        ready = ready and not reasons
        parts = {k: v for k, v in obs.get("parts", {}).items()
                 if k in ("db", "tool", "search", "rerank", "wait", "llm", "retry")
                 and type(v) in (int, float) and v >= 0}
        rows.append(dict(id=step["id"], kind=kind, seconds=obs.get("seconds"), parts=parts,
                         ok=not reasons, reasons=reasons, **detail))
    count = db.db.execute("select count(*) from decisions").fetchone()[0]
    db.db.close()
    performance = {k: stats([r for r in rows if r["kind"] == k], plan["target"]) for k in ("ai", "db")}
    return dict(mode="模擬", ok=ready, unexpected=len(unknown), routes=routes, steps=rows, variants=varied, saved=count,
                execution="PC常駐が必要" if plan.get("worker") else
                          "PC常駐なしの設計・停止試験未確認" if plan.get("worker") is False else "未確認",
                performance=performance, version=plan["version"])


def run(args):
    from .spec import read
    from .slides import materials

    try:
        plan = read(args.spec)
        report = replay(plan, read(args.mock))
        if args.output:
            materials(args.output, plan, report, args.include)
        return report
    except (OSError, KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
        # 入力値、接続エラー、ファイル内容を例外に転記しない。
        raise SystemExit("模擬試験の仕様、観測値または出力先を確認してください") from None
