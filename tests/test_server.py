"""Local HTTP integration tests; no external model or market requests."""
import csv
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from stock_agent.chat import ModelError
from stock_agent.server import create_server


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.server = create_server(
            port=0,
            settings={
                "DEEPSEEK_API_KEY": "",
                "DEEPSEEK_MODEL": "deepseek-flash",
                "HITHINK_API_KEY": "",
                "MARKET_PROVIDER": "demo",
            },
            db_path=Path(cls.temp.name) / "test.sqlite3",
        )
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.opener = build_opener(ProxyHandler({}))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join(timeout=3)
        cls.server.server_close()
        cls.server.store.close()
        cls.temp.cleanup()

    def request(self, path, body=None, headers=None, raw=None):
        request_headers = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        req = Request(self.base + path, data=data, headers=request_headers)
        try:
            response = self.opener.open(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            status, response_headers, payload = response.status, response.headers, response.read()
        if "application/json" in response_headers.get("Content-Type", ""):
            payload = json.loads(payload.decode("utf-8"))
        return status, response_headers, payload

    def analyze(self, symbol="600519", lookback=20):
        status, _, result = self.request(
            f"/api/analyze?provider=demo&symbol={symbol}&lookback={lookback}"
        )
        self.assertEqual(status, 200, result)
        return result

    def test_config_exposes_modes_and_capabilities(self):
        status, headers, config = self.request("/api/config")
        self.assertEqual(status, 200)
        self.assertFalse(config["llm"]["configured"])
        self.assertEqual(config["llm"]["mode"], "rules")
        self.assertIn("demo", {provider["id"] for provider in config["providers"]})
        self.assertTrue(config["capabilities"]["daily"])
        self.assertFalse(config["capabilities"]["minute"])
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_import_respects_declared_units_and_adjustment(self):
        status, _, analysis = self.request("/api/import", body={
            "symbol": "600036", "name": "测试导入", "volume_unit": "手", "amount_unit": "千元",
            "adjustment": "前复权",
            "content": "date,open,high,low,close,volume,amount\n2026-12-09,10,11,9,10.5,2,2.1\n",
        })
        self.assertEqual(status, 200, analysis)
        self.assertEqual(analysis["bars"][0]["volume"], 200)
        self.assertEqual(analysis["bars"][0]["amount"], 2100)
        self.assertEqual(analysis["meta"]["adjustment"], "前复权")

    def test_config_never_returns_configured_secrets(self):
        fake_model_key = "unit-test-model-secret-never-real"
        fake_market_key = "unit-test-market-secret-never-real"
        with patch.dict(self.server.agent.settings, {
            "DEEPSEEK_API_KEY": fake_model_key,
            "HITHINK_API_KEY": fake_market_key,
        }):
            status, _, config = self.request("/api/config")
        self.assertEqual(status, 200)
        serialized = json.dumps(config)
        self.assertNotIn(fake_model_key, serialized)
        self.assertNotIn(fake_market_key, serialized)
        self.assertTrue(config["llm"]["configured"])

    def test_analyze_demo_has_explicit_source_and_snapshot(self):
        result = self.analyze()
        self.assertTrue(result["snapshot_id"])
        self.assertEqual(result["stock"]["code"], "600519")
        self.assertTrue(result["meta"]["is_demo"])
        self.assertEqual(result["meta"]["provider"], "demo")
        self.assertEqual(result["meta"]["volume_unit"], "股")
        self.assertGreater(len(result["bars"]), 20)
        self.assertIn("period_return_pct", result["metrics"])
        self.assertTrue(result["meta"]["warnings"])

    def test_unconfigured_real_source_does_not_fall_back_to_demo(self):
        status, _, result = self.request("/api/analyze?provider=hithink&symbol=600519&lookback=20")
        self.assertEqual(status, 400, result)
        self.assertIn("error", result)
        self.assertNotIn("snapshot_id", result)
        self.assertNotIn("bars", result)

    def test_followups_keep_same_snapshot_and_switch_stock_explicitly(self):
        analysis = self.analyze()
        status, _, first = self.request("/api/chat", {
            "message": "那成交量呢？", "snapshot_id": analysis["snapshot_id"],
        })
        self.assertEqual(status, 200, first)
        self.assertEqual(first["mode"], "rules")
        self.assertEqual(first["snapshot_id"], analysis["snapshot_id"])
        self.assertIn("成交量", first["reply"])
        status, _, followup = self.request("/api/chat", {
            "message": "最近一次上涨有没有放量？", "session_id": first["session_id"],
        })
        self.assertEqual(status, 200, followup)
        self.assertEqual(followup["snapshot_id"], analysis["snapshot_id"])
        self.assertEqual(followup["analysis"]["meta"]["as_of"], analysis["meta"]["as_of"])
        status, _, switched = self.request("/api/chat", {
            "message": "换成平安银行，最近 5 个交易日如何？",
            "session_id": first["session_id"],
        })
        self.assertEqual(status, 200, switched)
        self.assertEqual(switched["analysis"]["stock"]["code"], "000001")
        self.assertNotEqual(switched["snapshot_id"], analysis["snapshot_id"])
        self.assertEqual(switched["analysis"]["meta"]["lookback"], 5)

    def test_explicit_page_snapshot_starts_new_session_context(self):
        first_analysis = self.analyze("600519")
        _, _, first = self.request("/api/chat", {
            "message": "分析走势", "snapshot_id": first_analysis["snapshot_id"],
        })
        second_analysis = self.analyze("000001")
        status, _, second = self.request("/api/chat", {
            "message": "那成交量呢？", "snapshot_id": second_analysis["snapshot_id"],
            "session_id": first["session_id"],
        })
        self.assertEqual(status, 200, second)
        self.assertNotEqual(first["session_id"], second["session_id"])
        self.assertEqual(second["analysis"]["stock"]["code"], "000001")

    def test_bad_requests_are_json_errors(self):
        cases = [
            ("/api/chat", {"message": ""}),
            ("/api/chat", {"message": "分析走势"}),
            ("/api/chat", {"message": "分析", "snapshot_id": "not-a-snapshot"}),
            ("/api/import", {"content": "date,close\n2026-12-11,10", "symbol": "600519"}),
        ]
        for path, body in cases:
            with self.subTest(path=path, body=body):
                status, _, payload = self.request(path, body)
                self.assertEqual(status, 400, payload)
                self.assertIsInstance(payload["error"], str)
        status, _, payload = self.request("/api/chat", raw=b"not-json", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400, payload)
        status, _, payload = self.request("/api/chat", raw=b"{}", headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 400, payload)

    def test_cross_site_requests_and_nonlocal_binding_are_rejected(self):
        status, _, payload = self.request("/api/config", headers={"Origin": "https://example.com"})
        self.assertEqual(status, 403, payload)
        status, _, payload = self.request("/api/config", headers={"Host": "example.com"})
        self.assertEqual(status, 403, payload)
        with self.assertRaises(ValueError):
            create_server(host="0.0.0.0", port=0, settings={}, db_path=":memory:")

    def test_private_files_are_not_static_assets(self):
        for path in ("/.env", "/local/.env", "/local/api.local.json", "/local/data/assistant.sqlite3", "/data/assistant.sqlite3", "/../.env", "/%2e%2e/.env"):
            with self.subTest(path=path):
                status, _, payload = self.request(path)
                self.assertEqual(status, 404, payload)

    def test_demo_export_is_labelled(self):
        analysis = self.analyze()
        status, headers, payload = self.request("/api/export?snapshot_id=" + analysis["snapshot_id"])
        self.assertEqual(status, 200)
        self.assertIn("DEMO", headers["Content-Disposition"])
        rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))))
        self.assertEqual(len(rows), len(analysis["bars"]))
        self.assertEqual(rows[-1]["date"], analysis["bars"][-1]["date"])

    def test_import_creates_csv_analysis(self):
        # These dates and values are synthetic test data, not exchange data.
        content = "date,open,high,low,close,volume,amount\n" + "\n".join(
            f"2026-11-{day:02d},10,11,9,10.5,1000,10500" for day in range(1, 26)
        )
        status, _, result = self.request("/api/import", {
            "content": content, "symbol": "600036", "name": "招商银行",
            "filename": "synthetic-test.csv",
        })
        self.assertEqual(status, 200, result)
        self.assertEqual(result["meta"]["provider"], "csv")
        self.assertEqual(result["stock"]["code"], "600036")
        self.assertEqual(len(result["bars"]), 25)
        self.assertAlmostEqual(result["metrics"]["last_close"], 10.5)

    def test_model_error_is_not_reported_as_rule_success(self):
        analysis = self.analyze()
        with patch.dict(self.server.agent.settings, {"DEEPSEEK_API_KEY": "unit-test-key"}), patch.object(
            self.server.agent.client, "complete", side_effect=ModelError("测试模型连接失败")
        ):
            status, _, result = self.request("/api/chat", {
                "message": "分析走势", "snapshot_id": analysis["snapshot_id"],
            })
        self.assertEqual(status, 502, result)
        self.assertNotIn("mode", result)
        self.assertNotIn("unit-test-key", json.dumps(result))

    def test_model_tool_roundtrip_uses_current_snapshot(self):
        analysis = self.analyze()
        model_responses = [
            {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call-test", "type": "function",
                "function": {"name": "get_evidence", "arguments": "{}"},
            }]},
            {"role": "assistant", "content": "根据当前证据，以下是演示分析。"},
        ]
        with patch.dict(self.server.agent.settings, {"DEEPSEEK_API_KEY": "unit-test-key"}), patch.object(
            self.server.agent.client, "complete", side_effect=model_responses
        ) as model:
            status, _, result = self.request("/api/chat", {
                "message": "分析走势", "snapshot_id": analysis["snapshot_id"],
            })
        self.assertEqual(status, 200, result)
        self.assertEqual(result["mode"], "deepseek")
        self.assertEqual(result["snapshot_id"], analysis["snapshot_id"])
        self.assertIn("合成演示数据", result["reply"])
        self.assertEqual(model.call_count, 2)
        messages = model.call_args.args[0]
        tool_messages = [message for message in messages if message["role"] == "tool"]
        self.assertEqual(len(tool_messages), 1)
        self.assertEqual(json.loads(tool_messages[0]["content"])["snapshot_id"], analysis["snapshot_id"])


if __name__ == "__main__":
    unittest.main()
