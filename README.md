# VM BTC — Paper-Only BTC Perpetual Simulator

**Mode: PAPER ONLY. Live execution is not implemented and is hard-disabled.**

The backend refuses to start unless `PAPER_MODE=true` and `LIVE_TRADING_ENABLED=false`. It has no authenticated exchange client, API-key handling, private account stream or live order-submission route.

## Market data and strategy

- Read-only Deribit public market data for `BTC-PERPETUAL`.
- UTC 5-minute OHLC candles are fetched through the public chart-data endpoint; incomplete candles are excluded and candle gaps/invalid OHLC are rejected.
- SMA(20), SMA(200) and ATR(14) are calculated from completed candles.
- 20 MA Halt LONG/SHORT state machine: extended move, reclaim/breakdown, SMA20 halt, stop-entry trigger and position management.
- Entry triggers use subsequent public bid/ask quotes, not retrospective candle fills.
- Spread and ATR-percentage gates; 0.50% default equity risk budget, 0.75% hard cap in code; maximum notional remains the configured $100 default and leverage remains capped at 1x.
- 50% partial close at the nearer valid 2R / SMA200 target; remaining quantity uses a protective trail. Hard stop is quote-driven.
- One position, no pyramiding or same-candle reversal. Two consecutive losing closes block new entries; daily loss and paper engine limits also apply.
- SQLite stores strategy state, processed candle timestamp, signals, trades and audit events.

## Safe startup and controls

Both the paper engine and strategy start paused/disabled. Automation is not enabled by process startup or restart.

1. Start the server.
2. Resume the paper simulator: `POST /api/paper/resume`.
3. Explicitly enable the strategy: `POST /api/strategy/enable`.
4. Inspect `GET /api/strategy/status` and `GET /api/status`.
5. Disable automation with `POST /api/strategy/disable`; pause the simulator with `POST /api/paper/pause`.

The dashboard HTML/layout is not modified by this backend implementation. The strategy controls are currently API endpoints; dashboard control widgets have not been added.

## Important limitations

This is an initial paper automation implementation, not evidence of profitability or unattended-trading readiness. Funding rates are exposed by the public ticker but a timestamped funding-payment ledger is not yet implemented. There is no maintenance-margin/liquidation simulator, historical backtest/replay harness, exchange-grade execution model, or 30-day forward-paper validation. The 2R/SMA200 target and two-bar trail are approximations of the documented plan and require replay validation. Deribit public data availability/rate limits can pause signal processing; inspect audit/status after data gaps. Do not infer fills or funding settlement from mark price.

## Run locally

```bash
python -m venv .venv
# Windows Git Bash
source .venv/Scripts/activate
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
cp .env.example .env
uvicorn server:app --host 127.0.0.1 --port 8080
```

Open http://127.0.0.1:8080. API docs: http://127.0.0.1:8080/docs.

## Tests

```bash
python -m pytest -q
```
