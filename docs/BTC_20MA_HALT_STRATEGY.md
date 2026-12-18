# BTC 20 MA Halt — Paper Auto-Trading Specification

**Status:** design and implementation boundary for paper mode only. This document does not enable live execution.

## Instrument and data

- Instrument: Deribit `BTC-PERPETUAL` (USD inverse perpetual).
- Decision timeframe: 5-minute candles.
- Indicators: SMA(20), SMA(200), ATR(14), all calculated from completed candles only.
- Reference prices: use the perpetual's executable bid/ask for simulated fills; retain mark/index prices for monitoring and risk diagnostics.
- Data source: Deribit public market data only. No API key, private channel, account connection, or live order route is required.
- Candle source: prefer Deribit's public TradingView chart-data endpoint for bootstrap/backfill and a public WebSocket trade/ticker feed for live updates. Aggregate trades into UTC-aligned 5-minute candles if a reliable candle subscription is not available. Reconcile the last completed candle against REST before enabling automation.

## Directional setup

The CE/PE mirror is mapped to LONG/SHORT. Only one BTC position may be open at a time; no pyramiding or reversal in the same candle.

### LONG

1. **Extended decline:** require either 8–10 consecutive lower-high/lower-low observations, or a decline of at least 1.5 ATR over the preceding 15–20 completed bars. Price must be below SMA20.
2. **Space:** price must be at least 0.75 ATR below SMA20. Prefer, but do not require, SMA20 at least 1 ATR away from SMA200. Reject flat/entangled averages.
3. **Reclaim:** a completed candle closes above SMA20 by at least 0.30 ATR.
4. **Halt:** after reclaim, a later pullback trades within 0.15 ATR of SMA20, does not close materially below it, and makes a higher low versus the post-reclaim swing low.
5. **Trigger reference:** select the most recent qualifying red candle before/within the halt. A solid red candle has body >= 0.50 ATR and range >= 0.70 ATR. If none exists, use the high of a compact cluster of 2–3 small red candles.
6. **Entry:** arm a paper buy-stop one instrument tick above the reference high. Trigger only on a subsequent live quote/trade crossing the stop; do not infer a fill from a candle close.
7. **Initial stop:** halt low minus 0.10 ATR.

### SHORT (mirror)

1. **Extended rally:** require either 8–10 consecutive higher-high/higher-low observations, or a rise of at least 1.5 ATR over the preceding 15–20 completed bars. Price must be above SMA20.
2. **Space:** price must be at least 0.75 ATR above SMA20. Prefer SMA20 at least 1 ATR away from SMA200. Reject flat/entangled averages.
3. **Breakdown:** a completed candle closes below SMA20 by at least 0.30 ATR.
4. **Halt:** after breakdown, a later rally trades within 0.15 ATR of SMA20 from below, is rejected, and makes a lower high versus the post-breakdown swing high.
5. **Trigger reference:** most recent qualifying green candle (body >= 0.50 ATR and range >= 0.70 ATR); fallback is the low of a compact cluster of 2–3 small green candles.
6. **Entry:** arm a paper sell-stop one tick below the reference low. Trigger only on a subsequent live quote/trade crossing the stop.
7. **Initial stop:** halt high plus 0.10 ATR.

## Position management

- Risk per trade is a configurable fraction of current paper equity; default 0.50% for initial simulation, hard maximum 0.75%.
- Size is derived from stop distance and capped by the existing maximum notional and 1x notional/equity limit. Never widen a stop to fit size.
- First target is the nearer of the 200 SMA and 2R in the trade direction, provided it is beyond entry. Close 50% of original quantity there.
- Trail the remaining 50% beneath/above each newly confirmed 20-SMA halt; fallback emergency trail is the two most recently completed candles.
- Exit on stop breach; a two-consecutive-close confirmation may be used for a discretionary close only, never to delay a hard stop.
- Re-adds are disabled in v1. They require separate testing and must not increase initial risk.
- One open position, one pending entry, one strategy instance. No same-candle re-entry after exit.

## BTC-specific controls

- 24/7 market: no copied NSE session cutoffs. Configure maximum holding duration and optional UTC maintenance/news blackout windows separately.
- Spread filter: reject if best bid/ask spread exceeds 0.10% of mid by default; make configurable.
- Data quality: reject stale quotes, missing candles, non-monotonic timestamps, duplicate candle processing, gaps, and invalid OHLC.
- Funding: record current/realized funding where available. Funding is a cost/credit, not an entry signal; include it in paper PnL before claiming performance.
- Mark price: monitor liquidation-risk proxy using mark price, but never use mark price as a guaranteed fill.
- Volatility guard: no new entry when ATR percentage exceeds a configurable ceiling or a large candle exceeds a configured multiple of ATR.
- Stop after two consecutive losing trades; daily realized-loss limit remains active. Kill switch and pause state override all automation.

## State machine

`SCAN_DECLINE / SCAN_RALLY -> WAIT_RECLAIM / WAIT_BREAKDOWN -> WAIT_HALT -> ARMED -> ENTERED -> MANAGED -> CLOSED`

Each state transition is driven by a unique, completed 5-minute candle ID. Entry-stop triggering is driven by subsequent live price updates. State, pending stop, position linkage, last processed candle, and audit events must persist in SQLite and recover safely after restart. If recovery is ambiguous, automation must start paused and require operator review.

## Paper execution requirements

- Extend the paper ledger to support partial closes, realized PnL, entry/exit fees, simulated slippage, and funding accrual without losing quantity or double-counting fees.
- Use bid/ask-aware fills plus configurable slippage. A stop gap fills at the next available simulated price, not the stop price.
- Make signal/order processing idempotent using a deterministic key (instrument + candle timestamp + direction + transition).
- Persist every signal, blocked entry, fill, partial close, stop update, pause/resume and risk rejection in the audit log.
- Automation must be independently pausable; the existing paper engine must remain paused on first startup.
- The API must expose strategy status, current state, last completed candle, pending entry, open risk, and recent signals.
- Live execution remains unimplemented and must remain `LIVE_TRADING_ENABLED=false`.

## Validation gate before unattended paper operation

1. Unit tests for indicators, pattern detection, all state transitions, stop-entry crossing, gaps, duplicate candles and restart recovery.
2. Deterministic OHLC replay tests for long, short, false reclaim, false halt, stop, partial target, trail, daily loss and two-loss lockout.
3. At least 30 calendar days of paper forward testing; report trade count, net PnL after fees/funding, max drawdown, expectancy, profit factor, exposure and data gaps.
4. Do not describe the strategy as profitable or enable unattended operation until those checks pass.

## Deliberate v1 exclusions

- No exchange account login, API keys, private WebSocket channels, or live orders.
- No leverage above 1x.
- No pyramiding/re-add.
- No claim that the strategy is profitable.
