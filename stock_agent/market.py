"""Market adapters with an explicitly labelled synthetic demo and strict CSV input.

No real-data error falls back to demo data. Optional AKShare is imported only on use.
"""
from __future__ import annotations

import csv
import importlib
import importlib.util
import io
import json
import math
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .indicators import compute_metrics, enrich_bars

CHINA = timezone(timedelta(hours=8))
STOCKS = {
    "600519": {"code": "600519", "name": "贵州茅台", "exchange": "SH"},
    "000001": {"code": "000001", "name": "平安银行", "exchange": "SZ"},
    "300750": {"code": "300750", "name": "宁德时代", "exchange": "SZ"},
    "600036": {"code": "600036", "name": "招商银行", "exchange": "SH"},
}


class MarketError(ValueError):
    """A safe, actionable message for the local UI."""


def resolve_symbol(symbol: str) -> dict[str, str]:
    text = str(symbol or "").strip()
    aliases = {"茅台": "600519", "平安银行": "000001", "宁德": "300750", "招行": "600036"}
    if text in aliases:
        return dict(STOCKS[aliases[text]])
    for stock in STOCKS.values():
        if text == stock["name"]:
            return dict(stock)
    match = re.fullmatch(r"(?:(SH|SZ|BJ))?(\d{6})(?:\.(SH|SZ|BJ))?", text.upper())
    if not match:
        raise MarketError("请输入六位 A 股代码，或贵州茅台、平安银行、宁德时代、招商银行；其他名称请先使用代码。")
    prefix, code, suffix = match.groups()
    if prefix and suffix and prefix != suffix:
        raise MarketError("股票代码的交易所前缀与后缀不一致。")
    inferred = "BJ" if code.startswith(("4", "8", "92")) else "SH" if code.startswith("6") else "SZ" if code.startswith(("0", "3")) else None
    if inferred is None:
        raise MarketError("当前仅接受沪深京 A 股代码。")
    exchange = prefix or suffix or inferred
    if exchange != inferred:
        raise MarketError("股票代码与交易所标记不一致，请检查代码。")
    return dict(STOCKS.get(code, {"code": code, "name": code, "exchange": exchange}))


def _parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{8}", text):
            return datetime.strptime(text, "%Y%m%d").date()
        return date.fromisoformat(text[:10].replace("/", "-"))
    except (ValueError, TypeError):
        raise MarketError(f"无法识别日期：{text[:32]}，请使用 YYYY-MM-DD。") from None


def _number(value: Any, label: str, *, allow_zero: bool = False, optional: bool = False) -> float | None:
    if optional and (value is None or str(value).strip() == ""):
        return None
    if isinstance(value, bool):
        raise MarketError(f"{label} 必须是有效数值。")
    try:
        number = float(str(value).replace(",", "").strip())
    except (ValueError, TypeError):
        raise MarketError(f"{label} 必须是有效数值。") from None
    if not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        raise MarketError(f"{label} 必须是{'非负' if allow_zero else '正'}有限数值。")
    return number


def validate_bars(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        raise MarketError("该股票及时间范围内没有有效日 K 数据；未替换为演示行情。")
    result, seen = [], set()
    for index, row in enumerate(rows, 1):
        stamp = _parse_date(row.get("date"))
        if stamp in seen:
            raise MarketError(f"存在重复行情日期：{stamp.isoformat()}。")
        seen.add(stamp)
        item = {"date": stamp.isoformat()}
        for field in ("open", "high", "low", "close"):
            item[field] = _number(row.get(field), f"第 {index} 行 {field}")
        item["volume"] = _number(row.get("volume"), f"第 {index} 行 volume", allow_zero=True)
        item["amount"] = _number(row.get("amount"), f"第 {index} 行 amount", allow_zero=True, optional=True)
        tolerance = max(item["high"], 1) * 1e-8
        if item["low"] > min(item["open"], item["close"]) + tolerance or item["high"] + tolerance < max(item["open"], item["close"]) or item["low"] > item["high"]:
            raise MarketError(f"第 {index} 行高低价与开收盘价矛盾。")
        result.append(item)
    return sorted(result, key=lambda row: row["date"])


class MarketService:
    def __init__(self, settings: dict[str, Any] | None = None):
        self.settings = settings or {}
        self._csv_data: dict[str, dict[str, Any]] = {}
        self._cache: dict[tuple[str, str, str], tuple[float, list[dict], dict]] = {}
        self._lock = threading.RLock()

    def providers_info(self) -> list[dict[str, Any]]:
        try:
            installed = importlib.util.find_spec("akshare") is not None
        except (ValueError, ImportError):
            installed = False
        key = bool(str(self.settings.get("HITHINK_API_KEY") or "").strip())
        return [
            {"id": "demo", "label": "演示数据（非真实行情）", "available": True, "configured": True},
            {"id": "csv", "label": "导入 CSV", "available": True, "configured": bool(self._csv_data)},
            {"id": "akshare", "label": "AKShare 真实日 K（可选安装）", "available": installed, "configured": installed},
            {"id": "hithink", "label": "同花顺 Financial-API（需独立 Key）", "available": key, "configured": key},
        ]

    def import_csv(self, content: str, symbol: str, name: str = "", *, volume_unit: str = "股", amount_unit: str = "元", adjustment: str = "未声明") -> dict[str, Any]:
        if not isinstance(content, str) or len(content.encode("utf-8")) > 2 * 1024 * 1024:
            raise MarketError("CSV 内容必须是文本，且不能超过 2 MB。")
        stock = resolve_symbol(symbol)
        if name:
            stock["name"] = str(name).strip()[:60]
        volume_scales = {"股": 1, "手": 100}
        amount_scales = {"元": 1, "千元": 1000, "万元": 10000}
        if volume_unit not in volume_scales or amount_unit not in amount_scales:
            raise MarketError("成交量单位请选择股或手；成交额单位请选择元、千元或万元。")
        if adjustment not in ("未声明", "不复权", "前复权", "后复权"):
            raise MarketError("无法识别 CSV 的复权口径。")
        aliases = {"日期": "date", "交易日期": "date", "trade_date": "date", "开盘": "open", "开盘价": "open", "最高": "high", "最高价": "high", "最低": "low", "最低价": "low", "收盘": "close", "收盘价": "close", "成交量": "volume", "vol": "volume", "成交额": "amount", "turnover": "amount"}
        reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
        if not reader.fieldnames:
            raise MarketError("CSV 缺少表头。")
        names = {field: aliases.get(field.strip().lower(), field.strip().lower()) for field in reader.fieldnames}
        if len(set(names.values())) != len(names):
            raise MarketError("CSV 存在重复或含义相同的列名。")
        required = {"date", "open", "high", "low", "close", "volume"}
        if not required.issubset(names.values()):
            raise MarketError("CSV 需包含 date,open,high,low,close,volume；也支持对应中文表头。amount 为可选列。")
        rows = []
        for index, raw in enumerate(reader, 1):
            if index > 10000:
                raise MarketError("CSV 最多导入 10000 条日 K。")
            if None in raw:
                raise MarketError(f"CSV 第 {index + 1} 行列数多于表头。")
            row = {names[key]: value for key, value in raw.items()}
            if not any(value and str(value).strip() for value in row.values()):
                continue
            row["volume"] = _number(row.get("volume"), f"CSV 第 {index + 1} 行成交量", allow_zero=True) * volume_scales[volume_unit]
            amount = _number(row.get("amount"), f"CSV 第 {index + 1} 行成交额", allow_zero=True, optional=True)
            row["amount"] = amount * amount_scales[amount_unit] if amount is not None else None
            rows.append(row)
        clean = validate_bars(rows)
        warnings = ["CSV 的来源、单位和复权口径由导入者声明，程序未向上游核验；不提供自动盘中更新。"]
        if any(row["amount"] is None for row in clean):
            warnings.append("CSV 未完整提供成交额，对应字段显示为空。")
        if adjustment == "未声明":
            warnings.append("CSV 未声明复权方式，除权除息可能影响技术指标。")
        metadata = {"source": "用户导入 CSV", "adjustment": adjustment, "is_demo": False, "warnings": warnings, "imported_at": datetime.now(CHINA).isoformat(timespec="seconds"), "declared_volume_unit": volume_unit, "declared_amount_unit": amount_unit}
        with self._lock:
            self._csv_data[stock["code"]] = {"stock": stock, "bars": clean, "meta": metadata}
        return {"stock": stock, "row_count": len(clean), "start": clean[0]["date"], "end": clean[-1]["date"], "warnings": warnings}

    def analyze(self, symbol: str, lookback: int = 20, provider: str = "demo", as_of: str | None = None) -> dict[str, Any]:
        try:
            if isinstance(lookback, bool) or (isinstance(lookback, float) and not lookback.is_integer()):
                raise ValueError
            lookback = int(lookback)
        except (ValueError, TypeError):
            raise MarketError("分析区间必须为 5 至 120 的整数。") from None
        if not 5 <= lookback <= 120:
            raise MarketError("分析区间需在 5 至 120 根有效日 K 之间。")
        if not isinstance(provider, str) or provider not in {"demo", "csv", "akshare", "hithink"}:
            raise MarketError("未知的数据来源。")
        stock = resolve_symbol(symbol)
        now = datetime.now(CHINA)
        requested = _parse_date(as_of) if as_of else None
        if requested and requested > now.date():
            raise MarketError("行情截止日期不能晚于今天。")
        warnings = []
        if provider == "demo":
            rows, metadata = self._demo(stock)
        elif provider == "csv":
            with self._lock:
                imported = self._csv_data.get(stock["code"])
            if not imported:
                raise MarketError("该股票尚未导入 CSV，请先导入日 K 文件。")
            stock, rows, metadata = dict(imported["stock"]), list(imported["bars"]), dict(imported["meta"])
        else:
            end = requested or (now.date() - timedelta(days=1))
            # Intraday completeness cannot be inferred from local wall-clock time alone.
            # This prototype conservatively analyses completed dates strictly before today.
            end = min(end, now.date() - timedelta(days=1))
            cache_key = (provider, stock["code"], end.isoformat())
            with self._lock:
                cached = self._cache.get(cache_key)
            if cached and time.monotonic() - cached[0] < 300:
                rows, metadata = cached[1], dict(cached[2])
                metadata["cache_hit"] = True
            else:
                rows, metadata = self._akshare(stock, end) if provider == "akshare" else self._hithink(stock, end)
                rows = validate_bars(rows)
                metadata["fetched_at"] = now.isoformat(timespec="seconds")
                with self._lock:
                    self._cache[cache_key] = (time.monotonic(), rows, dict(metadata))
            warnings.extend(["初版真实行情仅分析今天之前的日 K，不承诺盘中实时性。", "尚未接入完整交易日历与停牌状态，区间按有效日 K 记录计算；市场交易日与停牌缺口需进一步核实。"])
        cutoff = requested.isoformat() if requested else now.date().isoformat()
        rows = [dict(row) for row in rows if row["date"] <= cutoff]
        if provider != "demo":
            excluded_today = any(row["date"] >= now.date().isoformat() for row in rows)
            rows = [row for row in rows if row["date"] < now.date().isoformat()]
            if excluded_today:
                warnings.append("已排除当天及未来记录，避免将未完成日 K 混入统计。")
        rows = validate_bars(rows)[-360:]
        metrics = compute_metrics(rows, lookback)
        metadata = {
            **metadata, "provider": provider, "is_demo": provider == "demo",
            "as_of": rows[-1]["date"], "requested_as_of": requested.isoformat() if requested else None,
            "fetched_at": metadata.get("fetched_at", now.isoformat(timespec="seconds")),
            "volume_unit": "股", "amount_unit": "元", "price_unit": "元",
            "frequency": "1d", "row_count": len(rows), "lookback": lookback,
            "warnings": list(dict.fromkeys([*metadata.get("warnings", []), *warnings])),
            "calendar_verified": False, "period_basis": "有效完整日K记录，不等同于已核验的市场交易日区间",
        }
        if len(rows) <= lookback:
            metadata["warnings"].append(f"数据不足 {lookback + 1} 根，无法计算完整的近 {lookback} 根收益。")
        if stock["name"] == stock["code"]:
            metadata["warnings"].append("当前仅按代码识别股票，尚未核实证券名称及上市状态。")
        change = metrics["period_return_pct"]
        change_text = f"区间收盘变化 {change:+.2f}%" if change is not None else "区间收益所需数据不足"
        multiple = metrics["volume_multiple"]
        volume_text = f"末根成交量为此前5根均量的 {multiple:.2f} 倍" if multiple is not None else "成交量对比基准不足"
        if multiple is not None:
            label = "明显放量" if multiple >= 1.5 else "缩量" if multiple <= 0.7 else "未明显偏离基准"
            volume_text += f"（{label}；本程序阈值为1.5倍/0.7倍）"
        prefix = "【演示数据，非真实行情】" if provider == "demo" else ""
        summary = f"{prefix}{stock['name']}（{stock['code']}.{stock['exchange']}），数据截至 {metadata['as_of']}。最近 {lookback} 根有效日 K，{change_text}；规则判断为{metrics['trend']}。{volume_text}。"
        return {"stock": stock, "bars": enrich_bars(rows), "metrics": metrics, "meta": metadata, "summary": summary}

    def _demo(self, stock: dict[str, str]) -> tuple[list[dict], dict]:
        if stock["code"] not in STOCKS:
            raise MarketError("演示模式仅支持贵州茅台、平安银行、宁德时代和招商银行。其他股票请使用真实来源或导入 CSV。")
        anchor = _parse_date(self.settings.get("DEMO_AS_OF") or "2026-12-11")
        while anchor.weekday() >= 5:
            anchor -= timedelta(days=1)
        days, cursor = [], anchor
        while len(days) < 240:
            if cursor.weekday() < 5:
                days.append(cursor)
            cursor -= timedelta(days=1)
        rng = random.Random(int(stock["code"]))
        price = {"600519": 1500.0, "000001": 12.0, "300750": 240.0, "600036": 40.0}[stock["code"]]
        base_volume = {"600519": 3500000, "000001": 90000000, "300750": 20000000, "600036": 40000000}[stock["code"]]
        rows = []
        for index, stamp in enumerate(reversed(days)):
            opened = max(0.1, price * (1 + rng.uniform(-0.006, 0.006)))
            drift = 0.0015 * math.sin(index / 9.0)
            closed = max(0.1, opened * (1 + drift + rng.uniform(-0.015, 0.015)))
            high = max(opened, closed) * (1 + rng.uniform(0.001, 0.01))
            low = min(opened, closed) * (1 - rng.uniform(0.001, 0.01))
            volume = int(base_volume * rng.uniform(0.6, 1.5))
            rows.append({"date": stamp.isoformat(), "open": round(opened, 2), "high": round(high, 2), "low": round(low, 2), "close": round(closed, 2), "volume": volume, "amount": round(volume * (opened + closed) / 2, 2)})
            price = closed
        return rows, {"source": "本地确定性合成数据（非交易所行情）", "adjustment": "不适用（合成数据）", "warnings": ["演示价格、成交量及成交额均为程序合成，不能用于投资判断。", "演示日历只排除周末，没有排除真实节假日。"], "demo_anchor": anchor.isoformat()}

    def _akshare(self, stock: dict[str, str], end: date) -> tuple[list[dict], dict]:
        try:
            ak = importlib.import_module("akshare")
        except ImportError:
            raise MarketError("尚未安装可选依赖 AKShare。请按 README 安装，或先使用演示/CSV；未自动切换演示。") from None
        method = getattr(ak, "stock_zh_a_hist_em", None) or getattr(ak, "stock_zh_a_hist", None)
        if method is None:
            raise MarketError("当前 AKShare 版本未提供预期日 K 方法，请核对版本及官方文档。")
        try:
            frame = method(symbol=stock["code"], period="daily", start_date=(end - timedelta(days=760)).strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"), adjust="qfq", timeout=15)
        except TypeError:
            raise MarketError("AKShare 参数与当前版本不兼容，请核对官方文档及 timeout 参数支持。") from None
        except Exception:
            raise MarketError("AKShare 日 K 查询失败，请检查网络、源站可用性和版本；未切换为演示。") from None
        if frame is None or frame.empty:
            raise MarketError("AKShare 未返回行情，可能停牌、代码无效或来源不可用。")
        records = frame.to_dict(orient="records")
        try:
            rows = [{"date": str(item["日期"])[:10], "open": item["开盘"], "high": item["最高"], "low": item["最低"], "close": item["收盘"], "volume": float(item["成交量"]) * 100, "amount": item.get("成交额")} for item in records]
        except (KeyError, ValueError, TypeError):
            raise MarketError("AKShare 返回字段或单位契约已变化，请核对适配器。") from None
        return rows, {"source": "AKShare / 东方财富日 K", "adjustment": "前复权（以源站当前基准为准）", "warnings": ["AKShare 为可选公开数据适配器，本原型尚未做本机实时取数验证。", "查询历史截止日期时，前复权仍可能使用源站当前基准；本原型不适用于无未来信息的历史回测。"], "upstream_time": None, "adapter_version": getattr(ak, "__version__", "unknown")}

    def _hithink(self, stock: dict[str, str], end: date) -> tuple[list[dict], dict]:
        token = str(self.settings.get("HITHINK_API_KEY") or "").strip()
        if not token:
            raise MarketError("同花顺行情 API Key 尚未填写；它与 DeepSeek Key 分开配置。")
        base = str(self.settings.get("HITHINK_BASE_URL") or "https://fuyao.aicubes.cn").rstrip("/")
        parsed = urllib.parse.urlparse(base)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise MarketError("HITHINK_BASE_URL 必须是无内嵌凭据的 HTTPS 地址。")
        start = end - timedelta(days=760)
        query = urllib.parse.urlencode({"thscode": f"{stock['code']}.{stock['exchange']}", "interval": "1d", "start": int(datetime.combine(start, datetime.min.time(), tzinfo=CHINA).timestamp() * 1000), "end": int(datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=CHINA).timestamp() * 1000) - 1, "adjust": "forward"})
        req = urllib.request.Request(f"{base}/api/a-share/prices/historical?{query}", headers={"X-api-key": token, "Accept": "application/json", "User-Agent": "LocalStockAgent/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise MarketError("行情响应过大，已停止处理。")
            body = json.loads(raw)
        except (urllib.error.URLError, TimeoutError, OSError):
            raise MarketError("同花顺接口连接失败，请检查网络、Key、权限及额度；未切换为演示。") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise MarketError("同花顺接口返回非预期 JSON。") from None
        if not isinstance(body, dict) or body.get("code") != 0:
            raise MarketError("同花顺接口业务校验失败，请核对 Key、权限、额度和股票代码。")
        data = body.get("data") or {}
        if not isinstance(data, dict) or not isinstance(data.get("item"), list):
            raise MarketError("同花顺历史行情数据结构与文档不一致。")
        try:
            rows = [{"date": datetime.fromtimestamp(float(item["date_ms"]) / 1000, CHINA).date().isoformat(), "open": item["open_price"], "high": item["high_price"], "low": item["low_price"], "close": item["close_price"], "volume": item["volume"], "amount": item.get("turnover")} for item in data["item"]]
        except (KeyError, ValueError, TypeError, OverflowError):
            raise MarketError("同花顺历史日 K 字段不完整或格式错误。") from None
        stamp = data.get("timestamp")
        try:
            source_time = datetime.fromtimestamp(float(stamp) / 1000, CHINA).isoformat(timespec="seconds") if stamp is not None else None
        except (ValueError, TypeError, OverflowError):
            source_time = None
        return rows, {"source": "同花顺 Financial-API", "adjustment": "前复权（forward）", "warnings": ["同花顺适配器按公开契约实现，尚未使用真实 Key 在本机验证。"], "upstream_time": source_time}
