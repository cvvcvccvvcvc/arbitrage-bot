import time
import os
import sys
from types import SimpleNamespace

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.plan_types import MarketSnapshot, TradePlanDecision
from core.types import TradeInfo
from infra.bot import ArbBot


def _build_bot_for_execution(wallet_deposit_with_decimals: int, deposit_token_amount):
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        deposit_token_amount=deposit_token_amount,
    )
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        paired_token_decimals=18,
        get_balance=lambda asset: wallet_deposit_with_decimals if asset == "deposit" else 0,
    )
    bot.BinanceClient = SimpleNamespace(
        deposit_token_name="USDC",
        get_price=lambda specific_symbol=None: 1.0,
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
            paired_returned=0,
            realized_price=1.0,
            deposit_receipt={},
            withdraw_receipt={},
        ),
        {"sold": 0.0, "received": 0.0},
    )


def _accepted_plan():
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
    bot._last_reserve_adjustment_time = time.time()
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=0)
    bot.BinanceClient = SimpleNamespace(
        deposit_token_name="USDC",
    )
    bot.execute_trade = lambda _plan: (_ for _ in ()).throw(AssertionError("execute_trade should not be called"))

    bot.step()


def test_execute_trade_full_uses_exact_wallet_base_units():
    wallet_wei = 225394050583372959104
    bot = _build_bot_for_execution(wallet_wei, deposit_token_amount="full")
    captured = {}

    def fake_real_trade(amount_with_decimals):
        captured["real_amount"] = amount_with_decimals
        return _dummy_trade_result()

    bot.real_trade = fake_real_trade

    bot.execute_trade(_accepted_plan())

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

    bot.execute_trade(_accepted_plan())

    expected_wei = 20100000000000000000
    assert captured["real_amount"] == expected_wei

