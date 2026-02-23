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


def _service():
    exchange = MagicMock()
    rebalance_fn = MagicMock()
    sleep_fn = MagicMock()
    service = SpotHedgeActionService(
        exchange=exchange,
        rebalance_fn=rebalance_fn,
        sleep_fn=sleep_fn,
        retry_sleep_sec=120,
    )
    return service, exchange, rebalance_fn, sleep_fn


def test_execute_skip_without_side_effects():
    service, exchange, rebalance_fn, sleep_fn = _service()

    result = service.execute(_plan(action="skip"))

    assert result.state == "ok"
    assert result.submitted is False
    exchange.sell_spot_if_needed.assert_not_called()
    rebalance_fn.assert_not_called()
    sleep_fn.assert_not_called()


def test_execute_hedge_success_via_sell_spot_method():
    service, exchange, rebalance_fn, sleep_fn = _service()
    exchange.sell_spot_if_needed.return_value = SimpleNamespace(submitted=True, reason="ok")

    result = service.execute(_plan())

    exchange.sell_spot_if_needed.assert_called_once_with(12.5)
    assert result.state == "ok"
    assert result.reason == "ok"
    rebalance_fn.assert_not_called()
    sleep_fn.assert_not_called()


def test_execute_hedge_success_via_legacy_method():
    exchange = SimpleNamespace(
        hedge_spot_if_needed=MagicMock(return_value=SimpleNamespace(submitted=True, reason="ok"))
    )
    rebalance_fn = MagicMock()
    sleep_fn = MagicMock()
    service = SpotHedgeActionService(
        exchange=exchange,
        rebalance_fn=rebalance_fn,
        sleep_fn=sleep_fn,
        retry_sleep_sec=120,
    )

    result = service.execute(_plan())

    exchange.hedge_spot_if_needed.assert_called_once_with(12.5)
    assert result.state == "ok"
    rebalance_fn.assert_not_called()
    sleep_fn.assert_not_called()


def test_execute_hedge_failure_triggers_rebalance_and_sleep():
    service, exchange, rebalance_fn, sleep_fn = _service()
    exchange.sell_spot_if_needed.return_value = SimpleNamespace(
        submitted=False,
        reason="sell_failed:min notional",
    )

    result = service.execute(_plan())

    assert result.state == "changed"
    assert result.reason.startswith("hedge_failed:")
    rebalance_fn.assert_called_once()
    sleep_fn.assert_called_once_with(120)
