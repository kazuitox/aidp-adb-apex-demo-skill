import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pipeline import agent
from pipeline.environment import Unconfirmed, alloy_ready
from pipeline.workbench import APIError


class Workbench:
    ws = "/workspaces/ws"

    def __init__(self):
        self.live = {}
        self.calls = []
        self.valid = True
        self.ready = True

    def items(self, path):
        return [v for k, v in self.live.items() if k.rsplit("/", 1)[0] == path]

    def select(self, path, field, name):
        return next((x for x in self.items(path) if x[field] == name), None)

    def api(self, method, path, body=None, headers=None):
        self.calls.append((method, path, body, headers))
        if method == "POST":
            if path.endswith("/actions/validate"):
                assert body is None
                return {"isValidAgent": self.valid}
            assert headers["opc-retry-token"]
            if path.endswith("/actions/deploy"):
                path = path.rsplit("/actions", 1)[0]
                item = dict(body, key="d", endpointUrl="https://example.org",
                            lifecycleState="ACTIVE" if self.ready else "CREATING")
            elif path.endswith("/clusters"):
                item = dict(body, key="c", state="ACTIVE")
            else:
                assert body["computeKey"] == "c" and body["type"] == "CANVAS"
                item = dict(body, key="a")
            self.live[path + "/" + item["key"]] = item
            return item
        if path not in self.live:
            raise APIError(method, path, SimpleNamespace(status_code=404, headers={}))
        if method == "DELETE":
            return self.live.pop(path)
        return self.live[path]


class Canvas(unittest.TestCase):
    def setUp(self):
        self.wb = Workbench()
        self.state = {"workspace": "ws"}
        self.cfg = {"demo_id": "demo", "agent": {"pathInfo": "/demo", "shape": "shape",
                                                  "model": "model", "destination": "region"}}
        self.diagram = {
            "nodes": {"s": {"key": "s", "type": "START_NODE"}, "a": {"key": "a", "type": "AGENT"}},
            "edges": {"e": {"key": "e", "srcNodeId": "s", "srcNodeOutput": "out",
                            "destNodeId": "a", "destNodeInput": "in"}},
        }
        self.spec = {"template": "renewal", "design": {"ai": {"canvas": self.diagram}}}

    def run_agent(self):
        return agent.deploy(self.wb, self.state, lambda: None, agent.settings(self.cfg, self.spec), self.diagram)

    def test_validation_and_resume(self):
        self.wb.valid = False
        with self.assertRaises(ValueError):
            self.run_agent()
        self.assertNotIn("deployment", self.state["agent"])
        self.wb.valid = True
        self.wb.ready = False
        with patch("pipeline.resource_manager.time.sleep", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.run_agent()
        self.wb.live["/workspaces/ws/agents/a/deployments/d"]["lifecycleState"] = "ACTIVE"
        self.assertEqual(self.run_agent()["state"], "ACTIVE")
        self.assertEqual(self.run_agent()["deploymentKey"], "d")
        self.assertEqual(len([c for c in self.wb.calls if c[3]]), 3)

    def test_cleanup(self):
        self.run_agent()
        record = self.state["agent"]
        foreign = "/workspaces/ws/agents/a/deployments/other"
        self.wb.live[foreign] = {"key": "other"}
        with self.assertRaises(ValueError):
            agent.remove(self.wb, record)
        del self.wb.live[foreign]
        agent.remove(self.wb, record)
        agent.remove(self.wb, record)
        self.assertFalse(self.wb.live)
        self.assertEqual([c[1].split("/")[-1] for c in self.wb.calls if c[0] == "DELETE"], ["d", "a", "c"])

    def test_foreign_compute_and_edited_canvas(self):
        self.run_agent()
        path = "/workspaces/ws/clusters/other"
        self.wb.live[path] = {"key": "other", "type": "AI_COMPUTE"}
        with self.assertRaisesRegex(ValueError, "AI Compute"):
            agent.remove(self.wb, self.state["agent"])
        del self.wb.live[path]
        self.wb.live["/workspaces/ws/agents/a"]["diagram"] = {}
        with self.assertRaisesRegex(ValueError, "CANVAS"):
            agent.remove(self.wb, self.state["agent"])
        self.assertFalse(any(c[0] == "DELETE" for c in self.wb.calls))

    def test_retry_token(self):
        with patch.object(self.wb, "api", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.run_agent()
        token = self.state["agent"]["pending"]["token"]
        self.run_agent()
        self.assertEqual(self.wb.calls[0][3]["opc-retry-token"], token)

    def test_invalid_configuration(self):
        self.assertIsNone(agent.settings({}, {}))
        with self.assertRaises(Unconfirmed):
            alloy_ready({}, "AI Agent")
        with self.assertRaises(ValueError):
            agent.settings({}, self.spec)
        self.diagram["edges"]["e"]["srcNodeId"] = "missing"
        with self.assertRaises(ValueError):
            self.run_agent()
        self.assertFalse(self.wb.calls)
