from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.bot import ArbBot


def _config():
    return SimpleNamespace(
        additional_pair=None,
        symbol="THEUSDC",
        max_deposit_amnt=1000.0,
        capital_sync_deadband_usd=321.0,
        min_deposit_wallet_to_rebalance=1.0,
        min_paired_pct_binance=0.01,
        test_deposit_token_amount=0.01,
    )


def _runtime_deps():
    rpc = SimpleNamespace(
        deposit_token_decimals=18,
        paired_token_decimals=18,
    )
    exchange = SimpleNamespace(
        deposit_token_name="USDC",
        paired_token_name="THE",
    )
    price_stream = SimpleNamespace(stop=MagicMock())
    vol_service = SimpleNamespace()
    trade_logger = SimpleNamespace(last_gas_total_cost=0.0)
    scheduler = SimpleNamespace(
        regular_delay=MagicMock(return_value=(False, False)),
        sleep_stepped=MagicMock(),
    )
    return rpc, exchange, price_stream, vol_service, trade_logger, scheduler


@pytest.mark.parametrize("exchange_alias", ["BinanceClient", "binance"])
def test_init_wires_services_and_skips_reset_when_initial_reset_false(monkeypatch, exchange_alias):
    discover_mock = MagicMock()
    reset_mock = MagicMock(return_value="ok")
    monkeypatch.setattr(ArbBot, "_discover_vault_slots", discover_mock)
    monkeypatch.setattr(ArbBot, "reset_state", reset_mock)

    rpc, exchange, price_stream, vol_service, trade_logger, scheduler = _runtime_deps()
    bot = ArbBot(
        config=_config(),
        rpcClient=rpc,
        exchange_service=exchange,
        price_stream=price_stream,
        vol_service=vol_service,
        TradeLogger=trade_logger,
        scheduler=scheduler,
        initial_reset=False,
    )

    assert bot.exchange is exchange
    assert bot.sell_plan_executor.exchange_client is exchange
    assert hasattr(bot, "run_forever_orchestrator")
    assert hasattr(bot, "trade_plan_orchestrator")
    assert hasattr(bot, "gas_topup_orchestrator")
    assert bot.capital_sync_orchestrator.deadband_usd == 321.0
    discover_mock.assert_called_once()
    reset_mock.assert_not_called()

    exchange_services = [
        bot.capital_sync_action_service,
        bot.capital_sync_orchestrator,
        bot.reserve_state_orchestrator,
        bot.lp_unwind_action_service,
        bot.lp_unwind_orchestrator,
        bot.spot_hedge_action_service,
        bot.spot_hedge_orchestrator,
        bot.orphan_spot_cleanup_orchestrator,
        bot.rebalance_action_service,
        bot.trade_plan_orchestrator,
        bot.trade_execution_action_service,
        bot.gas_topup_action_service,
        bot.gas_topup_orchestrator,
    ]
    replacement = SimpleNamespace(deposit_token_name="USDC")
    setattr(bot, exchange_alias, replacement)

    assert bot.exchange is replacement
    assert bot.BinanceClient is replacement
    assert bot.binance is replacement
    assert bot.sell_plan_executor.exchange_client is replacement
    assert all(service.exchange is replacement for service in exchange_services)


def test_init_runs_initial_reset_when_enabled(monkeypatch):
    discover_mock = MagicMock()
    reset_mock = MagicMock(return_value="ok")
    monkeypatch.setattr(ArbBot, "_discover_vault_slots", discover_mock)
    monkeypatch.setattr(ArbBot, "reset_state", reset_mock)

    rpc, exchange, price_stream, vol_service, trade_logger, scheduler = _runtime_deps()
    _ = ArbBot(
        config=_config(),
        rpcClient=rpc,
        exchange_service=exchange,
        price_stream=price_stream,
        vol_service=vol_service,
        TradeLogger=trade_logger,
        scheduler=scheduler,
        initial_reset=True,
    )

    discover_mock.assert_called_once()
    reset_mock.assert_called_once()
