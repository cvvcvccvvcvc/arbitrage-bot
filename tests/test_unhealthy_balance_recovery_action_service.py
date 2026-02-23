import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.unhealthy_balance_recovery_action_service import (
    UnhealthyBalanceRecoveryActionService,
)
from domain.models.pre_trade import UnhealthyBalanceRecoveryDecision


def _decision(action: str, reason: str = "test") -> UnhealthyBalanceRecoveryDecision:
    return UnhealthyBalanceRecoveryDecision(
        action=action,  # type: ignore[arg-type]
        reason=reason,
    )


def test_execute_continue_returns_noop_result():
    rebalance_fn = MagicMock()
    service = UnhealthyBalanceRecoveryActionService(rebalance_fn=rebalance_fn)

    result = service.execute(_decision("continue", "balance_state_ok"))

    assert result.action == "continue"
    assert result.should_stop is False
    assert result.set_long_wait is False
    assert result.new_balance_state is None
    rebalance_fn.assert_not_called()


def test_execute_retry_rebalance_success_sets_state_ok_and_continues():
    rebalance_fn = MagicMock(return_value=True)
    service = UnhealthyBalanceRecoveryActionService(rebalance_fn=rebalance_fn)

    result = service.execute(_decision("retry_rebalance"))

    assert result.action == "retry_rebalance"
    assert result.reason == "rebalance_success"
    assert result.should_stop is False
    assert result.set_long_wait is True
    assert result.new_balance_state == "ok"
    rebalance_fn.assert_called_once_with()


def test_execute_retry_rebalance_failure_requests_stop():
    rebalance_fn = MagicMock(return_value=False)
    service = UnhealthyBalanceRecoveryActionService(rebalance_fn=rebalance_fn)

    result = service.execute(_decision("retry_rebalance"))

    assert result.reason == "rebalance_failed"
    assert result.should_stop is True
    assert result.set_long_wait is True
    assert result.new_balance_state is None


def test_execute_retry_rebalance_exception_requests_stop():
    rebalance_fn = MagicMock(side_effect=RuntimeError("rpc down"))
    service = UnhealthyBalanceRecoveryActionService(rebalance_fn=rebalance_fn)

    result = service.execute(_decision("retry_rebalance"))

    assert result.reason.startswith("rebalance_exception:")
    assert result.should_stop is True
    assert result.set_long_wait is True
    assert result.new_balance_state is None
