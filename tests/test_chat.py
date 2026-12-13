import json
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from stock_agent.chat import ChatAgent, DeepSeekClient, ModelError, _number
from stock_agent.market import MarketService
from stock_agent.store import Store


class FakeModel:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def complete(self, messages, tools):
        self.requests.append(json.loads(json.dumps(messages)))
        return next(self.responses)


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.market = MarketService({})
        self.store = Store(":memory:")
        self.snapshot = self.store.save_snapshot(self.market.analyze("600519"))
        self.agent = ChatAgent(self.market, self.store, {})

    def tearDown(self):
        self.store.close()

    def test_rule_followup_preserves_evidence_snapshot(self):
        first = self.agent.chat("分析走势", self.snapshot["snapshot_id"])
        second = self.agent.chat("那成交量呢", session_id=first["session_id"])
        self.assertEqual(second["snapshot_id"], first["snapshot_id"])
        self.assertEqual(second["mode"], "rules")
        self.assertIn("演示", second["reply"])
        self.assertIn("前 5", second["reply"])
        self.assertEqual(second["analysis"]["meta"]["as_of"], self.snapshot["meta"]["as_of"])

    def test_chat_display_rounding_matches_browser_half_up(self):
        self.assertEqual(_number(1670.985), "1,670.99")

    def test_stock_switch_clears_other_stock_history(self):
        first = self.agent.chat("分析走势", self.snapshot["snapshot_id"])
        switched = self.agent.chat("换成平安银行", session_id=first["session_id"])
        self.assertEqual(switched["analysis"]["stock"]["code"], "000001")
        messages = self.store.session(switched["session_id"])["messages"]
        self.assertEqual(len(messages), 2)
        self.assertNotIn("贵州茅台", switched["reply"])

    def test_model_tool_call_is_executed_and_result_returned(self):
        fake = FakeModel([
            {"content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {
                "name": "get_analysis", "arguments": json.dumps({"symbol": "000001", "lookback": 5})}}]},
            {"content": "已根据工具返回的平安银行数据完成分析。"},
        ])
        agent = ChatAgent(self.market, self.store, {"DEEPSEEK_API_KEY": "test-secret"}, client=fake)
        result = agent.chat("切换到另一只银行股", self.snapshot["snapshot_id"])
        self.assertEqual(result["mode"], "deepseek")
        self.assertEqual(result["analysis"]["stock"]["code"], "000001")
        self.assertIn({"name": "get_analysis", "status": "ok"}, result["tool_trace"])
        tool_message = fake.requests[1][-1]
        self.assertEqual(tool_message["role"], "tool")
        self.assertEqual(json.loads(tool_message["content"])["stock"]["code"], "000001")
        self.assertIn("合成演示数据", result["reply"])

    def test_unknown_model_tool_does_not_execute(self):
        fake = FakeModel([
            {"tool_calls": [{"id": "call_1", "type": "function", "function": {
                "name": "run_shell", "arguments": "{}"}}]},
            {"content": "该工具不可用。"},
        ])
        agent = ChatAgent(self.market, self.store, {"DEEPSEEK_API_KEY": "test-secret"}, client=fake)
        result = agent.chat("读取当前数据", self.snapshot["snapshot_id"])
        self.assertEqual(result["tool_trace"][0]["status"], "error")
        self.assertEqual(result["analysis"]["stock"]["code"], "600519")

    def test_configured_model_error_never_silently_falls_back(self):
        client = FakeModel([])
        client.complete = lambda *_: (_ for _ in ()).throw(ModelError("连接失败"))
        agent = ChatAgent(self.market, self.store, {"DEEPSEEK_API_KEY": "test-secret"}, client=client)
        with self.assertRaises(ModelError):
            agent.chat("分析走势", self.snapshot["snapshot_id"])

    def test_http_error_does_not_leak_credentials_or_upstream_body(self):
        client = DeepSeekClient({"DEEPSEEK_API_KEY": "test-secret", "DEEPSEEK_BASE_URL": "https://api.deepseek.com"})
        error = HTTPError("https://api.deepseek.com", 401, "Unauthorized", {}, BytesIO(b"test-secret"))
        with patch("stock_agent.chat.urlopen", side_effect=error):
            with self.assertRaises(ModelError) as caught:
                client.complete([{"role": "user", "content": "test"}], [])
        self.assertIn("401", str(caught.exception))
        self.assertNotIn("test-secret", str(caught.exception))

    def test_invalid_input_does_not_create_analysis(self):
        for value in (None, "", " " * 8, 123, "x" * 4001):
            with self.subTest(value=str(value)[:12]), self.assertRaises(ValueError):
                self.agent.chat(value, self.snapshot["snapshot_id"])


if __name__ == "__main__":
    unittest.main()
