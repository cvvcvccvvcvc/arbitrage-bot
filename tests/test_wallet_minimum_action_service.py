import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.wallet_minimum_action_service import WalletMinimumActionService
from domain.models.pre_trade import WalletMinimumDecision


def _decision(action: str, reason: str = "test") -> WalletMinimumDecision:
    return WalletMinimumDecision(
        action=action,  # type: ignore[arg-type]
        reason=reason,
    )


def test_execute_continue_is_noop():
    service = WalletMinimumActionService()

    result = service.execute(_decision("continue"))

    assert result.should_stop is False
    assert result.new_balance_state is None
    assert result.set_no_wait is None
    assert result.set_long_wait is None


def test_execute_force_reset_retry_updates_state_and_wait_flags():
    service = WalletMinimumActionService()

    result = service.execute(_decision("force_reset_retry"))

    assert result.should_stop is True
    assert result.new_balance_state == "changed"
    assert result.set_no_wait is True
    assert result.set_long_wait is False


def test_execute_long_wait_skip_sets_long_wait():
    service = WalletMinimumActionService()

    result = service.execute(_decision("long_wait_skip"))

    assert result.should_stop is True
    assert result.new_balance_state is None
    assert result.set_no_wait is None
    assert result.set_long_wait is True
