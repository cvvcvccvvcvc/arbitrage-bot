import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.spot_hedge_action_service import SpotHedgeActionService
from domain.models.spot_hedge import SpotHedgePlan


def _plan(action: str = "hedge") -> SpotHedgePlan:
    return SpotHedgePlan(
        action=action,  # type: ignore[arg-type]
        reason="test",
        wallet_paired_balance=12.5,
    )


def _service(
    *,
    exchange=None,
    rebalance_with_result_fn=None,
    get_wallet_paired_balance_fn=None,
    balance_wait_timeout_sec: float = 120.0,
    balance_poll_sec: float = 10.0,
):
    exchange = exchange or MagicMock()
    rebalance_with_result_fn = rebalance_with_result_fn or MagicMock()
    clock = {"now": 0.0}

    def _time_fn():
        return clock["now"]

    def _sleep_fn(seconds: float):
        clock["now"] += seconds

    service = SpotHedgeActionService(
        exchange=exchange,
        rebalance_with_result_fn=rebalance_with_result_fn,
        sleep_fn=_sleep_fn,
        balance_wait_timeout_sec=balance_wait_timeout_sec,
        get_wallet_paired_balance_fn=get_wallet_paired_balance_fn or (lambda: 0.0),
        balance_poll_sec=balance_poll_sec,
        time_fn=_time_fn,
    )
    return service, exchange, rebalance_with_result_fn, clock


def test_execute_skip_without_side_effects():
    service, exchange, rebalance_with_result_fn, clock = _service()

    result = service.execute(_plan(action="skip"))

    assert result.state == "ok"
    assert result.submitted is False
    assert clock["now"] == 0.0
    exchange.sell_spot_if_needed.assert_not_called()
    rebalance_with_result_fn.assert_not_called()


def test_execute_hedge_success_via_sell_spot_method():
    service, exchange, rebalance_with_result_fn, clock = _service()
    exchange.sell_spot_if_needed.return_value = SimpleNamespace(
        submitted=True,
        reason="ok",
        remaining_quantity=0.0,
    )

    result = service.execute(_plan())

    exchange.sell_spot_if_needed.assert_called_once_with(12.5)
    assert result.state == "ok"
    assert result.reason == "ok"
    assert result.submitted is True
    assert clock["now"] == 0.0
    rebalance_with_result_fn.assert_not_called()


def test_execute_hedge_success_via_legacy_method():
    exchange = SimpleNamespace(
        hedge_spot_if_needed=MagicMock(
            return_value=SimpleNamespace(submitted=True, reason="ok", remaining_quantity=0.0)
        )
    )
    rebalance_with_result_fn = MagicMock()
    clock = {"now": 0.0}

    service = SpotHedgeActionService(
        exchange=exchange,
        rebalance_with_result_fn=rebalance_with_result_fn,
        sleep_fn=lambda seconds: clock.__setitem__("now", clock["now"] + seconds),
        balance_wait_timeout_sec=120,
        get_wallet_paired_balance_fn=lambda: 0.0,
        time_fn=lambda: clock["now"],
    )

    result = service.execute(_plan())

    exchange.hedge_spot_if_needed.assert_called_once_with(12.5)
    assert result.state == "ok"
    assert result.submitted is True
    rebalance_with_result_fn.assert_not_called()


def test_execute_partial_sell_rebalances_waits_and_retries():
    exchange = MagicMock()
    exchange.sell_spot_if_needed.side_effect = [
        SimpleNamespace(submitted=True, reason="partial_spot_only", remaining_quantity=7.0),
        SimpleNamespace(submitted=True, reason="ok", remaining_quantity=0.0),
    ]
    exchange.get_balance.side_effect = [100.0, 107.0]
    rebalance_with_result_fn = MagicMock(
        return_value=SimpleNamespace(submitted=True, paired_sent_amount_token=7.0)
    )
    wallet_balances = iter([0.0])
    service, exchange, rebalance_with_result_fn, clock = _service(
        exchange=exchange,
        rebalance_with_result_fn=rebalance_with_result_fn,
        get_wallet_paired_balance_fn=lambda: next(wallet_balances),
    )

    result = service.execute(_plan())

    assert result.state == "ok"
    assert result.reason == "ok"
    assert result.submitted is True
    assert exchange.sell_spot_if_needed.call_args_list[0].args == (12.5,)
    assert exchange.sell_spot_if_needed.call_args_list[1].args == (0.0,)
    rebalance_with_result_fn.assert_called_once_with(only_deposit=True)
    assert clock["now"] == 0.0


def test_execute_recovery_timeout_returns_changed():
    exchange = MagicMock()
    exchange.sell_spot_if_needed.return_value = SimpleNamespace(
        submitted=True,
        reason="partial_spot_only",
        remaining_quantity=5.0,
    )
    exchange.get_balance.return_value = 100.0
    rebalance_with_result_fn = MagicMock(
        return_value=SimpleNamespace(submitted=True, paired_sent_amount_token=5.0)
    )
    service, exchange, rebalance_with_result_fn, clock = _service(
        exchange=exchange,
        rebalance_with_result_fn=rebalance_with_result_fn,
        balance_wait_timeout_sec=30.0,
        balance_poll_sec=10.0,
    )

    result = service.execute(_plan())

    assert result.state == "changed"
    assert result.reason == "recovery_pending"
    assert result.submitted is True
    assert clock["now"] == 30.0
    assert exchange.sell_spot_if_needed.call_count == 1
    rebalance_with_result_fn.assert_called_once_with(only_deposit=True)
