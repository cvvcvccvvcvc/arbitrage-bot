import os
import sys
from types import SimpleNamespace

import pytest

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.exchange import SellExecutionResult
from domain.models.rebalance import RebalanceExecutionResult
from adapters.exchange.binance.binance_sell_plan_executor import BinanceSellPlanExecutor


def test_plan_sell_execution_single_when_balance_is_enough():
    executor = BinanceSellPlanExecutor(
        binance_client=SimpleNamespace(
            taker_fee=0.001,
            get_price=lambda: (_ for _ in ()).throw(
                AssertionError("get_price should not be called for single-order path")
            ),
        ),
        scheduler=SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None),
        stop_event=object(),
        rebalance_fn=lambda *_args, **_kwargs: True,
    )

    plan = executor.plan_sell_execution(
        paired_needed=10.0,
        paired_available=15.0,
    )

    assert plan.order_type == "single"
    assert plan.quantities == pytest.approx((10.0,))


def test_sell_executor_uses_fast_rebalance_polling_defaults():
    executor = BinanceSellPlanExecutor(
        binance_client=SimpleNamespace(
            taker_fee=0.001,
            get_price=lambda: 100.0,
        ),
        scheduler=SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None),
        stop_event=object(),
        rebalance_fn=lambda *_args, **_kwargs: True,
    )

    assert executor.balance_poll_sec == 2
    assert executor.rebalance_overshoot_grace_sec == 5


def test_plan_sell_execution_split_when_both_legs_above_min_notional():
    executor = BinanceSellPlanExecutor(
        binance_client=SimpleNamespace(
            taker_fee=0.001,
            get_price=lambda: 100.0,
        ),
        scheduler=SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None),
        stop_event=object(),
        rebalance_fn=lambda *_args, **_kwargs: True,
    )

    plan = executor.plan_sell_execution(
        paired_needed=10.0,
        paired_available=6.0,
    )

    assert plan.order_type == "split"
    assert plan.needs_rebalance_first is False
    assert plan.quantities[0] == pytest.approx(5.994)
    assert plan.quantities[1] == pytest.approx(4.006)


def test_plan_sell_execution_wait_then_single_when_split_below_min_notional():
    executor = BinanceSellPlanExecutor(
        binance_client=SimpleNamespace(
            taker_fee=0.001,
            get_price=lambda: 100.0,
        ),
        scheduler=SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None),
        stop_event=object(),
        rebalance_fn=lambda *_args, **_kwargs: True,
    )

    plan = executor.plan_sell_execution(
        paired_needed=0.1,
        paired_available=0.06,
    )

    assert plan.order_type == "wait_then_single"
    assert plan.needs_rebalance_first is True
    assert plan.quantities == pytest.approx((0.1,))


def test_execute_sell_plan_single_sends_market_sell_once():
    calls = {"sell": []}

    cex = SimpleNamespace(
        taker_fee=0.001,
        paired_token_name="THE",
        deposit_token_name="USDC",
        get_price=lambda: 100.0,
        market_sell=lambda quantity: calls["sell"].append(quantity) or SellExecutionResult(
            sold=quantity,
            received=quantity * 100.0,
            sold_asset="THE",
            received_asset="USDC",
            raw={"id": 1},
        ),
        get_balance=lambda _asset: 0.0,
    )
    executor = BinanceSellPlanExecutor(
        binance_client=cex,
        scheduler=SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None),
        stop_event=object(),
        rebalance_fn=lambda *_args, **_kwargs: True,
    )
    plan = executor.plan_sell_execution(paired_needed=2.0, paired_available=10.0)
    result = executor.execute_sell_plan(paired_amnt_returned=2.0, sell_plan=plan)

    assert calls["sell"] == [2.0]
    assert result.sold == pytest.approx(2.0)


def test_wait_for_binance_paired_balance_times_out_after_configured_limit():
    class _Clock:
        def __init__(self):
            self.now = 0.0

    clock = _Clock()
    sleep_calls = []

    def _sleep_stepped(seconds, stop_event):
        sleep_calls.append(seconds)
        clock.now += seconds

    executor = BinanceSellPlanExecutor(
        binance_client=SimpleNamespace(
            taker_fee=0.001,
            get_price=lambda: 100.0,
            get_balance=lambda _asset: 0.0,
            paired_token_name="THE",
            deposit_token_name="USDC",
        ),
        scheduler=SimpleNamespace(sleep_stepped=_sleep_stepped),
        stop_event=SimpleNamespace(is_set=lambda: False),
        rebalance_fn=lambda *_args, **_kwargs: True,
        balance_poll_sec=10,
        balance_wait_timeout_sec=30,
        time_fn=lambda: clock.now,
    )

    with pytest.raises(TimeoutError):
        executor._wait_for_binance_paired_balance(needed_amount=1.0)

    assert sleep_calls == [10, 10, 10]


def test_wait_for_exchange_balance_stops_immediately_when_stop_event_is_set():
    sleep_calls = []
    stop_event = SimpleNamespace(is_set=lambda: True)
    executor = BinanceSellPlanExecutor(
        binance_client=SimpleNamespace(
            taker_fee=0.001,
            get_price=lambda: 100.0,
            get_balance=lambda _asset: 0.0,
            paired_token_name="THE",
            deposit_token_name="USDC",
        ),
        scheduler=SimpleNamespace(
            sleep_stepped=lambda seconds, stop_event: sleep_calls.append(seconds)
        ),
        stop_event=stop_event,
        rebalance_fn=lambda *_args, **_kwargs: True,
        time_fn=lambda: 0.0,
    )

    with pytest.raises(RuntimeError, match="Stop requested while waiting"):
        executor._wait_for_exchange_paired_balance(needed_amount=1.0)

    assert sleep_calls == []


def test_execute_sell_plan_raises_on_unknown_order_type():
    executor = BinanceSellPlanExecutor(
        binance_client=SimpleNamespace(
            taker_fee=0.001,
            get_price=lambda: 100.0,
            get_balance=lambda _asset: 0.0,
            paired_token_name="THE",
            deposit_token_name="USDC",
            market_sell=lambda quantity: (_ for _ in ()).throw(
                AssertionError("market_sell should not be called")
            ),
        ),
        scheduler=SimpleNamespace(
            sleep_stepped=lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AssertionError("sleep should not be called")
            )
        ),
        stop_event=SimpleNamespace(is_set=lambda: False),
        rebalance_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("rebalance should not be called")
        ),
    )

    bad_plan = SimpleNamespace(order_type="broken", quantities=(1.0,))
    with pytest.raises(ValueError, match="Unknown sell plan order_type"):
        executor.execute_sell_plan(paired_amnt_returned=1.0, sell_plan=bad_plan)


def test_wait_then_single_executes_when_confirmed_topup_arrives_within_expected_range():
    balance_values = iter([10.0, 108.0])
    market_sell_calls = []
    rebalance_calls = []

    cex = SimpleNamespace(
        taker_fee=0.001,
        paired_token_name="THE",
        deposit_token_name="USDC",
        get_price=lambda: 100.0,
        get_balance=lambda _asset: next(balance_values),
        market_sell=lambda quantity: market_sell_calls.append(quantity) or SellExecutionResult(
            sold=quantity,
            received=quantity * 100.0,
            sold_asset="THE",
            received_asset="USDC",
            raw={"id": 1},
        ),
    )

    executor = BinanceSellPlanExecutor(
        binance_client=cex,
        scheduler=SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None),
        stop_event=SimpleNamespace(is_set=lambda: False),
        rebalance_fn=lambda *_args, **_kwargs: rebalance_calls.append(True) or RebalanceExecutionResult(
            action="paired_only",
            reason="paired_rebalanced",
            submitted=True,
            paired_sent_amount_token=100.0,
        ),
        balance_poll_sec=1,
        balance_wait_timeout_sec=60,
        time_fn=lambda: 0.0,
    )

    result = executor.execute_sell_plan(
        paired_amnt_returned=100.0,
        sell_plan=SimpleNamespace(order_type="wait_then_single", quantities=(100.0,)),
    )

    assert rebalance_calls == [True]
    assert market_sell_calls == [100.0]
    assert result.sold == pytest.approx(100.0)
    assert result.executed is True
    assert result.skip_reason is None


def test_wait_then_single_waits_grace_and_executes_after_overshoot():
    class _Clock:
        def __init__(self):
            self.now = 0.0

    clock = _Clock()
    balance_values = iter([10.0, 120.0, 120.0, 120.0])
    market_sell_calls = []
    rebalance_calls = []
    sleep_calls = []

    def _sleep_stepped(seconds, stop_event):
        sleep_calls.append(seconds)
        clock.now += seconds

    cex = SimpleNamespace(
        taker_fee=0.001,
        paired_token_name="THE",
        deposit_token_name="USDC",
        get_price=lambda: 100.0,
        get_balance=lambda _asset: next(balance_values),
        market_sell=lambda quantity: market_sell_calls.append(quantity) or SellExecutionResult(
            sold=quantity,
            received=quantity * 100.0,
            sold_asset="THE",
            received_asset="USDC",
            raw={"id": 1},
        ),
    )

    executor = BinanceSellPlanExecutor(
        binance_client=cex,
        scheduler=SimpleNamespace(sleep_stepped=_sleep_stepped),
        stop_event=SimpleNamespace(is_set=lambda: False),
        rebalance_fn=lambda *_args, **_kwargs: rebalance_calls.append(True) or RebalanceExecutionResult(
            action="paired_only",
            reason="paired_rebalanced",
            submitted=True,
            paired_sent_amount_token=100.0,
        ),
        balance_poll_sec=5,
        balance_wait_timeout_sec=60,
        rebalance_overshoot_grace_sec=10,
        time_fn=lambda: clock.now,
    )

    result = executor.execute_sell_plan(
        paired_amnt_returned=100.0,
        sell_plan=SimpleNamespace(order_type="wait_then_single", quantities=(100.0,)),
    )

    assert rebalance_calls == [True]
    assert market_sell_calls == [100.0]
    assert result.sold == pytest.approx(100.0)
    assert result.executed is True
    assert result.skip_reason is None
    assert sleep_calls == [5, 5]


def test_wait_then_single_skips_when_confirmed_topup_still_leaves_insufficient_balance():
    balance_values = iter([0.0, 96.0])
    market_sell_calls = []
    rebalance_calls = []

    cex = SimpleNamespace(
        taker_fee=0.001,
        paired_token_name="THE",
        deposit_token_name="USDC",
        get_price=lambda: 100.0,
        get_balance=lambda _asset: next(balance_values),
        market_sell=lambda quantity: market_sell_calls.append(quantity) or SellExecutionResult(
            sold=quantity,
            received=quantity * 100.0,
            sold_asset="THE",
            received_asset="USDC",
            raw={"id": 1},
        ),
    )

    executor = BinanceSellPlanExecutor(
        binance_client=cex,
        scheduler=SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None),
        stop_event=SimpleNamespace(is_set=lambda: False),
        rebalance_fn=lambda *_args, **_kwargs: rebalance_calls.append(True) or RebalanceExecutionResult(
            action="paired_only",
            reason="paired_rebalanced",
            submitted=True,
            paired_sent_amount_token=100.0,
        ),
        balance_poll_sec=1,
        balance_wait_timeout_sec=60,
        time_fn=lambda: 0.0,
    )

    result = executor.execute_sell_plan(
        paired_amnt_returned=100.0,
        sell_plan=SimpleNamespace(order_type="wait_then_single", quantities=(100.0,)),
    )

    assert rebalance_calls == [True]
    assert market_sell_calls == []
    assert result.sold == 0.0
    assert result.executed is False
    assert result.skip_reason == "expected_topup_not_confirmed"
