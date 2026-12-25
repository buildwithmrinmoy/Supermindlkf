"""Unit tests for Stage 2 Risk Guards, Stage 3 PnL & Stage 4 Exit Rules."""

from app.engine.executor import compute_stage3_metrics, evaluate_stage4_exit
from app.engine.risk_guards import check_pre_entry_guards, round_quantity_to_step


def test_risk_guards_single_position_cooldown_and_circuit_breaker():
    # Guard 1: Open position blocks entry
    g1 = check_pre_entry_guards(
        symbol="BTCUSDT",
        open_positions_count=1,
        t_now_ms=100_000,
        t_last_close_ms=0,
        cooldown_seconds=30,
        l_consecutive=0,
        l_max=3,
        entry_price=90000.0,
        requested_quantity=0.01,
        leverage=5,
        taker_fee_rate=0.0005,
        available_balance=10000.0,
    )
    assert not g1.passed and g1.reason == "OPEN_POSITION_EXISTS"

    # Guard 2: Cooldown active (only 10s elapsed < 30s)
    g2 = check_pre_entry_guards(
        symbol="BTCUSDT",
        open_positions_count=0,
        t_now_ms=100_000,
        t_last_close_ms=90_000,
        cooldown_seconds=30,
        l_consecutive=0,
        l_max=3,
        entry_price=90000.0,
        requested_quantity=0.01,
        leverage=5,
        taker_fee_rate=0.0005,
        available_balance=10000.0,
    )
    assert not g2.passed and g2.reason == "COOLDOWN_ACTIVE"

    # Guard 3: Circuit breaker tripped (L_consecutive == L_max)
    g3 = check_pre_entry_guards(
        symbol="BTCUSDT",
        open_positions_count=0,
        t_now_ms=200_000,
        t_last_close_ms=90_000,
        cooldown_seconds=30,
        l_consecutive=3,
        l_max=3,
        entry_price=90000.0,
        requested_quantity=0.01,
        leverage=5,
        taker_fee_rate=0.0005,
        available_balance=10000.0,
    )
    assert not g3.passed and g3.reason == "CIRCUIT_BREAKER_TRIPPED"

    # Insufficient balance
    g4 = check_pre_entry_guards(
        symbol="BTCUSDT",
        open_positions_count=0,
        t_now_ms=200_000,
        t_last_close_ms=90_000,
        cooldown_seconds=30,
        l_consecutive=1,
        l_max=3,
        entry_price=90000.0,
        requested_quantity=1.0,
        leverage=5,
        taker_fee_rate=0.0005,
        available_balance=100.0,
    )
    assert not g4.passed and g4.reason == "INSUFFICIENT_BALANCE"

    # All pass
    g5 = check_pre_entry_guards(
        symbol="BTCUSDT",
        open_positions_count=0,
        t_now_ms=200_000,
        t_last_close_ms=90_000,
        cooldown_seconds=30,
        l_consecutive=1,
        l_max=3,
        entry_price=90000.0,
        requested_quantity=0.0156,
        leverage=5,
        taker_fee_rate=0.0005,
        available_balance=10000.0,
    )
    assert g5.passed
    assert g5.rounded_quantity == 0.015
    assert round_quantity_to_step("BTCUSDT", 0.0005) == 0.0


def test_stage3_and_stage4_exit_modes():
    # SHORT position profitable
    m = compute_stage3_metrics(
        side="SHORT",
        entry_price=1000.0,
        mark_price=980.0,
        quantity=1.0,
        margin_used=200.0,
        fills_fees=[-0.5, -0.5],
    )
    assert m.direction == -1
    assert m.pnl_unrealized == 20.0
    assert m.roe_pct == 10.0
    assert m.f_paid == 1.0
    assert m.f_threshold == 2.0
    assert m.pnl_net_est == 18.0

    # Take-Profit Only ignores negative loss beyond -F_threshold
    assert evaluate_stage4_exit("TAKE_PROFIT_ONLY", -5.0, 2.0) is None
    assert evaluate_stage4_exit("TAKE_PROFIT_ONLY", 2.0, 2.0) is None
    assert evaluate_stage4_exit("TAKE_PROFIT_ONLY", 2.5, 2.0) == "TAKE_PROFIT"

    # Symmetric Bracket triggers both TAKE_PROFIT and STOP_LOSS
    assert evaluate_stage4_exit("SYMMETRIC_BRACKET", -2.5, 2.0) == "STOP_LOSS"
    assert evaluate_stage4_exit("SYMMETRIC_BRACKET", 2.5, 2.0) == "TAKE_PROFIT"
    assert evaluate_stage4_exit("SYMMETRIC_BRACKET", -1.5, 2.0) is None
