import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.planners.spot_hedge import plan_spot_hedge, should_skip_spot_hedge


def test_should_skip_spot_hedge_for_exempt_symbols():
    assert should_skip_spot_hedge("THEUSDC") is True
    assert should_skip_spot_hedge("THEETH") is True
    assert should_skip_spot_hedge("THEBNB") is True
    assert should_skip_spot_hedge("SUSDC") is False


def test_plan_spot_hedge_returns_skip_for_exempt_symbol():
    plan = plan_spot_hedge(
        symbol="THEBNB",
        exchange_symbol="THEBNB",
        wallet_paired_balance=100.0,
        secondary_wallet_paired_balance=25.0,
    )

    assert plan.action == "skip"
    assert plan.reason == "skip_for_symbol"
    assert plan.wallet_paired_balance == 0.0


def test_plan_spot_hedge_aggregates_secondary_balance_for_the_pairs():
    plan = plan_spot_hedge(
        symbol="AVNTUSDC",
        exchange_symbol="THEUSDC",
        wallet_paired_balance=100.0,
        secondary_wallet_paired_balance=25.0,
    )

    assert plan.action == "hedge"
    assert plan.wallet_paired_balance == 125.0


def test_plan_spot_hedge_uses_primary_only_for_non_the_pairs():
    plan = plan_spot_hedge(
        symbol="AVNTUSDC",
        exchange_symbol="AVNTUSDC",
        wallet_paired_balance=100.0,
        secondary_wallet_paired_balance=25.0,
    )

    assert plan.action == "hedge"
    assert plan.wallet_paired_balance == 100.0
