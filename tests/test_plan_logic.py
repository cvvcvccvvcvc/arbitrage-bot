import pytest

from domain.planners.trade import (
    compute_expected_pnl_usd,
    compute_net_sell_price,
    compute_signed_discrepancy,
    compute_sim_pnl_pct,
    scale_pnl_usd,
    passes_discrepancy_gate,
    passes_pnl_gate,
)


def test_compute_net_sell_price():
    assert compute_net_sell_price(100.0, 0.001) == pytest.approx(99.9)


def test_compute_signed_discrepancy_positive():
    # (101 / 100 - 1) * 100 = 1%
    assert compute_signed_discrepancy(100.0, 101.0) == pytest.approx(1.0)


def test_compute_signed_discrepancy_negative():
    # (99 / 100 - 1) * 100 = -1%
    assert compute_signed_discrepancy(100.0, 99.0) == pytest.approx(-1.0)


def test_compute_sim_pnl_pct():
    # total_back = 50 + 0.5 * 102 = 101
    # pnl_pct = 101 / 100 - 1 = 1%
    result = compute_sim_pnl_pct(
        deposit_returned=50.0,
        paired_returned=0.5,
        sim_amount=100.0,
        net_sell_price=102.0
    )
    assert result == pytest.approx(0.01)


def test_scale_pnl_usd():
    gross, after = scale_pnl_usd(
        pnl_pct=0.01,
        target_amount=1500.0,
        deposit_price_usd=1.0,
        gas_usd=0.2
    )
    assert gross == pytest.approx(15.0)
    assert after == pytest.approx(14.8)


def test_expected_pnl_subtracts_exact_commission_and_latency_reserve_once():
    gross, latency, after = compute_expected_pnl_usd(
        deposit_returned=40.0,
        market_sell_gross_quote=60.0,
        market_sell_net_quote=59.94,
        trade_amount=99.0,
        deposit_price_usd=1.0,
        gas_usd=0.2,
        latency_risk_bps=10.0,
    )

    assert gross == pytest.approx(0.94)
    assert latency == pytest.approx(0.06)
    assert after == pytest.approx(0.68)


def test_discrepancy_gate():
    assert passes_discrepancy_gate(0.5, 0.4) is True
    assert passes_discrepancy_gate(0.4, 0.4) is False
    assert passes_discrepancy_gate(-0.1, 0.4) is False


def test_pnl_gate():
    assert passes_pnl_gate(0.11, 0.1) is True
    assert passes_pnl_gate(0.1, 0.1) is True
    assert passes_pnl_gate(0.09, 0.1) is False
