"""Public Deribit BTC perpetual market-data client. Read-only: no authenticated endpoints."""
from __future__ import annotations
import time
import httpx

BASE_URL = "https://www.deribit.com/api/v2/public/ticker"
CHART_URL = "https://www.deribit.com/api/v2/public/get_tradingview_chart_data"
INSTRUMENT = "BTC-PERPETUAL"


class MarketDataError(RuntimeError):
    pass


async def _get_json(url: str, params: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise MarketDataError(f"public market data unavailable: {exc}") from exc
    if payload.get("error") or not isinstance(payload.get("result"), dict):
        raise MarketDataError("public market data returned an invalid response")
    return payload["result"]


async def get_perpetual_ticker(instrument: str = INSTRUMENT) -> dict:
    result = await _get_json(BASE_URL, {"instrument_name": instrument})
    last = result.get("last_price")
    mark = result.get("mark_price")
    if not isinstance(last, (int, float)) or last <= 0:
        raise MarketDataError("ticker did not contain a valid last price")
    return {
        "provider": "Deribit public market data", "instrument": instrument,
        "last_price": float(last),
        "mark_price": float(mark) if isinstance(mark, (int, float)) else None,
        "best_bid": result.get("best_bid_price"), "best_ask": result.get("best_ask_price"),
        "current_funding": result.get("current_funding"), "funding_8h": result.get("funding_8h"),
        "open_interest": result.get("open_interest"), "volume_24h": result.get("stats", {}).get("volume"),
        "timestamp_ms": result.get("timestamp"), "read_only": True,
    }


async def get_completed_candles(instrument: str = INSTRUMENT, limit: int = 260) -> list[dict]:
    """Fetch UTC-aligned 5-minute candles; the still-forming candle is excluded."""
    now = int(time.time() * 1000)
    start = now - max(205, min(limit, 1000)) * 5 * 60 * 1000
    result = await _get_json(CHART_URL, {
        "instrument_name": instrument, "start_timestamp": start,
        "end_timestamp": now, "resolution": "5",
    })
    ticks = result.get("ticks") or []
    arrays = [result.get(k) or [] for k in ("open", "high", "low", "close", "volume")]
    if not ticks or any(len(a) != len(ticks) for a in arrays):
        raise MarketDataError("Deribit chart response has incomplete OHLCV arrays")
    candles = []
    for i, ts in enumerate(ticks):
        if not isinstance(ts, (int, float)) or ts + 300_000 > now:
            continue
        o, h, l, c, v = (float(a[i]) for a in arrays)
        if not all(map(lambda x: x > 0, (o, h, l, c))) or h < max(o, c, l) or l > min(o, c):
            raise MarketDataError("Deribit returned an invalid OHLC candle")
        candles.append({"ts": int(ts), "open": o, "high": h, "low": l, "close": c, "volume": float(v)})
    candles.sort(key=lambda x: x["ts"])
    if len(candles) < 205:
        raise MarketDataError(f"not enough completed 5-minute candles: {len(candles)}")
    # A gap invalidates indicator history rather than silently stitching discontinuous bars.
    for a, b in zip(candles, candles[1:]):
        if b["ts"] - a["ts"] != 300_000:
            raise MarketDataError("gap detected in 5-minute candle history")
    return candles
