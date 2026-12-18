import asyncio

import strategy_engine
from paper_engine import PaperEngine, PaperConfig
from strategy_engine import StrategyRunner


def test_poll_once_records_successful_market_data_stages(tmp_path, monkeypatch):
    engine = PaperEngine(tmp_path / "paper.db", PaperConfig())
    runner = StrategyRunner(tmp_path / "paper.db", engine, "BTC-PERPETUAL")
    tick = {"timestamp_ms": 1, "best_bid": 100.0, "best_ask": 100.1}
    candles = [{"ts": 300_000, "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1}]

    async def fake_ticker(_instrument):
        return tick

    async def fake_candles(_instrument):
        return candles

    monkeypatch.setattr(strategy_engine, "get_perpetual_ticker", fake_ticker)
    monkeypatch.setattr(strategy_engine, "get_completed_candles", fake_candles)
    monkeypatch.setattr(runner, "process_candle", lambda _candles: None)
    monkeypatch.setattr(runner, "on_quote", lambda _tick, _candles: None)

    asyncio.run(runner.poll_once())
    health = runner.status()["poll_health"]
    assert health["poll_count"] == 1
    assert health["success_count"] == 1
    assert health["consecutive_failures"] == 0
    assert health["last_ticker_success_at"] is not None
    assert health["last_candle_fetch_at"] is not None
    assert health["last_successful_poll_at"] is not None
    assert health["last_candle_timestamp_ms"] == 300_000
    assert health["last_error"] is None


def test_poll_once_exposes_market_data_failure_and_reraises(tmp_path, monkeypatch):
    engine = PaperEngine(tmp_path / "paper.db", PaperConfig())
    runner = StrategyRunner(tmp_path / "paper.db", engine, "BTC-PERPETUAL")

    async def failing_ticker(_instrument):
        raise strategy_engine.MarketDataError("simulated ticker outage")

    monkeypatch.setattr(strategy_engine, "get_perpetual_ticker", failing_ticker)
    try:
        asyncio.run(runner.poll_once())
        assert False, "poll_once should propagate market-data errors to its caller"
    except strategy_engine.MarketDataError:
        pass

    health = runner.status()["poll_health"]
    assert health["poll_count"] == 1
    assert health["success_count"] == 0
    assert health["consecutive_failures"] == 1
    assert health["last_error"]["type"] == "MarketDataError"
    assert "simulated ticker outage" in health["last_error"]["message"]
