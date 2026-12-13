import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from stock_agent.indicators import compute_metrics, enrich_bars
from stock_agent.market import MarketError, MarketService, resolve_symbol, validate_bars


def sequence(count=30):
    return [{"date": f"2026-11-{i + 1:02d}", "open": 100 + i, "close": 100 + i, "high": 101 + i, "low": 99 + i, "volume": 100 if i < count - 1 else 300, "amount": (100 + i) * 100} for i in range(count)]


class IndicatorTests(unittest.TestCase):
    def test_return_requires_n_plus_one_closes_and_volume_excludes_current(self):
        rows = sequence(25)
        data = compute_metrics(rows, 20)
        self.assertEqual(data["period_return_pct"], round((124 / 104 - 1) * 100, 2))
        self.assertEqual(data["volume_multiple"], 3)
        self.assertEqual(data["ma5"], 122)
        self.assertEqual(data["latest_rise"]["comparison_dates"], [row["date"] for row in rows[-6:-1]])

    def test_no_warmup_fill_or_lookahead(self):
        enriched = enrich_bars(sequence(25))
        self.assertIsNone(enriched[3]["ma5"])
        self.assertEqual(enriched[4]["ma5"], 102)
        self.assertEqual(compute_metrics(sequence(5), 5)["period_return_pct"], None)

    def test_zero_volume_denominator_is_not_infinite(self):
        rows = sequence(25)
        for row in rows[:-1]:
            row["volume"] = 0
        self.assertIsNone(compute_metrics(rows)["volume_multiple"])


class MarketTests(unittest.TestCase):
    def test_name_code_and_exchange_resolution(self):
        self.assertEqual(resolve_symbol("贵州茅台"), resolve_symbol("600519.SH"))
        self.assertEqual(resolve_symbol("茅台"), resolve_symbol("600519.SH"))
        self.assertEqual(resolve_symbol("招行"), resolve_symbol("600036"))
        self.assertEqual(resolve_symbol("000001")["exchange"], "SZ")
        with self.assertRaises(MarketError):
            resolve_symbol("600519.SZ")

    def test_demo_is_deterministic_and_always_labelled(self):
        service = MarketService()
        first = service.analyze("贵州茅台")
        second = service.analyze("600519")
        self.assertEqual(first["bars"], second["bars"])
        self.assertTrue(first["meta"]["is_demo"])
        self.assertIn("演示", first["summary"])
        self.assertTrue(first["meta"]["warnings"])
        with self.assertRaises(MarketError):
            service.analyze("600000")

    def test_csv_unit_conversion_and_short_history(self):
        service = MarketService()
        result = service.import_csv("日期,开盘,最高,最低,收盘,成交量,成交额\n2026-11-01,10,11,9,10.5,2,3\n", "000001", volume_unit="手", amount_unit="万元", adjustment="不复权")
        self.assertEqual(result["row_count"], 1)
        data = service.analyze("000001", provider="csv")
        self.assertEqual(data["bars"][0]["volume"], 200)
        self.assertEqual(data["bars"][0]["amount"], 30000)
        self.assertIsNone(data["metrics"]["period_return_pct"])
        self.assertEqual(data["metrics"]["trend"], "数据不足")

    def test_invalid_csv_cannot_replace_existing_data(self):
        service = MarketService()
        good = "date,open,high,low,close,volume\n2026-11-01,10,11,9,10,100\n"
        service.import_csv(good, "000001")
        for content in [good + "2026-11-01,10,11,9,10,100\n", good.replace(",100\n", ",NaN\n"), good.replace(",11,9,", ",8,9,")]:
            with self.assertRaises(MarketError):
                service.import_csv(content, "000001")
        self.assertEqual(service.analyze("000001", provider="csv")["bars"][0]["volume"], 100)

    def test_empty_key_and_bad_source_never_fall_back_to_demo(self):
        service = MarketService({"HITHINK_API_KEY": ""})
        with self.assertRaises(MarketError):
            service.analyze("600519", provider="hithink")
        with self.assertRaises(MarketError):
            service.analyze("600519", provider="bad")

    def test_akshare_contract_normalizes_lots_to_shares(self):
        frame = SimpleNamespace(empty=False, to_dict=lambda orient: [{"日期": "2026-11-01", "开盘": 10, "最高": 11, "最低": 9, "收盘": 10.5, "成交量": 2, "成交额": 2100}])
        adapter = MagicMock(return_value=frame)
        module = SimpleNamespace(stock_zh_a_hist_em=adapter, __version__="test")
        with patch("stock_agent.market.importlib.import_module", return_value=module):
            data = MarketService().analyze("000001", provider="akshare", as_of="2026-11-02")
        self.assertFalse(data["meta"]["is_demo"])
        self.assertEqual(data["bars"][0]["volume"], 200)
        self.assertEqual(adapter.call_args.kwargs["adjust"], "qfq")

    def test_hithink_checks_business_code_without_leaking_credentials(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({"code": 1001, "message": "sensitive-content"}).encode()
        with patch("stock_agent.market.urllib.request.urlopen", return_value=response):
            with self.assertRaises(MarketError) as caught:
                MarketService({"HITHINK_API_KEY": "test-secret"}).analyze("600519", provider="hithink")
        self.assertNotIn("test-secret", str(caught.exception))
        self.assertNotIn("sensitive-content", str(caught.exception))

    def test_cutoff_and_validation(self):
        service = MarketService()
        data = service.analyze("600519", as_of="2026-10-01")
        self.assertLessEqual(data["bars"][-1]["date"], "2026-10-01")
        with self.assertRaises(MarketError):
            validate_bars([{**sequence(1)[0], "volume": float("inf")}])
        with self.assertRaises(MarketError):
            service.analyze("600519", lookback=0)


if __name__ == "__main__":
    unittest.main()
