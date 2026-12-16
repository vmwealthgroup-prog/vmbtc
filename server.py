"""VM BTC paper-only API. Live trading is intentionally not implemented."""
from __future__ import annotations
import os
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from market_data import get_perpetual_ticker, MarketDataError
from paper_engine import PaperEngine, PaperConfig

PAPER_MODE = os.getenv("PAPER_MODE", "true").lower() == "true"
LIVE_TRADING_ENABLED = os.getenv("LIVE_TRADING_ENABLED", "false").lower() == "true"
if not PAPER_MODE or LIVE_TRADING_ENABLED:
    raise RuntimeError("Unsafe configuration: VM BTC backend requires PAPER_MODE=true and LIVE_TRADING_ENABLED=false")

config = PaperConfig(
    starting_equity_usd=float(os.getenv("PAPER_STARTING_EQUITY_USD", "1000")),
    max_position_notional_usd=float(os.getenv("PAPER_MAX_POSITION_NOTIONAL_USD", "100")),
    max_daily_loss_usd=float(os.getenv("PAPER_MAX_DAILY_LOSS_USD", "25")),
    max_leverage=float(os.getenv("PAPER_MAX_LEVERAGE", "1")),
    taker_fee_rate=float(os.getenv("PAPER_TAKER_FEE_RATE", "0.0005")),
    slippage_bps=float(os.getenv("PAPER_SLIPPAGE_BPS", "2")),
)
engine = PaperEngine(os.getenv("DATABASE_PATH", "./data/vmbtc_paper.sqlite3"), config)
INSTRUMENT = os.getenv("INSTRUMENT", "BTC-PERPETUAL")

app = FastAPI(title="VM BTC Paper Trading API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:8080", "http://localhost:8080"],
                   allow_credentials=False, allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


class PaperOrder(BaseModel):
    side: str = Field(pattern="^(BUY|SELL|buy|sell)$")
    notional_usd: float = Field(gt=0, le=100)
    reason: str = Field(default="manual paper order", max_length=160)


@app.get("/")
async def dashboard():
    return FileResponse("index.html")


@app.get("/api/health")
async def health():
    return {"ok": True, "service": "vm-btc", "mode": "PAPER",
            "paper_mode": True, "live_trading_enabled": False}


@app.get("/api/market/ticker")
async def ticker():
    try:
        return await get_perpetual_ticker(INSTRUMENT)
    except MarketDataError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/status")
async def status():
    try:
        tick = await get_perpetual_ticker(INSTRUMENT)
        mark = tick["mark_price"] or tick["last_price"]
    except MarketDataError:
        mark = None
    return engine.status(mark)


@app.post("/api/paper/pause")
async def pause():
    return engine.set_paused(True)


@app.post("/api/paper/resume")
async def resume():
    return engine.set_paused(False)


@app.post("/api/paper/orders")
async def paper_order(order: PaperOrder):
    try:
        tick = await get_perpetual_ticker(INSTRUMENT)
        price = tick["best_ask"] if order.side.upper() == "BUY" else tick["best_bid"]
        price = price or tick["last_price"]
        return engine.submit_paper_order(order.side, order.notional_usd, float(price), order.reason)
    except (MarketDataError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.get("/api/paper/trades")
async def trades():
    return engine.status().get("recent_trades", [])


@app.get("/api/audit")
async def audit(limit: int = 100):
    return engine.audit_log(limit)


@app.get("/api/safety")
async def safety():
    return {"paper_mode": True, "live_trading_enabled": False,
            "authenticated_exchange_access": False, "order_routes": ["paper_only"],
            "live_execution_implemented": False}
