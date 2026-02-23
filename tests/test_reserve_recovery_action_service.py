import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.reserve_recovery_action_service import ReserveRecoveryActionService
from domain.models.reserve_recovery import ReserveRecoveryPlan


def _plan(action: str) -> ReserveRecoveryPlan:
    return ReserveRecoveryPlan(
        action=action,
        reason="test",
        deposit_balance_wallet=1000.0,
        paired_balance_in_deposit=100.0,
        paired_pct=0.1,
        wallet_ok=True,
        paired_pct_ok=True,
    )


def test_execute_ok_plan_returns_ok_without_submitting():
    service = ReserveRecoveryActionService(rebalance_fn=lambda: True)

    result = service.execute(_plan("ok"))

    assert result.action == "ok"
    assert result.submitted is False
    assert result.state == "ok"


def test_execute_rebalance_plan_returns_ok_when_rebalance_succeeds():
    service = ReserveRecoveryActionService(rebalance_fn=lambda: True)

    result = service.execute(_plan("rebalance"))

    assert result.action == "rebalance"
    assert result.submitted is True
    assert result.state == "ok"


def test_execute_rebalance_plan_returns_false_when_rebalance_returns_false():
    service = ReserveRecoveryActionService(rebalance_fn=lambda: False)

    result = service.execute(_plan("rebalance"))

    assert result.action == "rebalance"
    assert result.submitted is False
    assert result.state is False


def test_execute_rebalance_plan_returns_false_on_exception():
    def _raise():
        raise RuntimeError("boom")

    service = ReserveRecoveryActionService(rebalance_fn=_raise)
    result = service.execute(_plan("rebalance"))

    assert result.action == "rebalance"
    assert result.submitted is False
    assert result.state is False
    assert result.reason.startswith("rebalance_exception:")
