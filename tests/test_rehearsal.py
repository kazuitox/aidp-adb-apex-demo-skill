import unittest
from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path

from pipeline.agent import check_invocation
from pipeline.decision import Decisions, transition
from scenarios.trial import estimate
from pipeline.evidence import check_release, diagnose, layers, stats
from pipeline.rehearsal import replay, validate
from pipeline.spec import ROOT, read
from pipeline.slides import materials


class Story(unittest.TestCase):
    def setUp(self):
        root = ROOT / "examples/rehearsal"
        self.plan, self.data = read(root / "plan.json"), read(root / "mock.json")
        self.obs = self.data["responses"]

    def run_story(self, ok=False):
        report = replay(self.plan, self.data)
        self.assertEqual(report["ok"], ok, report)
        self.assertEqual(report["saved"], int(ok))
        return report

    def test_mixed_routes(self):
        for get, post in [(404, 200), (200, 404)]:
            rows = diagnose(self.plan["routes"], dict(platform=200, workspace=get, chat=post,
                                                      generation=200, tool=Exception("private")))
            self.assertNotIn("private", str(rows))
            values = {r["id"]: r["status"] for r in rows}
            self.assertEqual(values["tool"], "未確認")
            self.assertEqual(values["generation"], "成功")
            self.assertEqual(values["chat"], "成功" if post == 200 else "失敗")
            self.assertNotEqual(values["chat"], values["workspace"])
        self.data["http"]["chat"] = 404
        self.run_story()

    def test_worker(self):
        self.plan["worker"] = True
        self.assertIn("PC常駐が必要", self.run_story(True)["execution"])

    def test_graph(self):
        roles = self.plan["roles"]
        self.assertEqual(layers(roles, ["cost"]), [["cost"]])
        roles["cost"]["needs"] = ["funds"]
        self.assertEqual(layers(roles, ["cost"]), [["funds"], ["cost"]])
        for dependency in ["cost", "absent"]:
            roles["funds"]["needs"] = [dependency]
            with self.assertRaises(ValueError):
                validate(self.plan)
        del roles["cost"]
        with self.assertRaises(ValueError):
            validate(self.plan)

    def test_tool(self):
        step = self.plan["steps"][0]
        response = self.obs["find"]["attempts"][0]
        for patch, expected in [({"tool_name":"other"}, "証跡なし"), ({"request":"old"}, "証跡なし"),
                                ({"error":True}, "SQL失敗"), ({"status":"FAILED"}, "SQL失敗"),
                                ({"value":None}, "取得値未確認"), ({"value":"other"}, "取得値不一致")]:
            r = deepcopy(response)
            r["outputs"][1]["trace"][0].update(patch)
            self.assertEqual(check_invocation(step, [r])[0], expected)
        for patch, status in [(dict(outputs=[]), "証跡なし"), (dict(answer=" "), "空回答"),
                              (dict(answer="別の回答"), "回答未反映")]:
            self.assertEqual(check_invocation(step, [dict(response, **patch)])[0], status)
        self.assertEqual(check_invocation(step, [{}, response]), ("成功", 2))
        self.assertEqual(check_invocation(step, [{}, {}, response]), ("通信障害", 2))
        self.assertEqual(check_invocation(dict(step, read_only=False), [{}, response]), ("通信障害", 1))
        response["outputs"] = []
        self.run_story()

    def test_join(self):
        rows = self.obs["propose"]["results"]
        self.run_story(True)
        rows.reverse()
        rows.append(deepcopy(rows[0]))
        self.run_story(True)
        rows[1]["seconds"] = 100
        self.run_story()
        rows[1]["seconds"] = 10
        rows[1]["facts"]["shortage"] = "別の値"
        self.run_story()
        rows.pop(1)
        self.run_story()
        self.plan["steps"][-2]["fact_checks"].pop("shortage")
        self.plan["roles"]["funds"]["required"] = False
        self.assertEqual(self.run_story(True)["steps"][-2]["roles"]["funds"], "欠落")
        rows[1]["seconds"] = 8
        self.run_story()

    def test_finance(self):
        inputs = self.plan["inputs"]
        first, second = [estimate(dict(inputs, payment=t)) for t in ("2030-03-15", "2030-03-09")]
        self.assertEqual((first.pop("shortage"), second.pop("shortage")), (30, 0))
        self.assertEqual(first, second)
        self.assertEqual((first["remaining"], first["test_gap"], first["delay"], first["reserved"]),
                         (3, 10, None, True))

    def test_rag(self):
        obs = self.obs["compare"]
        doc = self.plan["documents"]["1"]
        for patch in [dict(date="2031-01-01"), dict(readers=[]), dict(version=2), dict(case="other")]:
            self.plan["documents"]["1"] = dict(doc, **patch)
            self.run_story()
        self.plan["documents"]["1"] = doc
        obs["rerank"] = "failed"
        self.run_story()
        obs["rerank"] = "fallback"
        self.run_story()
        self.plan["fallback"] = "検索順"
        self.run_story(True)
        obs["citations"][0]["amount"] = 100
        self.run_story()
        obs["citations"] = [dict(number=2, quote="前払い")]
        self.run_story()

    def test_state(self):
        db = Decisions({}, "2030-03-01", [])
        who = ("user", "session")
        state = db.current(who)
        for change in [dict(op="set",area="criteria",values=dict(days=30)),
                       dict(op="set",area="counter",values=dict(prepaid=True)),
                       dict(op="compare"), dict(op="inherit")]:
            state = transition(state, change)
        db.accept(who, state)
        with self.assertRaises(ValueError):
            transition(state, dict(op="unclear"))
        self.assertEqual(db.current(who)["criteria"], dict(days=30))
        self.assertNotIn("amount", state["counter"])
        self.assertEqual(transition(state, dict(op="clear",area="criteria",key="days"))["criteria"], {})
        for identity in [("other","session"), ("user","new")]:
            self.assertEqual(db.current(identity), transition(state, dict(op="reset")))
        db.db.close()

    def test_sources_and_fixed_answers(self):
        self.data["variants"] = dict.fromkeys(self.plan["variants"], "要交渉")
        self.run_story()
        self.plan["available"].pop()
        with self.assertRaises(ValueError):
            validate(self.plan)

    def test_continuous(self):
        report = self.run_story(True)
        self.assertEqual(len(report["steps"]), 9)
        self.obs["check"]["answer"] = "13カ月"
        self.assertFalse(self.run_story()["steps"][1]["ok"])
        self.obs["check"]["answer"] = "3カ月"
        self.obs["save"]["approved"] = False
        self.run_story()
        self.obs["save"]["approved"] = True
        self.data["actor"] = "reader"
        self.run_story()

    def test_approval(self):
        p = self.obs["propose"]["proposal"]
        db = Decisions({}, "2030-03-01", ["u"])
        user = ("u","s")
        def accept(status):
            return db.accept(user, db.current(user), dict(p, status=status, display=1))
        held = accept("hold")
        with self.assertRaises(ValueError):
            db.confirm(user, held, True, "2030-03-01T12:00:00+09:00")
        old, item = accept("proposed"), accept("proposed")
        for target, flag in [(old, True), (item, 1), (item, False)]:
            with self.assertRaises(ValueError):
                db.confirm(user, target, flag, "2030-03-01T12:00:00+09:00")
        self.assertEqual(db.db.execute("select count(*) from decisions").fetchone()[0], 0)
        record = db.confirm(user, item, True, "2030-03-01T12:00:00+09:00")
        self.assertEqual(record, db.confirm(user, item, True, "2030-03-01T12:01:00+09:00"))
        self.assertEqual(record["proposal"]["evidence"], p["evidence"])
        self.assertIsNone(db.recall(("v","s"), item["id"]))
        self.assertEqual(db.db.execute("select count(*) from decisions").fetchone()[0], 1)
        db.db.close()

    def test_wrong_approval_and_consistent_lie(self):
        original = self.obs["save"]
        for key in ("request", "actor", "session", "proposal_id"):
            self.obs["save"] = dict(original, **{key: "another"})
            self.run_story()
        self.obs["save"] = original
        result = self.obs["propose"]
        result["results"][0]["facts"]["shortage"] = "不足30"
        result["answer"] = result["proposal"]["reason"] = result["answer"].replace("不足0", "不足30")
        self.run_story()

    def test_unexpected(self):
        self.obs["extra"] = {}
        self.assertEqual(self.run_story()["unexpected"], 1)

    def test_timing(self):
        self.obs["find"] = {}
        report = self.run_story()
        self.assertEqual(report["performance"]["ai"]["count"], 8)
        self.assertEqual(report["performance"]["ai"]["measured"], 7)
        self.assertEqual(report["performance"]["ai"]["failed"], 1/8)
        self.assertEqual(stats([], 5)["mean"], None)
        self.assertEqual(report["performance"]["db"]["mean"], .4)

    def test_release(self):
        old = dict(app=1, alias="home", version="a", job="j", queue="q", records="r", shared=["Gold"])
        new = dict(app=2, alias="new", expected_app=1, expected_version="a", job="j2", queue="q2", records="r2")
        self.assertNotIn("Gold", check_release(old, new)["dedicated"])
        for patch in [dict(expected_app=3), dict(job="J"), dict(records="gold"), dict(queue="r")]:
            with self.assertRaises(ValueError):
                check_release(old, dict(new, **patch))

    def test_materials(self):
        from html.parser import HTMLParser
        links, ids = [], []
        class Parser(HTMLParser):
            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if "id" in a:
                    ids.append(a["id"])
                if a.get("href","").startswith("#"):
                    links.append(a["href"][1:])
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "preview"
            materials(dest, self.plan, self.run_story(True), ["guide","business","engineering","report","history"])
            html = (dest / "index.html").read_text()
            Parser().feed(html)
            self.assertTrue(links and set(links) <= set(ids))
            self.assertEqual(html.count("<button "), len(self.plan["steps"]))
            self.assertIn(self.plan["version"], html)

    def test_single_and_read_only(self):
        self.plan["steps"].pop()
        self.obs.pop("save")
        report = replay(self.plan, self.data)
        self.assertTrue(report["ok"])
        self.assertEqual(report["saved"], 0)
        self.plan["steps"] = self.plan["steps"][:1]
        self.data["responses"] = {"find": self.obs["find"]}
        self.assertTrue(replay(self.plan, self.data)["ok"])
        self.obs["find"]["session"] = "other"
        self.run_story()

    def test_redacted_observations(self):
        self.data["http"]["chat"] = {"Authorization": "private"}
        self.obs["find"]["attempts"][0]["outputs"][1]["trace"][0]["error"] = "private"
        self.assertNotIn("private", str(self.run_story()))

    def test_missing_source_version(self):
        self.obs["compare"]["citations"][0]["evidence"] = "商談記録@0"
        self.run_story()

    def test_partial_and_failed_transition(self):
        self.obs["change"]["answer"] = ""
        result = self.run_story()
        self.assertIn("条件不一致", result["steps"][5]["reasons"])
        self.assertNotIn("保存", str(result["steps"][4]))

    def test_expiry(self):
        state = transition(dict(original={"price":1}, start="2030-02-20"), dict(op="reset"))
        offer = transition(state, dict(op="set", area="offer", values={"price":2}))
        offer = transition(offer, dict(op="change", area="offer", values={"price":3}))
        changed = transition(offer, dict(op="date", value="2030-03-02"))
        self.assertEqual(changed["as_of"], "2030-03-02")
        self.assertEqual(changed["original"], state["original"])
        self.assertEqual(changed["offer"]["price"], 3)
