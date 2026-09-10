from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

from domain.models.trade_plan import MarketSnapshot, SimulationResult, TradePlanDecision
from domain.models.exchange import SellExecutionResult
from app.models.trade_runtime import TradeInfo
from app.bot import ArbBot


def _build_bot_for_execution(wallet_deposit_with_decimals: int, deposit_token_amount):
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        deposit_token_amount=deposit_token_amount,
    )
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        paired_token_decimals=18,
        get_balance=lambda asset: wallet_deposit_with_decimals if asset == "deposit" else 0,
        paired_last=0.0,
        refresh_paired_cache=lambda: None,
    )
    bot.BinanceClient = SimpleNamespace(
        deposit_token_name="USDC",
        get_price=lambda specific_symbol=None: 1.0,
        paired_futures_last=0.0,
        paired_spot_last=0.0,
        deposit_spot_last=0.0,
        refresh_balance_cache=lambda: None,
    )
    bot.TradeLogger = SimpleNamespace(
        log_trade=lambda **kwargs: False,
        last_gas_total_cost=0.0,
    )
    bot.last_vol = 0.0
    bot.last_twap = 0.0
    bot.balance_state = "ok"
    bot.no_wait = False
    return bot


def _dummy_trade_result():
    return (
        TradeInfo(
            deposit_returned=0,
            paired_returned=1 * 10**18,
            realized_price=1.0,
            deposit_receipt={},
            withdraw_receipt={},
        ),
        SellExecutionResult(
            sold=1.0,
            received=1.0,
            sold_asset="THE",
            received_asset="USDC",
            raw=None,
        ),
    )


def _accepted_plan(amount_with_decimals=10**18):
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
        simulation=SimulationResult(
            target_amount_with_decimals=amount_with_decimals,
            sim_amount=amount_with_decimals / 10**18,
            realized_price=1.0,
            deposit_returned=0.0,
            paired_returned=0.0,
            sim_pnl_pct=0.0,
            expected_pnl_gross_usd=0.0,
            latency_risk_bps=0.0,
            latency_risk_usd=0.0,
            expected_pnl_after_costs_usd=0.0,
            trade_amount=amount_with_decimals / 10**18,
            market_sell_quote=None,
        ),
    )


def test_step_does_not_execute_action_when_disabled():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        deposit_token_amount="full",
    )
    bot.rpcClient = SimpleNamespace(
        get_balance=lambda asset: 10 * 10**18 if asset == "deposit" else 0,
    )
    bot.pre_trade_things = lambda: False
    bot.build_trade_plan = lambda _wallet: _accepted_plan()
    bot.long_wait = False
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=0)
    bot.BinanceClient = SimpleNamespace(
        deposit_token_name="USDC",
    )
    bot.execute_trade = lambda _plan: (_ for _ in ()).throw(AssertionError("execute_trade should not be called"))

    bot.step()


def test_step_executes_action_when_enabled():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        deposit_token_amount="full",
        enable_action_execution=True,
    )
    bot.rpcClient = SimpleNamespace(
        get_balance=lambda asset: 10 * 10**18 if asset == "deposit" else 0,
    )
    bot.pre_trade_things = lambda: False
    bot.build_trade_plan = lambda _wallet: _accepted_plan()
    bot.long_wait = False
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=0)
    bot.BinanceClient = SimpleNamespace(
        deposit_token_name="USDC",
    )

    called = {"execute": False}

    def _execute_trade(_plan):
        called["execute"] = True

    bot.execute_trade = _execute_trade

    bot.step()

    assert called["execute"] is True


def test_execute_trade_full_uses_exact_wallet_base_units():
    wallet_wei = 225394050583372959104
    bot = _build_bot_for_execution(wallet_wei, deposit_token_amount="full")
    captured = {}

    def fake_real_trade(amount_with_decimals):
        captured["real_amount"] = amount_with_decimals
        return _dummy_trade_result()

    bot.real_trade = fake_real_trade

    bot.execute_trade(_accepted_plan(wallet_wei))

    assert captured["real_amount"] == wallet_wei
    assert isinstance(captured["real_amount"], int)


def test_execute_trade_fixed_amount_converts_to_integer_base_units():
    wallet_wei = 50 * 10**18
    bot = _build_bot_for_execution(wallet_wei, deposit_token_amount="20.1")
    captured = {}

    def fake_real_trade(amount_with_decimals):
        captured["real_amount"] = amount_with_decimals
        return _dummy_trade_result()

    bot.real_trade = fake_real_trade
    expected_wei = 20100000000000000000
    bot.execute_trade(_accepted_plan(expected_wei))

    assert captured["real_amount"] == expected_wei


def test_execute_trade_propagates_plan_forecast_and_attempt_identity():
    bot = _build_bot_for_execution(10 * 10**18, deposit_token_amount="full")
    runner = SimpleNamespace(
        run=MagicMock(
            return_value=SimpleNamespace(
                new_balance_state=None,
                new_no_wait=None,
            )
        )
    )
    bot.trade_execution_orchestrator = runner
    plan = _accepted_plan(10 * 10**18)
    plan = replace(
        plan,
        attempt_id="attempt-7",
        planning_elapsed_ms=12.5,
        simulation=replace(
            plan.simulation,
            expected_pnl_after_costs_usd=1.2,
            latency_risk_usd=0.3,
            modeled_paired_returned=2.5,
        ),
    )

    bot.execute_trade(plan)

    execution_input = runner.run.call_args.args[0]
    assert execution_input.attempt_id == "attempt-7"
    assert execution_input.planning_elapsed_ms == 12.5
    assert execution_input.expected_cash_pnl_usd == 1.5
    assert execution_input.expected_score_after_risk_usd == 1.2
    assert execution_input.modeled_paired_returned == 2.5


def test_execute_trade_refreshes_balance_caches_before_logging():
    wallet_wei = 10 * 10**18
    bot = _build_bot_for_execution(wallet_wei, deposit_token_amount="full")
    captured = {"cex_refresh": 0, "rpc_refresh": 0, "snapshot": None}

    def cex_refresh():
        captured["cex_refresh"] += 1

    def rpc_refresh():
        captured["rpc_refresh"] += 1

    bot.BinanceClient.refresh_balance_cache = cex_refresh
    bot.rpcClient.refresh_paired_cache = rpc_refresh
    bot.real_trade = lambda _amount: _dummy_trade_result()
    bot.TradeLogger.log_trade = lambda **kwargs: captured.update(snapshot=kwargs.get("balance_snapshot")) or False

    bot.execute_trade(_accepted_plan(wallet_wei))

    assert captured["cex_refresh"] == 1
    assert captured["rpc_refresh"] == 1
    assert captured["snapshot"] is not None


def test_execute_trade_uses_fallback_snapshot_when_refresh_fails():
    wallet_wei = 10 * 10**18
    bot = _build_bot_for_execution(wallet_wei, deposit_token_amount="full")
    captured = {"snapshot": None}

    bot.BinanceClient.paired_futures_last = 1.1
    bot.BinanceClient.paired_spot_last = 2.2
    bot.BinanceClient.deposit_spot_last = 3.3
    bot.rpcClient.paired_last = 4.4

    def cex_refresh_fail():
        raise RuntimeError("cex refresh failed")

    def rpc_refresh_fail():
        raise RuntimeError("rpc refresh failed")

    bot.BinanceClient.refresh_balance_cache = cex_refresh_fail
    bot.rpcClient.refresh_paired_cache = rpc_refresh_fail
    bot.real_trade = lambda _amount: _dummy_trade_result()
    bot.TradeLogger.log_trade = lambda **kwargs: captured.update(snapshot=kwargs.get("balance_snapshot")) or False

    bot.execute_trade(_accepted_plan(wallet_wei))

    snapshot = captured["snapshot"]
    assert snapshot is not None
    assert snapshot.paired_futures == 1.1
    assert snapshot.paired_spot == 2.2
    assert snapshot.deposit_spot == 3.3
    assert snapshot.wallet_paired == 4.4
