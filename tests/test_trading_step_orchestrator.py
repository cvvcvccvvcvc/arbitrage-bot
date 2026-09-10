from unittest.mock import MagicMock

from app.services.trading_step_orchestrator import TradingStepInput, TradingStepOrchestrator
from domain.models.trade_plan import MarketSnapshot, TradePlanDecision


def _accepted_plan() -> TradePlanDecision:
    market = MarketSnapshot(
        pool_spot_price=1.0,
        pool_twap_price=1.0,
        binance_price=1.0,
        binance_net_sell_price=1.0,
        taker_fee=0.001,
        signed_discrepancy_vs_spot=0.5,
        threshold=0.4,
    )
    return TradePlanDecision(
        accepted=True,
        skip_reason=None,
        market=market,
        simulation=None,
    )


def _rejected_plan(reason="below_discrepancy_threshold") -> TradePlanDecision:
    market = MarketSnapshot(
        pool_spot_price=1.0,
        pool_twap_price=1.0,
        binance_price=1.0,
        binance_net_sell_price=1.0,
        taker_fee=0.001,
        signed_discrepancy_vs_spot=0.1,
        threshold=0.4,
    )
    return TradePlanDecision(
        accepted=False,
        skip_reason=reason,
        market=market,
        simulation=None,
    )


def test_run_stops_in_pretrade():
    run_capital_control = MagicMock()
    pre_trade = MagicMock(return_value=True)
    get_wallet = MagicMock()
    build_plan = MagicMock()
    execute_trade = MagicMock()
    orchestrator = TradingStepOrchestrator(
        run_capital_control_fn=run_capital_control,
        pre_trade_fn=pre_trade,
        get_wallet_deposit_balance_with_decimals_fn=get_wallet,
        build_trade_plan_fn=build_plan,
        execute_trade_fn=execute_trade,
    )

    result = orchestrator.run(TradingStepInput(enable_action_execution=True))

    run_capital_control.assert_called_once_with()
    pre_trade.assert_called_once_with()
    get_wallet.assert_not_called()
    build_plan.assert_not_called()
    execute_trade.assert_not_called()
    assert result.action == "stopped_in_pretrade"
    assert result.set_long_wait is None
    assert result.reason == "pre_trade_stop"


def test_run_sets_long_wait_when_planning_fails():
    run_capital_control = MagicMock()
    pre_trade = MagicMock(return_value=False)
    get_wallet = MagicMock(return_value=10)
    build_plan = MagicMock(side_effect=RuntimeError("planner failed"))
    execute_trade = MagicMock()
    orchestrator = TradingStepOrchestrator(
        run_capital_control_fn=run_capital_control,
        pre_trade_fn=pre_trade,
        get_wallet_deposit_balance_with_decimals_fn=get_wallet,
        build_trade_plan_fn=build_plan,
        execute_trade_fn=execute_trade,
    )

    result = orchestrator.run(TradingStepInput(enable_action_execution=True))

    build_plan.assert_called_once_with(10)
    execute_trade.assert_not_called()
    assert result.action == "planning_failed"
    assert result.set_long_wait is True
    assert result.reason == "RuntimeError:planner failed"


def test_run_retries_economic_rejection_at_regular_interval():
    run_capital_control = MagicMock()
    pre_trade = MagicMock(return_value=False)
    get_wallet = MagicMock(return_value=10)
    build_plan = MagicMock(return_value=_rejected_plan())
    execute_trade = MagicMock()
    orchestrator = TradingStepOrchestrator(
        run_capital_control_fn=run_capital_control,
        pre_trade_fn=pre_trade,
        get_wallet_deposit_balance_with_decimals_fn=get_wallet,
        build_trade_plan_fn=build_plan,
        execute_trade_fn=execute_trade,
    )

    result = orchestrator.run(TradingStepInput(enable_action_execution=True))

    execute_trade.assert_not_called()
    assert result.action == "plan_rejected"
    assert result.set_long_wait is False
    assert result.reason == "below_discrepancy_threshold"


def test_run_sets_long_wait_when_plan_rejected_for_operational_failure():
    orchestrator = TradingStepOrchestrator(
        run_capital_control_fn=MagicMock(),
        pre_trade_fn=MagicMock(return_value=False),
        get_wallet_deposit_balance_with_decimals_fn=MagicMock(return_value=10),
        build_trade_plan_fn=MagicMock(
            return_value=_rejected_plan("simulation_failed")
        ),
        execute_trade_fn=MagicMock(),
    )

    result = orchestrator.run(TradingStepInput(enable_action_execution=True))

    assert result.action == "plan_rejected"
    assert result.set_long_wait is True


def test_run_keeps_long_wait_false_when_actions_disabled():
    run_capital_control = MagicMock()
    pre_trade = MagicMock(return_value=False)
    get_wallet = MagicMock(return_value=10)
    build_plan = MagicMock(return_value=_accepted_plan())
    execute_trade = MagicMock()
    orchestrator = TradingStepOrchestrator(
        run_capital_control_fn=run_capital_control,
        pre_trade_fn=pre_trade,
        get_wallet_deposit_balance_with_decimals_fn=get_wallet,
        build_trade_plan_fn=build_plan,
        execute_trade_fn=execute_trade,
    )

    result = orchestrator.run(TradingStepInput(enable_action_execution=False))

    execute_trade.assert_not_called()
    assert result.action == "action_disabled"
    assert result.set_long_wait is False
    assert result.reason == "action_disabled"


def test_run_executes_trade_when_actions_enabled():
    run_capital_control = MagicMock()
    pre_trade = MagicMock(return_value=False)
    get_wallet = MagicMock(return_value=10)
    accepted = _accepted_plan()
    build_plan = MagicMock(return_value=accepted)
    execute_trade = MagicMock()
    orchestrator = TradingStepOrchestrator(
        run_capital_control_fn=run_capital_control,
        pre_trade_fn=pre_trade,
        get_wallet_deposit_balance_with_decimals_fn=get_wallet,
        build_trade_plan_fn=build_plan,
        execute_trade_fn=execute_trade,
    )

    result = orchestrator.run(TradingStepInput(enable_action_execution=True))

    execute_trade.assert_called_once_with(accepted)
    assert result.action == "trade_executed"
    assert result.set_long_wait is False
