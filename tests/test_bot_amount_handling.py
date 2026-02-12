import time
import os
import sys
from types import SimpleNamespace

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.types import TradeInfo
from infra.bot import ArbBot


def _build_bot_for_step(wallet_deposit_with_decimals: int, deposit_token_amount):
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        deposit_token_amount=deposit_token_amount,
        min_expected_pnl=0.0,
    )
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        paired_token_decimals=18,
        get_balance=lambda asset: wallet_deposit_with_decimals if asset == "deposit" else 0,
    )
    bot.BinanceClient = SimpleNamespace(
        get_price=lambda specific_symbol=None: 1.0,
        deposit_token_name="USDC",
    )
    bot.TradeLogger = SimpleNamespace(
        log_trade=lambda **kwargs: False,
        last_gas_total_cost=0.0,
    )
    bot.pre_trade_things = lambda: (False, 1.0)
    bot._last_reserve_adjustment_time = time.time()  # skip periodic reserve adjustment in tests
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=0)
    bot.long_wait = False
    bot.short_wait = False
    bot.no_wait = False
    bot.balance_state = "ok"
    bot.last_vol = 0.0
    bot.last_twap = 0.0
    return bot


def _dummy_trade_result():
    return (
        TradeInfo(
            deposit_returned=0,
            paired_returned=0,
            realized_price=1.0,
            deposit_receipt={},
            withdraw_receipt={},
        ),
        {"sold": 0.0, "received": 0.0},
    )


def test_step_full_uses_exact_wallet_base_units_for_simulation_and_trade():
    # This value is known to drift if converted int->float->int via /1e18 and *1e18.
    wallet_wei = 225394050583372959104
    bot = _build_bot_for_step(wallet_wei, deposit_token_amount="full")

    captured = {}

    def fake_simulate_trade(amount_with_decimals, _binance_price):
        captured["sim_amount"] = amount_with_decimals
        return 1.0

    def fake_real_trade(amount_with_decimals):
        captured["real_amount"] = amount_with_decimals
        return _dummy_trade_result()

    bot.simulate_trade = fake_simulate_trade
    bot.real_trade = fake_real_trade

    bot.step()

    assert captured["sim_amount"] == wallet_wei
    assert captured["real_amount"] == wallet_wei
    assert isinstance(captured["sim_amount"], int)


def test_step_fixed_amount_skips_when_wallet_is_insufficient():
    wallet_wei = 10 * 10**18
    bot = _build_bot_for_step(wallet_wei, deposit_token_amount="20")

    called = {"simulate": False, "trade": False}

    def fake_simulate_trade(*_args, **_kwargs):
        called["simulate"] = True
        return 1.0

    def fake_real_trade(*_args, **_kwargs):
        called["trade"] = True
        return _dummy_trade_result()

    bot.simulate_trade = fake_simulate_trade
    bot.real_trade = fake_real_trade

    bot.step()

    assert bot.long_wait is True
    assert called["simulate"] is False
    assert called["trade"] is False


def test_step_fixed_amount_converts_to_integer_base_units():
    wallet_wei = 50 * 10**18
    bot = _build_bot_for_step(wallet_wei, deposit_token_amount="20.1")

    captured = {}

    def fake_simulate_trade(amount_with_decimals, _binance_price):
        captured["sim_amount"] = amount_with_decimals
        return 1.0

    def fake_real_trade(amount_with_decimals):
        captured["real_amount"] = amount_with_decimals
        return _dummy_trade_result()

    bot.simulate_trade = fake_simulate_trade
    bot.real_trade = fake_real_trade

    bot.step()

    expected_wei = 20100000000000000000
    assert captured["sim_amount"] == expected_wei
    assert captured["real_amount"] == expected_wei
