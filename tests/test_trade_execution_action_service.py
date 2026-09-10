from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services.trade_execution_action_service import TradeExecutionActionService
from domain.models.exchange import SellRouteLeg, SellRoutePlan


def test_execute_chain_and_sell_executes_expected_calls():
    rpc = SimpleNamespace(
        paired_token_decimals=18,
        trade=MagicMock(
            return_value=SimpleNamespace(
                paired_returned=1500000000000000000,
                deposit_returned=0,
                realized_price=1.0,
                deposit_receipt={},
                withdraw_receipt={},
            )
        ),
    )
    exchange = SimpleNamespace(
        paired_token_name="THE",
        get_balance=MagicMock(return_value=3.0),
    )
    sell_plan = SimpleNamespace(order_type="single", quantities=(1.5,))
    sell_result = SimpleNamespace(
        sold=1.5,
        received=1.6,
        sold_asset="THE",
        received_asset="USDC",
        raw={},
    )
    sell_executor = SimpleNamespace(
        plan_sell_execution=MagicMock(return_value=sell_plan),
        execute_sell_plan=MagicMock(return_value=sell_result),
    )
    trade_logger = SimpleNamespace(log_trade=MagicMock(return_value=False))

    service = TradeExecutionActionService(
        rpc=rpc,
        exchange=exchange,
        sell_plan_executor=sell_executor,
        trade_logger=trade_logger,
    )

    trade_info, result = service.execute_chain_and_sell(2000000000000000000)

    rpc.trade.assert_called_once_with(2000000000000000000, with_decimal=True)
    exchange.get_balance.assert_called_once_with("paired")
    sell_executor.plan_sell_execution.assert_called_once_with(
        paired_needed=1.5,
        paired_available=3.0,
    )
    sell_executor.execute_sell_plan.assert_called_once_with(
        paired_amnt_returned=1.5,
        sell_plan=sell_plan,
    )
    assert trade_info.paired_returned == 1500000000000000000
    assert result is sell_result


def test_execute_chain_and_sell_passes_selected_route_to_sell_executor():
    rpc = SimpleNamespace(
        paired_token_decimals=18,
        trade=MagicMock(return_value=SimpleNamespace(paired_returned=10**18)),
    )
    exchange = SimpleNamespace(
        paired_token_name="S",
        get_balance=MagicMock(return_value=2.0),
    )
    sell_plan = SimpleNamespace(order_type="single", quantities=(1.0,))
    sell_executor = SimpleNamespace(
        plan_sell_execution=MagicMock(return_value=sell_plan),
        execute_sell_plan=MagicMock(return_value=SimpleNamespace()),
    )
    route = SellRoutePlan(
        (SellRouteLeg("SUSDC", "S", "input", 1.0),),
        name="direct",
    )
    service = TradeExecutionActionService(
        rpc=rpc,
        exchange=exchange,
        sell_plan_executor=sell_executor,
        trade_logger=SimpleNamespace(),
    )

    service.execute_chain_and_sell(10**18, sell_route=route)

    sell_executor.execute_sell_plan.assert_called_once_with(
        paired_amnt_returned=1.0,
        sell_plan=sell_plan,
        route_plan=route,
    )


def test_log_trade_delegates_to_trade_logger():
    trade_logger = SimpleNamespace(log_trade=MagicMock(return_value=True))
    service = TradeExecutionActionService(
        rpc=SimpleNamespace(),
        exchange=SimpleNamespace(),
        sell_plan_executor=SimpleNamespace(),
        trade_logger=trade_logger,
    )
    snapshot = SimpleNamespace()
    trade_info = SimpleNamespace()
    result = service.log_trade(
        deposit_amount=10.0,
        sell_order={"sold": 1.0, "received": 1.1},
        trade_info=trade_info,
        expected_discrepancy_pct=0.5,
        volatility=1.0,
        twap=2.0,
        balance_snapshot=snapshot,
    )

    assert result is True
    trade_logger.log_trade.assert_called_once_with(
        deposit_amount=10.0,
        sell_order={"sold": 1.0, "received": 1.1},
        trade_info=trade_info,
        expected_discrepancy_pct=0.5,
        volatility=1.0,
        twap=2.0,
        balance_snapshot=snapshot,
    )


def test_collect_balance_snapshot_refreshes_caches_and_returns_snapshot():
    rpc = SimpleNamespace(
        refresh_paired_cache=MagicMock(),
        paired_last=4.4,
    )
    exchange = SimpleNamespace(
        refresh_balance_cache=MagicMock(),
        paired_futures_last=1.1,
        paired_spot_last=2.2,
        deposit_spot_last=3.3,
    )
    service = TradeExecutionActionService(
        rpc=rpc,
        exchange=exchange,
        sell_plan_executor=SimpleNamespace(),
        trade_logger=SimpleNamespace(),
    )

    snapshot = service.collect_balance_snapshot()

    exchange.refresh_balance_cache.assert_called_once_with()
    rpc.refresh_paired_cache.assert_called_once_with()
    assert snapshot.paired_futures == 1.1
    assert snapshot.paired_spot == 2.2
    assert snapshot.deposit_spot == 3.3
    assert snapshot.wallet_paired == 4.4


def test_collect_balance_snapshot_uses_fallback_values_when_refresh_fails():
    rpc = SimpleNamespace(
        refresh_paired_cache=MagicMock(side_effect=RuntimeError("rpc refresh failed")),
        paired_last=4.4,
    )
    exchange = SimpleNamespace(
        refresh_balance_cache=MagicMock(side_effect=RuntimeError("cex refresh failed")),
        paired_futures_last=1.1,
        paired_spot_last=2.2,
        deposit_spot_last=3.3,
    )
    service = TradeExecutionActionService(
        rpc=rpc,
        exchange=exchange,
        sell_plan_executor=SimpleNamespace(),
        trade_logger=SimpleNamespace(),
    )

    snapshot = service.collect_balance_snapshot()

    assert snapshot.paired_futures == 1.1
    assert snapshot.paired_spot == 2.2
    assert snapshot.deposit_spot == 3.3
    assert snapshot.wallet_paired == 4.4
