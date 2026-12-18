import pytest
from paper_engine import PaperEngine, PaperConfig


def make_engine(tmp_path):
    return PaperEngine(tmp_path / "paper.sqlite3", PaperConfig(
        starting_equity_usd=1000, max_position_notional_usd=100,
        max_daily_loss_usd=25, max_leverage=1, taker_fee_rate=0.0005,
        slippage_bps=0,
    ))


def test_starts_paused_and_paper_only(tmp_path):
    engine = make_engine(tmp_path)
    status = engine.status()
    assert status["mode"] == "PAPER"
    assert status["paper_mode"] is True
    assert status["live_trading_enabled"] is False
    assert status["paused"] is True


def test_order_blocked_until_resumed(tmp_path):
    engine = make_engine(tmp_path)
    with pytest.raises(RuntimeError, match="paused"):
        engine.submit_paper_order("BUY", 50, 50000)


def test_paper_order_opens_position_and_persists(tmp_path):
    engine = make_engine(tmp_path)
    engine.set_paused(False)
    result = engine.submit_paper_order("BUY", 100, 50000)
    assert result["status"] == "filled"
    assert result["mode"] == "PAPER"
    assert result["qty"] == pytest.approx(0.002)
    assert engine.status(50100)["position"]["side"] == "LONG"
    reopened = PaperEngine(tmp_path / "paper.sqlite3")
    assert reopened.status()["position"]["side"] == "LONG"


def test_order_size_cap_enforced(tmp_path):
    engine = make_engine(tmp_path)
    engine.set_paused(False)
    with pytest.raises(ValueError, match="exceeds"):
        engine.submit_paper_order("BUY", 101, 50000)


def test_duplicate_same_direction_blocked(tmp_path):
    engine = make_engine(tmp_path)
    engine.set_paused(False)
    engine.submit_paper_order("BUY", 50, 50000)
    with pytest.raises(RuntimeError, match="already exists"):
        engine.submit_paper_order("BUY", 50, 50000)


def test_opposite_order_closes_position_and_realizes_pnl(tmp_path):
    engine = make_engine(tmp_path)
    engine.set_paused(False)
    engine.submit_paper_order("BUY", 100, 50000)
    result = engine.submit_paper_order("SELL", 102, 51000)
    assert result["realized_pnl_usd"] == pytest.approx(2.0)
    assert engine.status()["position"] is None


def test_audit_log_records_paper_fills(tmp_path):
    engine = make_engine(tmp_path)
    engine.set_paused(False)
    engine.submit_paper_order("BUY", 50, 50000)
    events = [row["event"] for row in engine.audit_log()]
    assert "PAPER_ORDER_FILLED" in events

def test_partial_close_preserves_remaining_position_and_books_fees(tmp_path):
    engine = make_engine(tmp_path)
    engine.set_paused(False)
    engine.submit_paper_order("BUY", 100, 50000)
    result = engine.close_paper_fraction(0.5, 51000, "partial target")
    assert result["status"] == "filled"
    assert result["remaining_qty"] == pytest.approx(0.001)
    assert engine.status()["position"]["qty"] == pytest.approx(0.001)
    assert result["realized_pnl_usd"] == pytest.approx(1.0)
