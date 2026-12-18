# VM BTC — Paper-Only BTC Perpetual Simulator

**Current status: PAPER ONLY. Live execution is not implemented.**

The backend refuses to start unless `PAPER_MODE=true` and `LIVE_TRADING_ENABLED=false`. There is no authenticated exchange client, no API-key handling, and no live order-submission route.

## Market data
Read-only public market data for Deribit `BTC-PERPETUAL` powers both the backend ticker and the dashboard WebSocket feed. Public REST and WebSocket market-data subscriptions require no API key and do not require the user's derivatives account to be enabled. The public feed is subject to Deribit's rate limits and availability; it is not an execution connection and does not grant permission to trade.

## Paper engine
- SQLite persistence for simulated positions, fills and audit events.
- Starts paused; paper execution requires an explicit resume action.
- Default paper equity: $1,000.
- Maximum position notional: $100.
- Maximum daily realized loss: $25.
- Maximum leverage: 1x.
- Simulated taker fee: 0.05%; slippage: 2 basis points.
- Duplicate same-direction entries are blocked.
- Opposite-side paper orders reduce or close an open position.
- All order/risk checks run on the backend.

These are engineering test defaults, not trading recommendations. The simulator currently does not model a full funding-payment ledger, maintenance margin, liquidation engine or historical strategy backtest. Strategy automation is intentionally not enabled; paper orders are manually triggered from the dashboard/API.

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
Open http://127.0.0.1:8080. API documentation: http://127.0.0.1:8080/docs.

## Tests
```bash
python -m pytest -q
```

## Future live eligibility gate
No live adapter may be added until Coinbase/Deribit derivatives eligibility and API access are confirmed for this account, and a separate code review and explicit authorization are completed. Never commit API keys, secrets, seed phrases or private keys.
