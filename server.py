"""VM BTC paper-only API. No live exchange order route exists."""
from __future__ import annotations
import asyncio, os
from contextlib import asynccontextmanager
from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from market_data import get_perpetual_ticker, MarketDataError
from paper_engine import PaperEngine, PaperConfig
from strategy_engine import StrategyRunner

PAPER_MODE=os.getenv("PAPER_MODE","true").lower()=="true"
LIVE_TRADING_ENABLED=os.getenv("LIVE_TRADING_ENABLED","false").lower()=="true"
if not PAPER_MODE or LIVE_TRADING_ENABLED:
    raise RuntimeError("Unsafe configuration: VM BTC requires PAPER_MODE=true and LIVE_TRADING_ENABLED=false")
DATABASE_PATH=os.getenv("DATABASE_PATH","./data/vmbtc_paper.sqlite3")
INSTRUMENT=os.getenv("INSTRUMENT","BTC-PERPETUAL")
config=PaperConfig(
    starting_equity_usd=float(os.getenv("PAPER_STARTING_EQUITY_USD","1000")),
    max_position_notional_usd=float(os.getenv("PAPER_MAX_POSITION_NOTIONAL_USD","100")),
    max_daily_loss_usd=float(os.getenv("PAPER_MAX_DAILY_LOSS_USD","25")),
    max_leverage=float(os.getenv("PAPER_MAX_LEVERAGE","1")),
    taker_fee_rate=float(os.getenv("PAPER_TAKER_FEE_RATE","0.0005")),
    slippage_bps=float(os.getenv("PAPER_SLIPPAGE_BPS","2")),
)
engine=PaperEngine(DATABASE_PATH,config)
strategy=StrategyRunner(DATABASE_PATH,engine,INSTRUMENT,
    risk_fraction=float(os.getenv("STRATEGY_RISK_FRACTION","0.005")),
    spread_limit=float(os.getenv("STRATEGY_MAX_SPREAD_PCT","0.001")),
    max_atr_pct=float(os.getenv("STRATEGY_MAX_ATR_PCT","0.025")),
    max_notional=float(os.getenv("PAPER_MAX_POSITION_NOTIONAL_USD","100")))

@asynccontextmanager
async def lifespan(app:FastAPI):
    task=asyncio.create_task(strategy.run())
    try:
        yield
    finally:
        task.cancel()
        try: await task
        except asyncio.CancelledError: pass

app=FastAPI(title="VM BTC Paper Trading API",version="0.2.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=["http://127.0.0.1:8080","http://localhost:8080"],
    allow_credentials=False,allow_methods=["GET","POST"],allow_headers=["Content-Type"])

class PaperOrder(BaseModel):
    side:str=Field(pattern="^(BUY|SELL|buy|sell)$")
    notional_usd:float=Field(gt=0,le=100)
    reason:str=Field(default="manual paper order",max_length=160)

@app.get("/")
async def dashboard(): return FileResponse("index.html")

@app.get("/api/health")
async def health():
    return {"ok":True,"service":"vm-btc","mode":"PAPER","paper_mode":True,"live_trading_enabled":False}

@app.get("/api/market/ticker")
async def ticker():
    try: return await get_perpetual_ticker(INSTRUMENT)
    except MarketDataError as exc: raise HTTPException(status_code=502,detail=str(exc))

@app.get("/api/status")
async def status():
    try:
        tick=await get_perpetual_ticker(INSTRUMENT); mark=tick["mark_price"] or tick["last_price"]
    except MarketDataError: mark=None
    result=engine.status(mark); result["strategy"]=strategy.status()
    return result

@app.post("/api/paper/pause")
async def pause():
    strategy.set_enabled(False)
    return engine.set_paused(True)

@app.post("/api/paper/resume")
async def resume(): return engine.set_paused(False)

@app.post("/api/paper/orders")
async def paper_order(order:PaperOrder):
    try:
        tick=await get_perpetual_ticker(INSTRUMENT)
        price=tick["best_ask"] if order.side.upper()=="BUY" else tick["best_bid"]
        return engine.submit_paper_order(order.side,order.notional_usd,float(price or tick["last_price"]),order.reason)
    except (MarketDataError,ValueError,RuntimeError) as exc: raise HTTPException(status_code=409,detail=str(exc))

@app.get("/api/paper/trades")
async def trades(): return engine.status().get("recent_trades",[])

@app.get("/api/audit")
async def audit(limit:int=100): return engine.audit_log(limit)

@app.get("/api/strategy/status")
async def strategy_status(): return strategy.status()

@app.get("/api/strategy/health")
async def strategy_health():
    """Expose public-feed polling diagnostics; contains no credentials or private data."""
    return {"mode":"PAPER","live_trading_enabled":False,
            "enabled":strategy.status()["enabled"],"poll_health":strategy.status()["poll_health"]}

@app.post("/api/strategy/enable")
async def strategy_enable():
    if engine.status()["paused"]:
        raise HTTPException(status_code=409,detail="Resume paper engine first; live trading remains disabled")
    return strategy.set_enabled(True)

@app.post("/api/strategy/disable")
async def strategy_disable(): return strategy.set_enabled(False)

@app.get("/api/safety")
async def safety():
    return {"paper_mode":True,"live_trading_enabled":False,"authenticated_exchange_access":False,
        "order_routes":["paper_only"],"live_execution_implemented":False,
        "strategy_automation_available":True,"strategy_enabled":strategy.status()["enabled"]}
