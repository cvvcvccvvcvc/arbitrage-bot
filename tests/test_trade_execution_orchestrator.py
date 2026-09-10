from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.trade_execution_orchestrator import (
    TradeExecutionInput,
    TradeExecutionOrchestrator,
)
from domain.models.exchange import SellExecutionResult, SellRouteLeg, SellRoutePlan


def _input(**overrides) -> TradeExecutionInput:
    base = dict(
        planned_amount_with_decimals=10 * 10**18,
        deposit_token_decimals=18,
        deposit_token_name="USDC",
        expected_discrepancy_pct=0.5,
        volatility=1.2,
        twap=1.0,
    )
    base.update(overrides)
    return TradeExecutionInput(**base)


def test_run_skips_when_trade_amount_is_non_positive():
    execute_chain_and_sell = MagicMock()
    collect_snapshot = MagicMock()
    log_trade = MagicMock()
    orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=execute_chain_and_sell,
        collect_balance_snapshot_fn=collect_snapshot,
        log_trade_fn=log_trade,
    )

    result = orchestrator.run(_input(planned_amount_with_decimals=0))

    assert result.action == "skip"
    assert result.new_balance_state is None
    assert result.new_no_wait is None
    execute_chain_and_sell.assert_not_called()
    collect_snapshot.assert_not_called()
    log_trade.assert_not_called()


def test_run_success_sets_changed_state_and_uses_log_trade_result():
    execute_chain_and_sell = MagicMock(
        return_value=(
            SimpleNamespace(paired_returned=1 * 10**18),
            SellExecutionResult(1.0, 2.0, "THE", "USDC", None),
        )
    )
    collect_snapshot = MagicMock(return_value=SimpleNamespace())
    log_trade = MagicMock(return_value=True)
    orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=execute_chain_and_sell,
        collect_balance_snapshot_fn=collect_snapshot,
        log_trade_fn=log_trade,
    )

    result = orchestrator.run(
        _input(
            attempt_id="attempt-1",
            expected_cash_pnl_usd=1.25,
            expected_score_after_risk_usd=1.0,
            modeled_paired_returned=0.9,
        )
    )

    assert result.action == "success"
    assert result.new_balance_state == "changed"
    assert result.new_no_wait is True
    execute_chain_and_sell.assert_called_once_with(10 * 10**18)
    collect_snapshot.assert_called_once_with()
    log_trade.assert_called_once()
    assert log_trade.call_args.kwargs["attempt_id"] == "attempt-1"
    assert log_trade.call_args.kwargs["expected_cash_pnl_usd"] == 1.25
    assert log_trade.call_args.kwargs["expected_score_after_risk_usd"] == 1.0
    assert log_trade.call_args.kwargs["modeled_paired_returned"] == 0.9


def test_run_forwards_the_planned_market_exit_route():
    route = SellRoutePlan(
        (
            SellRouteLeg("SUSDT", "S", "input", 1.0),
            SellRouteLeg("USDCUSDT", "USDT", "previous_received", 1.0),
        ),
        name="via_usdt",
    )
    execute_chain_and_sell = MagicMock(
        return_value=(
            SimpleNamespace(paired_returned=1 * 10**18),
            SellExecutionResult(1.0, 1.0, "S", "USDC", None),
        )
    )
    orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=execute_chain_and_sell,
        collect_balance_snapshot_fn=MagicMock(return_value=SimpleNamespace()),
        log_trade_fn=MagicMock(return_value=False),
    )

    result = orchestrator.run(_input(sell_route=route))

    assert result.action == "success"
    execute_chain_and_sell.assert_called_once_with(10 * 10**18, route)


def test_run_failure_sets_changed_state_and_no_wait_true():
    execute_chain_and_sell = MagicMock(side_effect=RuntimeError("rpc down"))
    collect_snapshot = MagicMock()
    log_trade = MagicMock()
    orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=execute_chain_and_sell,
        collect_balance_snapshot_fn=collect_snapshot,
        log_trade_fn=log_trade,
    )

    result = orchestrator.run(_input())

    assert result.action == "failed"
    assert result.reason.startswith("trade_exception:")
    assert result.new_balance_state == "changed"
    assert result.new_no_wait is True
    collect_snapshot.assert_not_called()
    log_trade.assert_not_called()
    log_trade.assert_not_called()


def test_run_raises_on_negative_paired_returned_invariant():
    execute_chain_and_sell = MagicMock(
        return_value=(
            SimpleNamespace(paired_returned=-1),
            SimpleNamespace(),
        )
    )
    orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=execute_chain_and_sell,
        collect_balance_snapshot_fn=MagicMock(),
        log_trade_fn=MagicMock(),
    )

    with pytest.raises(AssertionError):
        orchestrator.run(_input())


def test_run_marks_failed_when_sell_not_executed_and_skips_pnl_logging():
    execute_chain_and_sell = MagicMock(
        return_value=(
            SimpleNamespace(paired_returned=1 * 10**18),
            SellExecutionResult(0.0, 0.0, "THE", "USDC", None, executed=False,
                                skip_reason="expected_topup_not_confirmed"),
        )
    )
    collect_snapshot = MagicMock()
    log_trade = MagicMock()
    orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=execute_chain_and_sell,
        collect_balance_snapshot_fn=collect_snapshot,
        log_trade_fn=log_trade,
    )

    result = orchestrator.run(_input())

    assert result.action == "failed"
    assert result.reason == "sell_not_executed:expected_topup_not_confirmed"
    assert result.new_balance_state == "changed"
    assert result.new_no_wait is True
    collect_snapshot.assert_not_called()


def test_observability_failure_does_not_reclassify_confirmed_sale_as_failed():
    orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=lambda _amount: (
            SimpleNamespace(paired_returned=1 * 10**18),
            SellExecutionResult(1.0, 2.0, "THE", "USDC", None),
        ),
        collect_balance_snapshot_fn=lambda: SimpleNamespace(),
        log_trade_fn=MagicMock(side_effect=RuntimeError("fee price unavailable")),
    )

    result = orchestrator.run(_input())

    assert result.action == "success"
    assert result.reason == "observability_failed:fee price unavailable"
    assert result.new_balance_state == "changed"
    assert result.new_no_wait is True


@pytest.mark.parametrize("executed,reason", [(True, "partial_fill"), (False, None)])
def test_positive_sold_amount_does_not_make_an_incomplete_trade_successful(executed, reason):
    log_trade = MagicMock()
    collect_snapshot = MagicMock()
    orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=lambda amount: (
            SimpleNamespace(paired_returned=10 * 10**18),
            SellExecutionResult(3, 6, "THE", "USDC", None, executed=executed, skip_reason=reason),
        ),
        collect_balance_snapshot_fn=collect_snapshot,
        log_trade_fn=log_trade,
    )

    result = orchestrator.run(_input())

    assert result.action == "failed"
    assert result.new_balance_state == "changed"
    log_trade.assert_not_called()
    collect_snapshot.assert_not_called()
