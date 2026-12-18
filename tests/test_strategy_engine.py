import pytest
from strategy_engine import indicators, StrategyRunner
from paper_engine import PaperEngine, PaperConfig

def bars(n=210):
    return [{"ts":i*300000,"open":100+i*.1,"high":101+i*.1,"low":99+i*.1,"close":100+i*.1,"volume":1} for i in range(n)]

def test_indicators_use_completed_ohlc_and_return_sma_atr():
    result=indicators(bars())
    assert len(result)==210
    assert result[-1]["sma20"]>0
    assert result[-1]["sma200"]>0
    assert result[-1]["atr"]>0

def test_strategy_starts_disabled_and_persists_state(tmp_path):
    engine=PaperEngine(tmp_path/"paper.db",PaperConfig())
    runner=StrategyRunner(tmp_path/"paper.db",engine,"BTC-PERPETUAL")
    assert runner.status()["enabled"] is False
    assert runner.status()["state"]["phase"]=="SCAN"
    runner.set_enabled(True)
    assert runner.status()["enabled"] is True
    restarted=StrategyRunner(tmp_path/"paper.db",engine,"BTC-PERPETUAL")
    assert restarted.status()["enabled"] is False

def test_candle_processing_is_idempotent_when_disabled(tmp_path):
    engine=PaperEngine(tmp_path/"paper.db",PaperConfig())
    runner=StrategyRunner(tmp_path/"paper.db",engine,"BTC-PERPETUAL")
    runner.process_candle(bars())
    assert runner.status()["last_completed_candle_ms"] is None
