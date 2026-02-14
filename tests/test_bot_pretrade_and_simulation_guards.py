import time
import os
import sys
from types import SimpleNamespace

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from infra.bot import ArbBot


def test_pre_trade_skip_vol_check_bypasses_volatility_gate():
    bot = ArbBot.__new__(ArbBot)
    bot.price_stream = SimpleNamespace(ensure_running=lambda: None)
    bot.capital_policy = SimpleNamespace(check_for_updates=lambda: False)
    bot.scheduler = SimpleNamespace(sleep_steped=lambda *_args, **_kwargs: None)
    bot.stop_event = object()

    # Volatility compute must never be called when skip_vol_check is enabled.
    bot.vol_service = SimpleNamespace(
        compute=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("vol_service.compute should not be called")
        )
    )

    bot.config = SimpleNamespace(
        skip_vol_check=True,
        deposit_ratio_thershold=0.98,
        test_deposit_token_amount=0.01,
        zero_discrep_counter_need=3,
        discrepancy_global_threshold=0.4,
    )

    bot.first_step = True
    bot.last_vol = 123.0
    bot.last_twap = 456.0
    bot.balance_state = "ok"
    bot.zero_discrep_counter = 0
    bot.long_wait = False

    bot.get_current_deposit_ratio = lambda: 0.5
    bot.reset_state = lambda: "ok"
    bot.check_trading_possibility = lambda _pool_price, _binance_price: 1.0

    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        get_balance=lambda asset: 2 * 10**18 if asset == "deposit" else 0,
        get_price=lambda: 1.0,
    )
    bot.BinanceClient = SimpleNamespace(
        deposit_token_name="USDC",
        symbol="THEUSDC",
        get_price=lambda *_args, **_kwargs: 1.01,
    )

    stop, discrepancy = bot.pre_trade_things()

    assert stop is False
    assert discrepancy == 1.0
    assert bot.first_step is False
    assert bot.last_vol == 0.0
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
