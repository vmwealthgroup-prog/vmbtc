import time

import pytest

from paper_engine import PaperEngine, PaperConfig
from strategy_engine import StrategyRunner


def make_system(tmp_path):
    db = tmp_path / "lifecycle.sqlite3"

    engine = PaperEngine(
        db,
        PaperConfig(
            starting_equity_usd=1000,
            max_position_notional_usd=100,
            max_daily_loss_usd=25,
            max_leverage=1,
            taker_fee_rate=0.0005,
            slippage_bps=0,
        ),
    )

    runner = StrategyRunner(db, engine, "BTC-PERPETUAL")
    engine.set_paused(False)
    runner.set_enabled(True)

    return db, engine, runner


def fresh_tick(bid, ask):
    return {
        "timestamp_ms": int(time.time() * 1000),
        "best_bid": bid,
        "best_ask": ask,
    }


def arm_strategy(runner, direction="LONG"):
    if direction == "LONG":
        state = {
            "phase": "ARMED",
            "direction": "LONG",
            "trigger": 50000,
            "stop": 49900,
        }
    else:
        state = {
            "phase": "ARMED",
            "direction": "SHORT",
            "trigger": 50000,
            "stop": 50100,
        }

    runner._save(state)


@pytest.mark.parametrize(
    "direction,bid,ask,expected_side",
    [
        ("LONG", 50009, 50010, "LONG"),
        ("SHORT", 49990, 49991, "SHORT"),
    ],
)
def test_long_and_short_entries_create_paper_positions(
    tmp_path, direction, bid, ask, expected_side
):
    _, engine, runner = make_system(tmp_path)
    arm_strategy(runner, direction)

    runner.on_quote(fresh_tick(bid, ask), [])

    position = engine.status()["position"]
    assert position is not None
    assert position["side"] == expected_side
    assert runner.status()["state"]["phase"] == "IN_POSITION"

    events = [x["event"] for x in runner.status()["recent_signals"]]
    assert "PAPER_ENTRY" in events


def test_long_hard_stop_closes_position(tmp_path):
    _, engine, runner = make_system(tmp_path)

    engine.submit_paper_order("BUY", 100, 50000, "test entry")
    runner._save({
        "phase": "IN_POSITION",
        "direction": "LONG",
        "stop": 49900,
        "target": 51000,
        "partial": False,
    })

    runner.on_quote(fresh_tick(49899, 49900), [])

    assert engine.status()["position"] is None
    assert runner.status()["state"]["phase"] == "SCAN"

    events = [x["event"] for x in runner.status()["recent_signals"]]
    assert "STOP_EXIT" in events


def test_partial_target_closes_half_and_trailing_stop_tightens(tmp_path):
    _, engine, runner = make_system(tmp_path)

    engine.submit_paper_order("BUY", 100, 50000, "test entry")
    runner._save({
        "phase": "IN_POSITION",
        "direction": "LONG",
        "stop": 49900,
        "target": 50200,
        "partial": False,
    })

    runner.on_quote(fresh_tick(50200, 50201), [])

    position = engine.status()["position"]
    assert position is not None
    assert position["qty"] == pytest.approx(0.001)
    assert runner.status()["state"]["partial"] is True

    candles = [
        {"ts": 300000, "open": 50150, "high": 50220,
         "low": 50120, "close": 50200, "volume": 1},
        {"ts": 600000, "open": 50200, "high": 50250,
         "low": 50110, "close": 50210, "volume": 1},
    ]

    runner.on_quote(fresh_tick(50210, 50211), candles)

    assert runner.status()["state"]["stop"] == pytest.approx(50110)

    events = [x["event"] for x in runner.status()["recent_signals"]]
    assert "PARTIAL_TARGET" in events


def test_existing_position_blocks_duplicate_strategy_entry(tmp_path):
    _, engine, runner = make_system(tmp_path)
    arm_strategy(runner, "LONG")

    runner.on_quote(fresh_tick(50009, 50010), [])
    first_qty = engine.status()["position"]["qty"]

    # Simulate an unexpected ARMED state while a position is already open.
    arm_strategy(runner, "LONG")
    runner.on_quote(fresh_tick(50019, 50020), [])

    assert engine.status()["position"]["qty"] == pytest.approx(first_qty)

    events = [x["event"] for x in runner.status()["recent_signals"]]
    assert events.count("PAPER_ENTRY") == 1


def test_open_position_state_survives_restart_but_automation_stays_disabled(
    tmp_path,
):
    db, engine, runner = make_system(tmp_path)
    arm_strategy(runner, "LONG")

    runner.on_quote(fresh_tick(50009, 50010), [])

    assert engine.status()["position"]["side"] == "LONG"

    restarted_engine = PaperEngine(db)
    restarted_runner = StrategyRunner(
        db, restarted_engine, "BTC-PERPETUAL"
    )

    assert restarted_engine.status()["position"]["side"] == "LONG"
    assert restarted_engine.status()["paused"] is True
    assert restarted_runner.status()["enabled"] is False
    assert restarted_runner.status()["state"]["phase"] == "IN_POSITION"
