"""Public Deribit BTC perpetual market-data client. Read-only: no authenticated endpoints."""
from __future__ import annotations
import httpx

BASE_URL = "https://www.deribit.com/api/v2/public/ticker"
INSTRUMENT = "BTC-PERPETUAL"


class MarketDataError(RuntimeError):
    pass


async def get_perpetual_ticker(instrument: str = INSTRUMENT) -> dict:
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(BASE_URL, params={"instrument_name": instrument})
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise MarketDataError(f"public perpetual ticker unavailable: {exc}") from exc
    if payload.get("error") or not isinstance(payload.get("result"), dict):
        raise MarketDataError("public perpetual ticker returned an invalid response")
    result = payload["result"]
    last = result.get("last_price")
    mark = result.get("mark_price")
    if not isinstance(last, (int, float)) or last <= 0:
        raise MarketDataError("ticker did not contain a valid last price")
    return {
        "provider": "Deribit public market data (Coinbase derivatives infrastructure)",
        "instrument": instrument,
        "last_price": float(last),
        "mark_price": float(mark) if isinstance(mark, (int, float)) else None,
        "best_bid": result.get("best_bid_price"),
        "best_ask": result.get("best_ask_price"),
        "current_funding": result.get("current_funding"),
        "funding_8h": result.get("funding_8h"),
        "open_interest": result.get("open_interest"),
        "volume_24h": result.get("stats", {}).get("volume"),
        "timestamp_ms": result.get("timestamp"),
        "read_only": True,
    }
