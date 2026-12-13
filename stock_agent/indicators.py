"""Deterministic indicators. Prices and volumes are never calculated by an LLM."""
from __future__ import annotations

from statistics import fmean
from typing import Any


def _rounded(value: float | None, places: int = 4) -> float | None:
    return None if value is None else round(value, places)


def percent_change(current: float, previous: float) -> float | None:
    return (current / previous - 1.0) * 100 if previous > 0 else None


def enrich_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add trailing, inclusive MAs; no warm-up values or future values are filled."""
    result = []
    for index, bar in enumerate(bars):
        enriched = dict(bar)
        for period in (5, 10, 20):
            enriched[f"ma{period}"] = (
                _rounded(fmean(row["close"] for row in bars[index - period + 1:index + 1]))
                if index + 1 >= period else None
            )
        result.append(enriched)
    return result


def compute_metrics(bars: list[dict[str, Any]], lookback: int = 20) -> dict[str, Any]:
    """Return measures over actual observed completed daily bars, not calendar days.

    An N-bar return requires N+1 closes. Volume comparison excludes the current bar.
    """
    if not bars:
        raise ValueError("没有可计算的行情记录")
    last = bars[-1]

    def trailing_return(period: int) -> float | None:
        if len(bars) <= period:
            return None
        return _rounded(percent_change(last["close"], bars[-period - 1]["close"]), 2)

    def trailing_ma(period: int) -> float | None:
        return _rounded(fmean(row["close"] for row in bars[-period:])) if len(bars) >= period else None

    previous_five_volume = fmean(row["volume"] for row in bars[-6:-1]) if len(bars) >= 6 else None
    volume_multiple = (
        last["volume"] / previous_five_volume
        if previous_five_volume is not None and previous_five_volume > 0 else None
    )
    period_return = trailing_return(lookback)
    ma5, ma10, ma20 = (trailing_ma(period) for period in (5, 10, 20))
    reasons = []
    if period_return is None or ma20 is None:
        trend = "数据不足"
        reasons.append(f"需要至少 {max(lookback + 1, 20)} 根有效日 K；当前仅有 {len(bars)} 根。")
    elif period_return >= 2 and last["close"] > ma20 and ma5 is not None and ma5 > ma20:
        trend = "上涨"
        reasons.extend([f"近 {lookback} 根有效日 K 收盘涨幅 {period_return:+.2f}%。", "最新收盘价与 MA5 均高于 MA20。"])
    elif period_return <= -2 and last["close"] < ma20 and ma5 is not None and ma5 < ma20:
        trend = "下跌"
        reasons.extend([f"近 {lookback} 根有效日 K 收盘涨幅 {period_return:+.2f}%。", "最新收盘价与 MA5 均低于 MA20。"])
    else:
        trend = "震荡"
        reasons.extend([f"近 {lookback} 根有效日 K 收盘涨幅 {period_return:+.2f}%。", "未同时满足本程序的上涨或下跌规则。"])

    latest_rise = None
    first_index = max(1, len(bars) - lookback)
    for index in range(len(bars) - 1, first_index - 1, -1):
        row = bars[index]
        change = percent_change(row["close"], bars[index - 1]["close"])
        if change is not None and change > 0:
            avg = fmean(item["volume"] for item in bars[index - 5:index]) if index >= 5 else None
            latest_rise = {
                "date": row["date"], "close": row["close"], "change_pct": _rounded(change, 2),
                "volume": row["volume"], "previous_5_avg_volume": _rounded(avg, 2),
                "volume_multiple": _rounded(row["volume"] / avg, 2) if avg is not None and avg > 0 else None,
                "comparison_dates": [item["date"] for item in bars[index - 5:index]] if index >= 5 else [],
            }
            break

    window = bars[-lookback:]
    return {
        "lookback": lookback,
        "period_return_pct": period_return,
        "return_5d_pct": trailing_return(5), "return_20d_pct": trailing_return(20),
        "ma5": ma5, "ma10": ma10, "ma20": ma20,
        "last_close": last["close"], "last_volume": last["volume"],
        "last_amount": last.get("amount"),
        "last_change_pct": _rounded(percent_change(last["close"], bars[-2]["close"]), 2) if len(bars) >= 2 else None,
        "previous_5_avg_volume": _rounded(previous_five_volume, 2),
        "volume_multiple": _rounded(volume_multiple, 2),
        "volume_comparison_dates": [row["date"] for row in bars[-6:-1]] if len(bars) >= 6 else [],
        "high": max(row["high"] for row in window), "low": min(row["low"] for row in window),
        "trend": trend, "trend_reasons": reasons, "latest_rise": latest_rise,
        "period_start": bars[-lookback - 1]["date"] if len(bars) > lookback else bars[0]["date"],
        "period_end": last["date"], "observed_bars": len(window),
        "return_formula": "(截止日收盘价 / 向前 N 根有效日K收盘价 - 1) × 100%",
        "volume_formula": "末根成交量 / 此前5根有效完整日K的平均成交量",
        "trend_rule": "N根收益≥2%、收盘>MA20且MA5>MA20为上涨；≤-2%且均低于MA20为下跌；否则震荡。规则用于描述，不预测收益。",
    }
