"""
Runtime wiring helpers for ArbBot initialization.
"""

from adapters.chain.evm.rpc_simulation_service import RpcSimulationService
from app.services.capital_sync_action_service import CapitalSyncActionService
from app.services.capital_sync_orchestrator import CapitalSyncOrchestrator
from app.services.gas_topup_action_service import GasTopUpActionService
from app.services.gas_topup_orchestrator import GasTopUpOrchestrator
from app.services.lp_unwind_action_service import LpUnwindActionService
from app.services.lp_unwind_orchestrator import LpUnwindOrchestrator
from app.services.orphan_spot_cleanup_orchestrator import OrphanSpotCleanupOrchestrator
from app.services.rebalance_action_service import RebalanceActionService
from app.services.run_forever_orchestrator import RunForeverOrchestrator
from app.services.reset_state_action_service import ResetStateActionService
from app.services.reserve_recovery_action_service import ReserveRecoveryActionService
from app.services.reserve_state_orchestrator import ReserveStateOrchestrator
from app.services.spot_hedge_action_service import SpotHedgeActionService
from app.services.spot_hedge_orchestrator import SpotHedgeOrchestrator
from app.services.token_price_resolver import TokenPriceResolver
from app.services.trade_execution_action_service import TradeExecutionActionService
from app.services.trade_execution_orchestrator import TradeExecutionOrchestrator
from app.services.trade_plan_orchestrator import TradePlanOrchestrator
from app.services.trading_step_orchestrator import TradingStepOrchestrator
from app.services.unhealthy_balance_recovery_action_service import (
    UnhealthyBalanceRecoveryActionService,
)
from app.services.vault_simulation_orchestrator import VaultSimulationOrchestrator
from app.services.volatility_gate_orchestrator import VolatilityGateOrchestrator
from app.services.wallet_minimum_action_service import WalletMinimumActionService


def resolve_exchange_service(*, exchange_service, binance_service, BinanceClient):
    if exchange_service is not None:
        return exchange_service
    if binance_service is not None:
        return binance_service
    if BinanceClient is not None:
        return BinanceClient
    raise ValueError("exchange_service is required")


def validate_runtime_dependencies(*, price_stream, vol_service, TradeLogger, scheduler) -> None:
    if price_stream is None or vol_service is None or TradeLogger is None or scheduler is None:
        raise ValueError("price_stream, vol_service, TradeLogger, and scheduler are required")


def init_runtime_state(*, bot, slot_rediscovery_interval_sec: int, slot_scan_max: int) -> None:
    bot.balance_state = None
    bot.zero_discrep_counter = 0
    bot.long_wait = False
    bot.short_wait = False
    bot.no_wait = False
    bot.first_step = True

    bot._last_reserve_adjustment_time = 0.0
    bot._last_capital_sync_time = 0.0
    bot.last_vol = 0.0
    bot.last_twap = 0.0

    bot._last_slot_discovery_attempt = 0.0
    bot._slot_rediscovery_interval_sec = slot_rediscovery_interval_sec
    bot._slot_scan_max = slot_scan_max
    bot._supply_slot = None
    bot._balance_slot = None


def wire_runtime_services(
    *,
    bot,
    capital_sync_deadband_usd: float,
    rebalance_retry_sleep_sec: int,
    min_lp_balance_with_decimals: float,
    gas_post_withdraw_sleep_sec: int,
    gas_threshold_default_usd: float,
    gas_threshold_sonic_usd: float,
    gas_purchase_usd: float,
    gas_withdraw_share: float,
) -> None:
    bot.rpc_simulation_service = RpcSimulationService(
        rpc=bot.rpcClient,
        slot_scan_max=bot._slot_scan_max,
    )
    bot.token_price_resolver = TokenPriceResolver(
        exchange=bot.exchange,
        is_stable_token_fn=bot._is_stable_token,
    )
    bot.vault_simulation_orchestrator = VaultSimulationOrchestrator(
        simulation_service=bot.rpc_simulation_service,
    )
    bot.capital_sync_action_service = CapitalSyncActionService(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
    )
    bot.capital_sync_orchestrator = CapitalSyncOrchestrator(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
        action_service=bot.capital_sync_action_service,
        sync_wrapped_native_deposit_fn=lambda: bot._sync_wrapped_native_deposit_if_needed(),
        resolve_deposit_token_price_usd_fn=bot._get_deposit_token_price_usd,
        get_target_usd_fn=lambda: bot.max_deposit_amnt,
        is_stable_token_fn=bot._is_stable_token,
        deadband_usd=capital_sync_deadband_usd,
    )
    bot.reserve_recovery_action_service = ReserveRecoveryActionService(
        rebalance_fn=bot.rebalance,
    )
    bot.reserve_state_orchestrator = ReserveStateOrchestrator(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
        reserve_recovery_action_service=bot.reserve_recovery_action_service,
        sync_wrapped_native_deposit_fn=lambda: bot._sync_wrapped_native_deposit_if_needed(),
        min_deposit_wallet_to_rebalance=bot.config.min_deposit_wallet_to_rebalance,
        min_paired_pct_binance=bot.config.min_paired_pct_binance,
    )
    bot.reset_state_action_service = ResetStateActionService(
        top_up_gas_fn=bot.get_more_gas_if_needed,
        sync_wrapped_native_deposit_fn=lambda: bot._sync_wrapped_native_deposit_if_needed(),
        unwind_lp_fn=bot._unwind_lp_if_needed,
        hedge_spot_fn=bot._maybe_hedge_spot_position,
        ensure_reserves_state_fn=bot._ensure_reserves_state,
    )
    bot.lp_unwind_action_service = LpUnwindActionService(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
    )
    bot.lp_unwind_orchestrator = LpUnwindOrchestrator(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
        action_service=bot.lp_unwind_action_service,
        min_lp_balance_with_decimals=min_lp_balance_with_decimals,
    )
    bot.spot_hedge_action_service = SpotHedgeActionService(
        exchange=bot.exchange,
        rebalance_with_result_fn=bot.rebalance_with_result,
        sleep_fn=lambda seconds: bot._sleep(seconds),
        balance_wait_timeout_sec=rebalance_retry_sleep_sec,
        get_wallet_paired_balance_fn=bot._get_total_wallet_paired_balance_for_spot_hedge,
    )
    bot.spot_hedge_orchestrator = SpotHedgeOrchestrator(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
        action_service=bot.spot_hedge_action_service,
    )
    bot.orphan_spot_cleanup_orchestrator = OrphanSpotCleanupOrchestrator(
        exchange=bot.exchange,
        get_wallet_paired_balance_fn=bot._get_total_wallet_paired_balance_for_spot_hedge,
    )
    bot.rebalance_action_service = RebalanceActionService(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
        resolve_deposit_token_price_usd_fn=bot._get_deposit_token_price_usd,
    )
    bot.unhealthy_balance_recovery_action_service = UnhealthyBalanceRecoveryActionService(
        rebalance_fn=bot.rebalance,
    )
    bot.wallet_minimum_action_service = WalletMinimumActionService()
    bot.trade_plan_orchestrator = TradePlanOrchestrator(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
        simulate_trade_fn=bot.simulate_trade,
        resolve_deposit_token_price_usd_fn=bot._get_deposit_token_price_usd,
        to_base_units_fn=bot._to_base_units,
        from_base_units_fn=bot._from_base_units,
    )
    bot.trading_step_orchestrator = TradingStepOrchestrator(
        run_capital_control_fn=bot._run_capital_control,
        pre_trade_fn=bot.pre_trade_things,
        get_wallet_deposit_balance_with_decimals_fn=lambda: bot._get_wallet_deposit_balance_with_decimals(),
        build_trade_plan_fn=bot.build_trade_plan,
        execute_trade_fn=bot.execute_trade,
    )
    bot.run_forever_orchestrator = RunForeverOrchestrator(
        stop_event=bot.stop_event,
        step_fn=bot.step,
        regular_delay_fn=lambda no_wait, long_wait, short_wait, stop_event: bot.scheduler.regular_delay(
            no_wait=no_wait,
            long_wait=long_wait,
            short_wait=short_wait,
            stop_event=stop_event,
        ),
        get_no_wait_fn=lambda: bot.no_wait,
        set_no_wait_fn=lambda value: setattr(bot, "no_wait", value),
        get_long_wait_fn=lambda: bot.long_wait,
        get_short_wait_fn=lambda: bot.short_wait,
        set_short_wait_fn=lambda value: setattr(bot, "short_wait", value),
        on_exit_fn=lambda: bot.price_stream.stop(),
    )
    bot.trade_execution_action_service = TradeExecutionActionService(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
        sell_plan_executor=bot.sell_plan_executor,
        trade_logger=bot.TradeLogger,
    )
    bot.trade_execution_orchestrator = TradeExecutionOrchestrator(
        execute_chain_and_sell_fn=bot.real_trade,
        collect_balance_snapshot_fn=lambda: bot._get_trade_execution_action_service().collect_balance_snapshot(),
        log_trade_fn=lambda **kwargs: bot._get_trade_execution_action_service().log_trade(**kwargs),
    )
    bot.volatility_gate_orchestrator = VolatilityGateOrchestrator(
        vol_service=bot.vol_service,
        get_price_fn=lambda: bot.exchange.get_price(),
        sleep_fn=lambda seconds: bot._sleep(seconds),
    )
    bot.gas_topup_action_service = GasTopUpActionService(
        exchange=bot.exchange,
        scheduler=bot.scheduler,
        stop_event=bot.stop_event,
        post_withdraw_sleep_sec=gas_post_withdraw_sleep_sec,
    )
    bot.gas_topup_orchestrator = GasTopUpOrchestrator(
        rpc=bot.rpcClient,
        exchange=bot.exchange,
        action_service=bot.gas_topup_action_service,
        threshold_default_usd=gas_threshold_default_usd,
        threshold_sonic_usd=gas_threshold_sonic_usd,
        purchase_usd=gas_purchase_usd,
        withdraw_share=gas_withdraw_share,
    )
