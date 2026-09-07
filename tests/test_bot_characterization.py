import time
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.bot import ArbBot
from app.models.deposit_ratio import DepositRatioSnapshot
from app.ports.rpc_models import ExcessDepositTransferExecutionResult
from app.services.orphan_spot_cleanup_orchestrator import OrphanSpotCleanupResult
from domain.models.exchange import WithdrawDecision


def _make_sleep_scheduler():
    sleep_mock = MagicMock()
    scheduler = SimpleNamespace(sleep_stepped=sleep_mock)
    return scheduler, sleep_mock


def test_step_sets_long_wait_when_planning_raises():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(enable_action_execution=True)
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=0.0)
    bot._run_capital_control = lambda: None
    bot.long_wait = False
    bot.pre_trade_things = lambda: False
    bot.rpcClient = SimpleNamespace(get_balance=lambda asset: 10 if asset == "deposit" else 0)
    bot.build_trade_plan = lambda _amount: (_ for _ in ()).throw(RuntimeError("planner failed"))
    bot.execute_trade = lambda _plan: (_ for _ in ()).throw(AssertionError("must not execute"))
    bot.BinanceClient = SimpleNamespace(deposit_token_name="USDC")

    bot.step()

    assert bot.long_wait is True


def test_run_capital_control_refreshes_policy_and_marks_changed_after_money_move():
    policy = SimpleNamespace(check_for_updates=MagicMock(return_value=True))
    bot = ArbBot.__new__(ArbBot)
    bot.capital_policy = policy
    bot.balance_state = "ok"
    bot._run_hourly_capital_sync = MagicMock(return_value=SimpleNamespace(submitted=True))

    bot._run_capital_control()

    policy.check_for_updates.assert_called_once_with()
    bot._run_hourly_capital_sync.assert_called_once_with()
    assert bot.balance_state == "changed"


def test_run_capital_control_skips_full_sync_inside_min_interval_without_policy_update():
    policy = SimpleNamespace(check_for_updates=MagicMock(return_value=False))
    bot = ArbBot.__new__(ArbBot)
    bot.capital_policy = policy
    bot._last_capital_sync_time = time.time()
    bot._run_hourly_capital_sync = MagicMock()

    bot._run_capital_control()

    policy.check_for_updates.assert_called_once_with()
    bot._run_hourly_capital_sync.assert_not_called()


def test_run_capital_control_runs_full_sync_when_min_interval_elapsed():
    policy = SimpleNamespace(check_for_updates=MagicMock(return_value=False))
    bot = ArbBot.__new__(ArbBot)
    bot.capital_policy = policy
    bot._last_capital_sync_time = time.time() - (20 * 60 + 1)
    bot._run_hourly_capital_sync = MagicMock(return_value=SimpleNamespace(submitted=False))

    bot._run_capital_control()

    policy.check_for_updates.assert_called_once_with()
    bot._run_hourly_capital_sync.assert_called_once_with()


def test_run_capital_control_runs_full_sync_immediately_when_policy_changes():
    policy = SimpleNamespace(check_for_updates=MagicMock(return_value=True))
    bot = ArbBot.__new__(ArbBot)
    bot.capital_policy = policy
    bot._last_capital_sync_time = time.time()
    bot._run_hourly_capital_sync = MagicMock(return_value=SimpleNamespace(submitted=False))

    bot._run_capital_control()

    policy.check_for_updates.assert_called_once_with()
    bot._run_hourly_capital_sync.assert_called_once_with()


def test_sleep_with_capital_control_runs_heartbeat_syncs():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(interval=60.0)
    bot.stop_event = threading.Event()
    scheduler, sleep_mock = _make_sleep_scheduler()
    bot.scheduler = scheduler
    bot._run_capital_control = MagicMock()

    bot._sleep_with_capital_control(150.0)

    assert [call.args[0] for call in sleep_mock.call_args_list] == [60.0, 60.0, 30.0]
    assert all(call.args[1] is bot.stop_event for call in sleep_mock.call_args_list)
    assert bot._run_capital_control.call_count == 3


def test_sleep_with_capital_control_stops_immediately_when_stop_requested():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(interval=60.0)
    bot.stop_event = threading.Event()
    bot.stop_event.set()
    scheduler, sleep_mock = _make_sleep_scheduler()
    bot.scheduler = scheduler
    bot._run_capital_control = MagicMock()

    bot._sleep_with_capital_control(150.0)

    sleep_mock.assert_not_called()
    bot._run_capital_control.assert_not_called()


def test_pre_trade_recovers_from_failed_balance_state_via_rebalance():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(
        deposit_ratio_thershold=0.98,
        enable_deposit_ratio_check_logging=False,
    )
    bot.capital_policy = SimpleNamespace(check_for_updates=lambda: False)
    bot._run_volatility_gate = lambda: False
    bot.get_current_deposit_ratio_snapshot = lambda: DepositRatioSnapshot(
        deposit_ratio=0.5,
        vault_deposit_amount=100.0,
        vault_paired_amount=0.0,
        paired_price_in_deposit=1.0,
    )
    bot._ensure_wallet_deposit_minimum = lambda: False
    bot.balance_state = False
    bot.long_wait = False
    bot.rebalance = MagicMock(return_value=True)

    should_stop = bot.pre_trade_things()

    assert should_stop is False
    assert bot.long_wait is True
    assert bot.balance_state == "ok"
    bot.rebalance.assert_called_once_with()


def test_try_recover_unhealthy_balance_state_stops_when_rebalance_returns_false():
    bot = ArbBot.__new__(ArbBot)
    bot.balance_state = False
    bot.long_wait = False
    bot.rebalance = MagicMock(return_value=False)

    should_stop = bot._try_recover_unhealthy_balance_state()

    assert should_stop is True
    assert bot.long_wait is True
    assert bot.balance_state is False
    bot.rebalance.assert_called_once_with()


def test_try_recover_unhealthy_balance_state_stops_when_rebalance_raises():
    bot = ArbBot.__new__(ArbBot)
    bot.balance_state = False
    bot.long_wait = False
    bot.rebalance = MagicMock(side_effect=RuntimeError("boom"))

    should_stop = bot._try_recover_unhealthy_balance_state()

    assert should_stop is True
    assert bot.long_wait is True
    assert bot.balance_state is False
    bot.rebalance.assert_called_once_with()


def test_orphan_spot_cleanup_skips_non_theusdt_symbols():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(symbol="THEBNB")
    bot.orphan_spot_cleanup_orchestrator = SimpleNamespace(
        run=MagicMock(side_effect=AssertionError("cleanup should not run"))
    )

    assert bot._run_orphan_spot_cleanup() is False


def test_orphan_spot_cleanup_applies_wait_flags_for_theusdt():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(symbol="THEUSDT")
    bot.exchange = SimpleNamespace()
    bot.short_wait = False
    bot.long_wait = True
    bot.no_wait = False
    bot.balance_state = "ok"
    bot.orphan_spot_cleanup_orchestrator = SimpleNamespace(
        exchange=None,
        run=MagicMock(
            return_value=OrphanSpotCleanupResult(
                action="track",
                reason="first_seen",
                submitted=False,
                should_stop=True,
                set_short_wait=True,
                set_long_wait=False,
                set_no_wait=None,
                new_balance_state=None,
                quantity=1000.0,
                notional_usd=50.0,
            )
        ),
    )

    assert bot._run_orphan_spot_cleanup() is True
    assert bot.short_wait is True
    assert bot.long_wait is False
    assert bot.no_wait is False
    bot.orphan_spot_cleanup_orchestrator.run.assert_called_once_with(enabled=True)


def test_ensure_wallet_deposit_minimum_forces_reset_retry_when_lp_exists():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(test_deposit_token_amount=1.0)
    bot.exchange = SimpleNamespace(deposit_token_name="USDC")
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        get_balance=lambda asset: int(0.2 * 10**18) if asset == "deposit" else int(1 * 10**18),
    )
    bot.balance_state = "ok"
    bot.no_wait = False
    bot.long_wait = True

    should_stop = bot._ensure_wallet_deposit_minimum()

    assert should_stop is True
    assert bot.balance_state == "changed"
    assert bot.no_wait is True
    assert bot.long_wait is False


def test_ensure_wallet_deposit_minimum_sets_long_wait_when_no_lp():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(test_deposit_token_amount=1.0)
    bot.exchange = SimpleNamespace(deposit_token_name="USDC")
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=18,
        get_balance=lambda asset: int(0.2 * 10**18) if asset == "deposit" else 0,
    )
    bot.balance_state = "ok"
    bot.no_wait = False
    bot.long_wait = False

    should_stop = bot._ensure_wallet_deposit_minimum()

    assert should_stop is True
    assert bot.balance_state == "ok"
    assert bot.no_wait is False
    assert bot.long_wait is True


def test_hourly_capital_sync_sends_excess_with_none_price_for_stable_deposit():
    bot = ArbBot.__new__(ArbBot)
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=1000.0)
    bot.exchange = SimpleNamespace(
        deposit_token_name="USDC",
        get_token_price_usd=lambda token_name: 1.0,
        withdraw_for_policy_sync=MagicMock(),
    )
    transfer_result = ExcessDepositTransferExecutionResult(
        action="send",
        reason="ok",
        submitted=True,
        amount_with_decimals=700 * 10**6,
        sent_usd=700.0,
        wallet_usd=1700.0,
        effective_max_usd=1000.0,
        threshold_usd=495.0,
        token_price_usd=1.0,
    )
    execute_excess = MagicMock(return_value=transfer_result)
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=6,
        get_balance=lambda asset: 1700 * 10**6 if asset == "deposit" else 0,
        execute_excess_deposit_transfer=execute_excess,
    )

    bot._run_hourly_capital_sync()

    execute_excess.assert_called_once_with(
        max_deposit_amnt=1000.0,
        deposit_token_price_usd=None,
        threshold_usd=495.0,
        flush_tail_below_threshold=True,
    )
    bot.exchange.withdraw_for_policy_sync.assert_not_called()


def test_hourly_capital_sync_withdraws_when_wallet_below_target():
    bot = ArbBot.__new__(ArbBot)
    bot.capital_policy = SimpleNamespace(max_deposit_amnt=1000.0)
    decision = WithdrawDecision("withdraw", "ok", 300.0, 300.0)
    execute_withdraw = MagicMock(
        return_value={
            "action": "withdraw",
            "reason": "ok",
            "token_amount": 300.0,
            "usd_amount": 300.0,
        }
    )
    bot.exchange = SimpleNamespace(
        deposit_token_name="USDT",
        get_token_price_usd=lambda token_name: 1.0,
        plan_policy_sync_withdraw=MagicMock(return_value=decision),
        execute_policy_sync_withdraw=execute_withdraw,
    )
    bot.rpcClient = SimpleNamespace(
        deposit_token_decimals=6,
        get_balance=lambda asset: 400 * 10**6 if asset == "deposit" else 0,
        execute_excess_deposit_transfer=MagicMock(),
    )

    bot._run_hourly_capital_sync()

    bot.exchange.plan_policy_sync_withdraw.assert_called_once_with(
        deposit_or_paired="deposit",
        wallet_balance=400.0,
        target_usd=1000.0,
        deadband_usd=495.0,
        min_withdraw_usd=495.0,
    )
    execute_withdraw.assert_called_once_with(
        decision,
        retain_until_destination=False,
    )
    bot.rpcClient.execute_excess_deposit_transfer.assert_not_called()


def test_get_more_gas_if_needed_withdraws_existing_exchange_gas_without_buy():
    bot = ArbBot.__new__(ArbBot)
    bot.config = SimpleNamespace(network="BSC")
    scheduler, sleep_mock = _make_sleep_scheduler()
    bot.scheduler = scheduler
    bot.stop_event = object()
    bot.rpcClient = SimpleNamespace(get_native_gas_balance=lambda: int(0.0001 * 10**18))

    deal_on_exchange = MagicMock()
    withdraw_asset = MagicMock()

    def _get_balance(deposit_or_paired=None, spot_or_futures="spot", specific_symbol=None):
        if specific_symbol == "BNB":
            return 0.05
        if specific_symbol == "USDT":
            return 0.0
        if specific_symbol == "USDC":
            return 0.0
        return 0.0

    bot.exchange = SimpleNamespace(
        get_price=lambda specific_symbol=None: 300.0 if specific_symbol == "BNBUSDT" else 1.0,
        get_balance=_get_balance,
        deal_on_exchange=deal_on_exchange,
        withdraw_asset=withdraw_asset,
    )

    bot.get_more_gas_if_needed()

    deal_on_exchange.assert_not_called()
    withdraw_asset.assert_called_once_with(coin="BNB", amount=0.0284)
    sleep_mock.assert_called_once_with(120, bot.stop_event)


def test_run_forever_stops_price_stream_when_stop_event_already_set():
    bot = ArbBot.__new__(ArbBot)
    bot.stop_event = threading.Event()
    bot.stop_event.set()
    bot.price_stream = SimpleNamespace(stop=MagicMock())
    bot.scheduler = SimpleNamespace(
        regular_delay=MagicMock(side_effect=AssertionError("regular_delay should not run"))
    )
    bot.no_wait = False
    bot.long_wait = False
    bot.short_wait = False
    bot.step = MagicMock(side_effect=AssertionError("step should not run"))

    bot.run_forever()

    bot.price_stream.stop.assert_called_once_with()
