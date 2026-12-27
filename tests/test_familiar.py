import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import httpx
from openai import OpenAI

from familiar import demo
from familiar.agent import run
from familiar.browser import open_browser
from familiar.memory import Graph
from familiar.planner import Decision, SolPlanner


class BrowserTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "memory.sqlite3"

    def visit(self, changed=False, start="/", goal=demo.GOAL, expect=demo.EXPECT, planner=None):
        with closing(Graph(self.db)) as graph, open_browser(
            demo.SITE + start, fixture=demo.storefront(changed)
        ) as browser:
            return run(browser, graph, planner or demo.DemoPlanner(), goal, expect, log=lambda _: None)

    def test_remember_detect_change_and_repair_across_sessions(self):
        cold = self.visit()
        warm = self.visit()
        drift = self.visit(changed=True)
        repaired = self.visit(changed=True)
        self.assertTrue(all(r.success for r in [cold, warm, drift, repaired]))
        self.assertEqual((cold.planner_calls, warm.planner_calls, warm.replayed), (3, 0, 3))
        self.assertEqual((drift.mismatches, drift.planner_calls), (1, 2))
        self.assertEqual((repaired.planner_calls, repaired.replayed), (0, 4))
        with closing(Graph(self.db)) as graph:
            self.assertTrue(any("observe only, seen 2, failed 1" in row for row in graph.describe()))

    def test_plan_using_two_independent_visits(self):
        self.visit(goal="Get help", expect="Browse by topic")
        self.visit(start="/help", goal="Open orders", expect="Manage an existing order")

        class RoutePlanner:
            def decide(self, observation):
                route = next(r for r in observation["routes"] if r["destination"] == "Orders")
                return Decision(kind="route", target=route["id"], value="", evidence=""), 10, 5

        result = self.visit(goal="Locate an existing order", expect="Manage an existing order",
                            planner=RoutePlanner())
        self.assertTrue(result.success)
        self.assertEqual((result.planner_calls, result.replayed), (1, 2))
        self.assertEqual((result.input_tokens, result.output_tokens), (10, 5))

    def test_live_answer_requires_current_evidence(self):
        class AnswerPlanner:
            def decide(self, observation):
                evidence = "missing quote" if not observation["recent_steps"] else "Outdoor essentials"
                return Decision(kind="finish", target=0, value="Outdoor gear", evidence=evidence), 1, 1

        result = self.visit(goal="What do they sell?", expect="", planner=AnswerPlanner())
        self.assertTrue(result.success)
        self.assertEqual((result.planner_calls, result.answer), (2, "Outdoor gear"))

    def test_changed_page_with_same_url_and_search(self):
        def serve(route):
            route.fulfill(content_type="text/html", body="""
                <h1>Catalog</h1><input type=search placeholder="Find products"
                onkeydown="if (event.key === 'Enter') document.querySelector('h1').innerText='Results'">
            """)

        class SearchPlanner:
            def decide(self, observation):
                return Decision(kind="search", target=1, value="blue backpack", evidence=""), 0, 0

        with closing(Graph(self.db)) as graph, open_browser(demo.SITE, fixture=serve) as browser:
            result = run(browser, graph, SearchPlanner(), "Search for a backpack", "Results")
            self.assertTrue(result.success)
            self.assertEqual(graph.db.execute("SELECT count(*) FROM states").fetchone()[0], 2)
            self.assertEqual(graph.db.execute("SELECT reusable FROM edges").fetchone()[0], 0)
            self.assertNotIn("blue backpack", " ".join(graph.db.iterdump()))


class PlannerTests(unittest.TestCase):
    def test_structured_response_through_real_sdk_without_network(self):
        def reply(request):
            body = json.loads(request.content)
            self.assertEqual(request.url.path, "/v1/responses")
            self.assertEqual(body["model"], "gpt-6.2-sol")
            self.assertFalse(body["store"])
            self.assertTrue(body["text"]["format"]["strict"])
            action = {"kind": "click", "target": 1, "value": "", "evidence": ""}
            return httpx.Response(200, json={
                "id": "resp_test", "object": "response", "status": "completed",
                "model": "gpt-6.2-sol", "created_at": 1,
                "output": [{
                    "id": "msg_test", "type": "message", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": json.dumps(action), "annotations": []}],
                }],
                "usage": {"input_tokens": 42, "output_tokens": 12, "total_tokens": 54},
            })

        with httpx.Client(transport=httpx.MockTransport(reply)) as http:
            client = OpenAI(api_key="mock", base_url="https://example.test/v1", http_client=http)
            action, inputs, outputs = SolPlanner(client).decide({"task": "Open help"})
            self.assertEqual((action.kind, action.target, inputs, outputs), ("click", 1, 42, 12))
