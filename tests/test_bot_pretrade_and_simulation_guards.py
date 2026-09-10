import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.bot import ArbBot
from domain.models.exchange import MarketSellQuote
from domain.models.vault import VaultPlanningSnapshot


def _market_quote(quantity: float, price: float = 1.01) -> MarketSellQuote:
    qty = Decimal(str(quantity))
    bid = Decimal(str(price))
    gross = qty * bid
    rate = Decimal("0.001")
    fee = gross * rate
    return MarketSellQuote(
        executable_quantity=qty,
        best_bid_price=bid,
        vwap_price=bid,
        gross_quote=gross,
        commission_rate=rate,
        expected_commission=fee,
        net_quote=gross - fee,
        depth_cost_bps=Decimal("0"),
        levels_consumed=1,
        commission_discount_applied=False,
    )


def test_pre_trade_skip_vol_check_bypasses_volatility_gate():
    bot = ArbBot.__new__(ArbBot)
    bot.price_stream = SimpleNamespace(ensure_running=lambda: None)
    bot.capital_policy = SimpleNamespace(
        check_for_updates=lambda: False,
        max_deposit_amnt=1000.0,
    )
    bot.scheduler = SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None)
    bot.stop_event = object()

    # Volatility compute must never be called when skip_vol_check is enabled.
    bot.vol_service = SimpleNamespace(
        compute=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("vol_service.compute should not be called")
        )
    )

    bot.config = SimpleNamespace(
        skip_vol_check=True,
        test_deposit_token_amount=0.01,
        discrepancy_global_threshold=0.4,
    )

    bot.first_step = True
    bot.last_vol = 123.0
    bot.last_twap = 456.0
    bot.balance_state = "ok"
    bot.long_wait = False

    bot.deposit_ratio_check_logger = SimpleNamespace(log_check=lambda **_kwargs: None)
    bot.reset_state = lambda: "ok"
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        get_balance=lambda asset: 2 * 10**18 if asset == "deposit" else 0,
        get_price=lambda: 1.0,
        get_total_amounts_in_vault=lambda: (50.0, 50.0),
    )
    bot.BinanceClient = SimpleNamespace(
        deposit_token_name="USDC",
        symbol="THEUSDC",
        get_price=lambda *_args, **_kwargs: 1.01,
    )

    stop = bot.pre_trade_things()

    assert stop is False
    assert bot.first_step is False
    assert bot.last_vol == 0.0
    assert bot.last_twap == 0.0


def test_run_volatility_gate_ensures_price_stream_when_gate_enabled():
    bot = ArbBot.__new__(ArbBot)
    ensure_running = MagicMock()
    bot.price_stream = SimpleNamespace(ensure_running=ensure_running)
    bot.vol_service = SimpleNamespace(compute=lambda *_args, **_kwargs: (1.0, 100.0))
    bot.scheduler = SimpleNamespace(sleep_stepped=lambda *_args, **_kwargs: None)
    bot.stop_event = object()
    bot.exchange = SimpleNamespace(get_price=lambda: 1.0)
    bot.config = SimpleNamespace(
        skip_vol_check=False,
        vol_window_seconds=600,
        twap_period=300,
        vol_threshold=2.2,
        twap_drawdown_limit=-0.005,
    )
    bot.additional_pair = "ETHUSDT"
    bot.first_step = False
    bot.last_vol = 0.0
    bot.last_twap = 0.0

    should_skip = bot._run_volatility_gate()

    ensure_running.assert_called_once_with()
    assert should_skip is False
    assert bot.last_vol == 1.0
    assert bot.last_twap == 0.0


def test_ensure_vault_slots_ready_retries_discovery_after_interval():
    bot = ArbBot.__new__(ArbBot)
    bot._supply_slot = None
    bot._balance_slot = None
    bot._slot_rediscovery_interval_sec = 300
    bot._last_slot_discovery_attempt = time.time() - 600

    calls = {"discover": 0}

    def _discover():
        calls["discover"] += 1
        bot._supply_slot = 2
        bot._balance_slot = 0
        bot._last_slot_discovery_attempt = time.time()

    bot._discover_vault_slots = _discover

    assert bot._ensure_vault_slots_ready() is True
    assert calls["discover"] == 1


def test_ensure_vault_slots_ready_retries_immediately_after_low_balance_recovery():
    bot = ArbBot.__new__(ArbBot)
    bot._supply_slot = None
    bot._balance_slot = None
    bot._slot_rediscovery_interval_sec = 300
    bot._last_slot_discovery_attempt = time.time()
    bot.config = SimpleNamespace(test_deposit_token_amount=0.01)
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        get_balance=lambda asset: int(0.02 * 10**18) if asset == "deposit" else 0,
    )
    bot.rpc_simulation_service = SimpleNamespace(
        slot_discovery_blocked_by_low_balance=True
    )

    calls = {"discover": 0}

    def _discover():
        calls["discover"] += 1
        bot._supply_slot = 2
        bot._balance_slot = 0
        bot._last_slot_discovery_attempt = time.time()
        bot.rpc_simulation_service.slot_discovery_blocked_by_low_balance = False

    bot._discover_vault_slots = _discover

    assert bot._ensure_vault_slots_ready() is True
    assert calls["discover"] == 1


def test_measure_deposit_ratio_for_pre_trade_logs_snapshot():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        symbol="THEUSDT",
    )
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=1500.0)
    bot.rpcClient = SimpleNamespace(
        get_total_amounts_in_vault=lambda: (75.0, 25.0),
    )
    bot.exchange = SimpleNamespace(get_price=lambda: 2.0)
    bot.deposit_ratio_check_logger = SimpleNamespace(log_check=MagicMock())

    ratio = bot._measure_deposit_ratio_for_pre_trade()

    assert ratio == 0.6
    bot.deposit_ratio_check_logger.log_check.assert_called_once_with(
        deposit_ratio=0.6,
        vault_deposit_amount=75.0,
        vault_paired_amount=25.0,
        paired_price_in_deposit=2.0,
        capital_target=1500.0,
    )


def test_optimal_ratio_observation_reuses_pinned_vault_valuation_snapshot():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        symbol="SUSDC",
        deposit_token_amount="optimal",
    )
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=1000.0)
    vault_snapshot = VaultPlanningSnapshot(
        block_number=123,
        oracle_config_block=120,
        vault_deposit_amount=90.0,
        vault_paired_amount=100.0,
        pool_spot_price=0.1,
        spot_tick_price=0.1,
        twap_price=0.11,
        aux_twap_price=0.09,
        valuation_price=0.11,
        twap_period=1200,
        aux_twap_period=60,
        captured_at_monotonic=1.0,
    )
    bot.rpcClient = SimpleNamespace(
        get_vault_planning_snapshot=MagicMock(return_value=vault_snapshot),
    )
    bot.exchange = SimpleNamespace(
        get_price=MagicMock(
            side_effect=AssertionError("external price must not replace pool snapshot")
        )
    )
    bot.deposit_ratio_check_logger = SimpleNamespace(log_check=MagicMock())

    ratio = bot._measure_deposit_ratio_for_pre_trade()

    assert ratio == pytest.approx(0.9)
    assert bot._latest_vault_snapshot.vault_valuation_price == 0.11
    bot.exchange.get_price.assert_not_called()
    bot.deposit_ratio_check_logger.log_check.assert_called_once_with(
        deposit_ratio=pytest.approx(0.9),
        vault_deposit_amount=90.0,
        vault_paired_amount=100.0,
        paired_price_in_deposit=0.1,
        capital_target=1000.0,
        vault_valuation_price=0.11,
        block_number=123,
    )


def test_measure_deposit_ratio_for_pre_trade_skips_logging_when_disabled():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        symbol="THEUSDT",
        enable_deposit_ratio_check_logging=False,
    )
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=1500.0)
    bot.rpcClient = SimpleNamespace(
        get_total_amounts_in_vault=lambda: (75.0, 25.0),
    )
    bot.exchange = SimpleNamespace(get_price=lambda: 2.0)
    bot.deposit_ratio_check_logger = SimpleNamespace(log_check=MagicMock())

    ratio = bot._measure_deposit_ratio_for_pre_trade()

    assert ratio == 0.6
    bot.deposit_ratio_check_logger.log_check.assert_not_called()


def _build_bot_for_plan_test():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        discrepancy_global_threshold=0.4,
        min_expected_pnl=0.1,
        test_deposit_token_amount=0.01,
        deposit_token_amount="full",
    )
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        get_price=lambda: 1.0,
    )
    bot.BinanceClient = SimpleNamespace(
        taker_fee=0.001,
        deposit_token_name="USDC",
        additional_pair=False,
        get_price=lambda specific_symbol=None: 1.01 if specific_symbol is None else 1.0,
        get_best_bid_price=lambda: 1.01,
        get_market_sell_quote=lambda quantity: _market_quote(quantity),
        get_token_price_usd=lambda token_name: 1.0,
    )
    bot.TradeLogger = SimpleNamespace(last_gas_total_cost=0.0)
    bot.last_twap = 0.0
    return bot


def test_build_trade_plan_rejects_negative_discrepancy_without_simulation():
    bot = _build_bot_for_plan_test()
    bot.BinanceClient.get_best_bid_price = lambda: 0.99

    called = {"simulate": False}

    def fake_simulate_trade(_amount):
        called["simulate"] = True
        return 1.0, 0.0, 0.0

    bot.simulate_trade = fake_simulate_trade

    decision = bot.build_trade_plan(wallet_deposit_with_decimals=10 * 10**18)

    assert decision.accepted is False
    assert decision.skip_reason == "below_discrepancy_threshold"
    assert decision.market.signed_discrepancy_vs_spot < 0
    assert called["simulate"] is False


def test_build_trade_plan_rejects_when_exact_pnl_below_min():
    bot = _build_bot_for_plan_test()

    # Positive entry discrepancy so we reach simulation.
    bot.simulate_trade = lambda _amount: (1.0, 9.9, 0.05)

    decision = bot.build_trade_plan(wallet_deposit_with_decimals=10 * 10**18)

    assert decision.accepted is False
    assert decision.skip_reason == "below_min_expected_pnl"
    assert decision.simulation is not None


def test_build_trade_plan_simulates_and_values_full_wallet_balance():
    bot = _build_bot_for_plan_test()
    bot.config.min_expected_pnl = 0.0

    captured = {}

    def fake_simulate_trade(amount_with_decimals):
        captured["sim_amount_with_decimals"] = amount_with_decimals
        # Nice outcome: almost all returned in deposit + enough paired for profit.
        return 1.0, 18.0, 2.0

    bot.simulate_trade = fake_simulate_trade

    wallet_balance_with_decimals = 20 * 10**18
    decision = bot.build_trade_plan(wallet_deposit_with_decimals=wallet_balance_with_decimals)

    assert decision.accepted is True
    assert captured["sim_amount_with_decimals"] == wallet_balance_with_decimals - 1
    assert decision.simulation is not None
    assert decision.simulation.trade_amount == 20.0
