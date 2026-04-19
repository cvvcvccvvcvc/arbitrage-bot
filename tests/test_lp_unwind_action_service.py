import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.lp_unwind_action_service import LpUnwindActionService
from domain.models.lp_unwind import LpUnwindPlan


def _plan(action: str = "withdraw_and_sell") -> LpUnwindPlan:
    return LpUnwindPlan(
        action=action,  # type: ignore[arg-type]
        reason="test",
        lp_balance_with_decimals=1 * 10**18,
    )


def _service():
    rpc = MagicMock()
    rpc.paired_token_adress = "0xpaired"
    rpc.paired_token_decimals = 18
    exchange = MagicMock()
    return LpUnwindActionService(rpc=rpc, exchange=exchange), rpc, exchange


def test_execute_skip_plan_without_side_effects():
    service, rpc, exchange = _service()

    result = service.execute(_plan(action="skip"))

    assert result.action == "skip"
    assert result.submitted is False
    rpc.withdraw_lp.assert_not_called()
    exchange.market_sell.assert_not_called()


def test_execute_withdraw_and_sell_success():
    service, rpc, exchange = _service()
    rpc.withdraw_lp.return_value = MagicMock()
    rpc.fetch_output.return_value = {"0xpaired": 5 * 10**18}

    result = service.execute(_plan())

    rpc.withdraw_lp.assert_called_once_with(1 * 10**18)
    rpc.fetch_output.assert_called_once()
    exchange.market_sell.assert_not_called()
    assert result.submitted is True
    assert result.reason == "ok"
    assert result.paired_returned_with_decimals == 5 * 10**18
    assert result.sell_attempted is False


def test_execute_withdraw_success_keeps_sell_for_spot_hedge_path():
    service, rpc, exchange = _service()
    rpc.withdraw_lp.return_value = MagicMock()
    rpc.fetch_output.return_value = {"0xpaired": 5 * 10**18}

    result = service.execute(_plan())

    assert result.submitted is True
    assert result.reason == "ok"
    assert result.paired_returned_with_decimals == 5 * 10**18
    assert result.sell_attempted is False
    exchange.market_sell.assert_not_called()


def test_execute_withdraw_failure_returns_not_submitted():
    service, rpc, exchange = _service()
    rpc.withdraw_lp.side_effect = RuntimeError("rpc unavailable")

    result = service.execute(_plan())

    assert result.submitted is False
    assert result.reason.startswith("withdraw_failed:")
    exchange.market_sell.assert_not_called()
