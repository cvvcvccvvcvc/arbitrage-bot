from __future__ import annotations

import threading
import time
from contextlib import nullcontext
from decimal import Decimal, ROUND_DOWN
from uuid import uuid4

from loguru import logger

from adapters.chain.evm.rpc_simulation_service import RpcSimulationService
from adapters.config.file_capital_policy import FileCapitalPolicyReader
from adapters.exchange.binance.exchange_sell_plan_executor import ExchangeSellPlanExecutor
from adapters.observability.deposit_ratio_check_logger import (
    SharedDepositRatioCheckLogger,
)
from app.models.deposit_ratio import DepositRatioSnapshot
from app.models.trade_runtime import TradeInfo
from app.composition.bot_runtime_wiring import (
    init_runtime_state,
    resolve_exchange_service,
    validate_runtime_dependencies,
    wire_runtime_services,
)
from app.ports.exchange import ExchangePort
from app.ports.action_guard import ActionGuardPort
from app.ports.rpc import RpcPort
from app.services.capital_sync_action_service import CapitalSyncActionService
from app.services.capital_sync_orchestrator import CapitalSyncOrchestrator
from app.services.gas_topup_action_service import GasTopUpActionService
from app.services.gas_topup_orchestrator import GasTopUpOrchestrator
from app.services.lp_unwind_action_service import LpUnwindActionService
from app.services.lp_unwind_orchestrator import LpUnwindOrchestrator
from app.services.orphan_spot_cleanup_orchestrator import OrphanSpotCleanupOrchestrator
from app.services.pre_trade_orchestrator import PreTradeOrchestrator
from app.services.rebalance_action_service import RebalanceActionService
from app.services.run_forever_orchestrator import RunForeverOrchestrator
from app.services.reset_state_action_service import ResetStateActionService
from app.services.reserve_recovery_action_service import ReserveRecoveryActionService
from app.services.reserve_state_orchestrator import ReserveStateOrchestrator
from app.services.spot_hedge_action_service import SpotHedgeActionService
from app.services.spot_hedge_orchestrator import SpotHedgeOrchestrator
from app.services.unhealthy_balance_recovery_action_service import (
    UnhealthyBalanceRecoveryActionService,
)
from app.services.vault_simulation_orchestrator import VaultSimulationOrchestrator
from app.services.wallet_minimum_action_service import WalletMinimumActionService
from app.services.trade_plan_orchestrator import TradePlanningInput, TradePlanOrchestrator
from app.services.trading_step_orchestrator import TradingStepInput, TradingStepOrchestrator
from app.services.trade_execution_orchestrator import TradeExecutionInput, TradeExecutionOrchestrator
from app.services.trade_execution_action_service import TradeExecutionActionService
from app.services.volatility_gate_orchestrator import (
    VolatilityGateInput,
    VolatilityGateOrchestrator,
)
from domain.models.exchange import SellExecutionResult
from domain.models.rebalance import RebalanceSnapshot
from domain.models.reset_state import ResetStateSnapshot
from domain.models.trade_plan import TradePlanDecision
from domain.planners.pre_trade import (
    plan_unhealthy_balance_recovery,
    plan_wallet_minimum_guard,
)
from domain.planners.rebalance import plan_rebalance
from domain.planners.reset_state import plan_reset_state
from domain.planners.vault_slots import plan_vault_slot_readiness

VAULT_SLOT_SCAN_MAX = 200
VAULT_SLOT_REDISCOVERY_INTERVAL_SEC = 300
CAPITAL_SYNC_MIN_INTERVAL_SEC = 1200
CAPITAL_SYNC_DEADBAND_USD = 495.0
REBALANCE_RETRY_SLEEP_SEC = 120
MIN_LP_BALANCE_WITH_DECIMALS = 0.01

GAS_THRESHOLD_USD_DEFAULT = 1.5
GAS_THRESHOLD_USD_SONIC = 0.2
GAS_PURCHASE_USD = 9.0
GAS_WITHDRAW_SHARE = 0.7
GAS_POST_WITHDRAW_SLEEP_SEC = 120
ORPHAN_SPOT_CLEANUP_SYMBOLS = {"THEUSDT"}


class ArbBot:
    def __init__(
        self,
        config,
        rpcClient: RpcPort,
        exchange_service: ExchangePort | None = None,
        binance_service: ExchangePort | None = None,
        price_stream=None,
        vol_service=None,
        TradeLogger=None,
        scheduler=None,
        initial_reset: bool = True,
        BinanceClient=None,
        action_guard: ActionGuardPort | None = None,
        operational_journal=None,
    ):
        exchange_service = resolve_exchange_service(
            exchange_service=exchange_service,
            binance_service=binance_service,
            BinanceClient=BinanceClient,
        )
        validate_runtime_dependencies(
            price_stream=price_stream,
            vol_service=vol_service,
            TradeLogger=TradeLogger,
            scheduler=scheduler,
        )

        self.config = config
        self.action_guard = action_guard
        self.operational_journal = operational_journal
        if action_guard is not None:
            action_guard.ensure_clear()
        self.rpcClient: RpcPort = rpcClient
        self.exchange: ExchangePort = exchange_service
        self.price_stream = price_stream
        self.vol_service = vol_service
        self.TradeLogger = TradeLogger
        self.scheduler = scheduler
        self.additional_pair = config.additional_pair

        self.capital_policy = FileCapitalPolicyReader(
            symbol=config.symbol,
            initial_max_deposit=config.max_deposit_amnt,
            check_interval=0.0,
        )

        self.stop_event = threading.Event()
        self.sell_plan_executor = ExchangeSellPlanExecutor(
            exchange_client=self.exchange,
            scheduler=self.scheduler,
            stop_event=self.stop_event,
            rebalance_fn=self.rebalance_with_result,
        )

        init_runtime_state(
            bot=self,
            slot_rediscovery_interval_sec=VAULT_SLOT_REDISCOVERY_INTERVAL_SEC,
            slot_scan_max=VAULT_SLOT_SCAN_MAX,
        )
        wire_runtime_services(
            bot=self,
            capital_sync_deadband_usd=float(
                getattr(self.config, "capital_sync_deadband_usd", CAPITAL_SYNC_DEADBAND_USD)
            ),
            rebalance_retry_sleep_sec=REBALANCE_RETRY_SLEEP_SEC,
            min_lp_balance_with_decimals=MIN_LP_BALANCE_WITH_DECIMALS,
            gas_post_withdraw_sleep_sec=GAS_POST_WITHDRAW_SLEEP_SEC,
            gas_threshold_default_usd=GAS_THRESHOLD_USD_DEFAULT,
            gas_threshold_sonic_usd=GAS_THRESHOLD_USD_SONIC,
            gas_purchase_usd=GAS_PURCHASE_USD,
            gas_withdraw_share=GAS_WITHDRAW_SHARE,
        )

        self._discover_vault_slots()

        if initial_reset:
            logger.info("Initial reset state")
            journal_scope = (
                operational_journal.bind(workflow="initial_reset")
                if operational_journal is not None
                else nullcontext()
            )
            with journal_scope:
                if action_guard is None:
                    self.balance_state = self.reset_state()
                else:
                    with action_guard.hold():
                        action_guard.ensure_clear()
                        self.balance_state = self.reset_state()
                        action_guard.ensure_clear()

    @property
    def BinanceClient(self):
        """Compatibility alias for legacy tests/scripts."""
        return self.exchange

    @BinanceClient.setter
    def BinanceClient(self, value):
        self._set_exchange(value)

    def _set_exchange(self, value):
        self.exchange = value
        if hasattr(self, "sell_plan_executor"):
            self.sell_plan_executor.exchange_client = value
        if hasattr(self, "capital_sync_action_service"):
            self.capital_sync_action_service.exchange = value
        if hasattr(self, "capital_sync_orchestrator"):
            self.capital_sync_orchestrator.exchange = value
        if hasattr(self, "reserve_state_orchestrator"):
            self.reserve_state_orchestrator.exchange = value
        if hasattr(self, "lp_unwind_action_service"):
            self.lp_unwind_action_service.exchange = value
        if hasattr(self, "lp_unwind_orchestrator"):
            self.lp_unwind_orchestrator.exchange = value
        if hasattr(self, "spot_hedge_action_service"):
            self.spot_hedge_action_service.exchange = value
        if hasattr(self, "spot_hedge_orchestrator"):
            self.spot_hedge_orchestrator.exchange = value
        if hasattr(self, "orphan_spot_cleanup_orchestrator"):
            self.orphan_spot_cleanup_orchestrator.exchange = value
        if hasattr(self, "rebalance_action_service"):
            self.rebalance_action_service.exchange = value
        if hasattr(self, "trade_plan_orchestrator"):
            self.trade_plan_orchestrator.exchange = value
        if hasattr(self, "trade_execution_action_service"):
            self.trade_execution_action_service.exchange = value
        if hasattr(self, "gas_topup_action_service"):
            self.gas_topup_action_service.exchange = value
        if hasattr(self, "gas_topup_orchestrator"):
            self.gas_topup_orchestrator.exchange = value

    @property
    def binance(self):
        """Compatibility alias for legacy call sites."""
        return self.exchange

    @binance.setter
    def binance(self, value):
        self._set_exchange(value)

    @property
    def sell_executor(self):
        """Compatibility alias for legacy tests/scripts."""
        return self.sell_plan_executor

    @sell_executor.setter
    def sell_executor(self, value):
        self.sell_plan_executor = value
        if hasattr(self, "trade_execution_action_service"):
            self.trade_execution_action_service.sell_plan_executor = value

    @property
    def max_deposit_amnt(self) -> float:
        return self.capital_policy.max_deposit_amnt

    @staticmethod
    def _is_stable_token(token_name: str | None) -> bool:
        return str(token_name or "").upper() in {"USDT", "USDC"}

    @staticmethod
    def _to_base_units(amount, decimals: int) -> int:
        scaled = Decimal(str(amount)) * (Decimal(10) ** decimals)
        return int(scaled.to_integral_value(rounding=ROUND_DOWN))

    @staticmethod
    def _from_base_units(amount_with_decimals: int, decimals: int) -> float:
        return float(Decimal(amount_with_decimals) / (Decimal(10) ** decimals))

    def _sleep(self, seconds: float) -> None:
        self.scheduler.sleep_stepped(seconds, self.stop_event)

    def _sleep_with_capital_control(self, seconds: float) -> None:
        remaining = max(float(seconds), 0.0)
        heartbeat = max(float(getattr(self.config, "interval", 60.0)), 1.0)

        while remaining > 0 and not self.stop_event.is_set():
            chunk = min(heartbeat, remaining)
            self.scheduler.sleep_stepped(chunk, self.stop_event)
            remaining -= chunk

            if self.stop_event.is_set():
                break

            self._run_capital_control()

    def _run_capital_control(self) -> None:
        operational_journal = getattr(self, "operational_journal", None)
        journal_scope = (
            operational_journal.bind(workflow="capital_sync")
            if operational_journal is not None
            else nullcontext()
        )
        with journal_scope:
            try:
                policy_updated = False
                check_for_updates = getattr(self.capital_policy, "check_for_updates", None)
                if callable(check_for_updates):
                    policy_updated = bool(check_for_updates())
                now = time.time()
                last_sync_time = float(getattr(self, "_last_capital_sync_time", 0.0))
                if not policy_updated and now - last_sync_time < CAPITAL_SYNC_MIN_INTERVAL_SEC:
                    return
                result = self._run_hourly_capital_sync()
                self._last_capital_sync_time = time.time()
                if getattr(result, "submitted", False):
                    self.balance_state = "changed"
            except Exception as e:
                logger.warning(f"Error in capital control: {e}")

    def step(self):
        """Execute one trading iteration via step orchestrator."""
        iteration_id = uuid4().hex
        self._last_pre_trade_reason = None
        journal = getattr(self, "operational_journal", None)
        journal_scope = (
            journal.bind(iteration_id=iteration_id, workflow="runtime_step")
            if journal is not None
            else nullcontext()
        )
        with journal_scope:
            if journal is not None:
                journal.append(
                    "runtime_iteration_started",
                    {"iteration_id": iteration_id},
                    event_key=f"iteration:{iteration_id}:started",
                )
            try:
                guard = getattr(self, "action_guard", None)
                if guard is None:
                    result = self._run_guarded_step()
                else:
                    with guard.hold():
                        guard.ensure_clear()
                        result = self._run_guarded_step()
                        guard.ensure_clear()
            except BaseException as error:
                if journal is not None:
                    journal.append(
                        "runtime_iteration_finished",
                        {
                            "iteration_id": iteration_id,
                            "status": "failed",
                            "error_type": type(error).__name__,
                        },
                        event_key=f"iteration:{iteration_id}:finished",
                    )
                raise
            if result.set_long_wait is not None:
                self.long_wait = result.set_long_wait
            if journal is not None:
                journal.append(
                    "runtime_iteration_finished",
                    {
                        "iteration_id": iteration_id,
                        "status": "completed",
                        "action": result.action,
                        "reason": (
                            self._last_pre_trade_reason
                            if result.action == "stopped_in_pretrade"
                            else result.reason
                        ),
                        "set_long_wait": result.set_long_wait,
                    },
                    event_key=f"iteration:{iteration_id}:finished",
                )
            return result

    def _run_guarded_step(self):
        return self._get_trading_step_orchestrator().run(
            TradingStepInput(
                enable_action_execution=bool(
                    getattr(self.config, "enable_action_execution", False)
                )
            )
        )

    def _get_deposit_token_price_usd(self) -> float:
        return self.exchange.get_token_price_usd(self.exchange.deposit_token_name)

    def build_trade_plan(self, wallet_deposit_with_decimals: int) -> TradePlanDecision:
        """Build pre-trade decision via dedicated orchestration service."""
        vault_snapshot = getattr(self, "_latest_vault_snapshot", None)
        planning_input = TradePlanningInput(
            wallet_deposit_with_decimals=wallet_deposit_with_decimals,
            configured_amount=self.config.deposit_token_amount,
            last_twap=self.last_twap,
            discrepancy_global_threshold=self.config.discrepancy_global_threshold,
            min_expected_pnl=self.config.min_expected_pnl,
            gas_total_cost_usd=self.TradeLogger.last_gas_total_cost,
            latency_horizon_seconds=getattr(self.config, "latency_horizon_seconds", 0),
            latency_risk_lookback_seconds=getattr(
                self.config,
                "latency_risk_lookback_seconds",
                0,
            ),
            latency_risk_sigma_multiplier=getattr(
                self.config,
                "latency_risk_sigma_multiplier",
                0.0,
            ),
            latency_risk_floor_bps=getattr(
                self.config,
                "latency_risk_floor_bps",
                0.0,
            ),
            vault_deposit_amount=(
                vault_snapshot.vault_deposit_amount
                if vault_snapshot is not None
                else None
            ),
            vault_paired_amount=(
                vault_snapshot.vault_paired_amount
                if vault_snapshot is not None
                else None
            ),
            vault_valuation_price=(
                vault_snapshot.vault_valuation_price
                if vault_snapshot is not None
                else None
            ),
            vault_snapshot_block=(
                vault_snapshot.block_number
                if vault_snapshot is not None
                else None
            ),
            vault_pool_spot_price=(
                vault_snapshot.paired_price_in_deposit
                if vault_snapshot is not None
                else None
            ),
            route_min_increment_usd=getattr(
                self.config,
                "route_min_increment_usd",
                0.05,
            ),
        )
        decision = self._get_trade_plan_orchestrator().build_plan(planning_input)
        operational_journal = getattr(self, "operational_journal", None)
        if operational_journal is not None:
            if not decision.attempt_id:
                raise ValueError("Trade plan must provide attempt_id for durable journaling")
            operational_journal.append(
                "trade_plan_recorded",
                {
                    "accepted": decision.accepted,
                    "skip_reason": decision.skip_reason,
                    "planning_elapsed_ms": decision.planning_elapsed_ms,
                    "market": decision.market,
                    "simulation": decision.simulation,
                },
                event_key=f"trade:{decision.attempt_id}:plan",
                attempt_id=decision.attempt_id,
                workflow="trade_planning",
            )
        return decision

    def execute_trade(self, plan: TradePlanDecision):
        if plan.simulation is None:
            raise ValueError("Accepted trade plan must include its simulation and execution amount")
        execution_input = TradeExecutionInput(
            planned_amount_with_decimals=plan.simulation.target_amount_with_decimals,
            deposit_token_decimals=self.rpcClient.deposit_token_decimals,
            deposit_token_name=self.exchange.deposit_token_name,
            expected_discrepancy_pct=plan.market.signed_discrepancy_vs_spot,
            volatility=self.last_vol,
            twap=self.last_twap,
            attempt_id=plan.attempt_id,
            planning_elapsed_ms=plan.planning_elapsed_ms,
            expected_cash_pnl_usd=(
                plan.simulation.expected_pnl_after_costs_usd
                + plan.simulation.latency_risk_usd
            ),
            expected_score_after_risk_usd=(
                plan.simulation.expected_pnl_after_costs_usd
            ),
            modeled_paired_returned=plan.simulation.modeled_paired_returned,
            sell_route=plan.simulation.sell_route,
        )
        journal = getattr(self, "operational_journal", None)
        journal_scope = (
            journal.bind(attempt_id=plan.attempt_id, workflow="trade")
            if journal is not None
            else nullcontext()
        )
        with journal_scope:
            if journal is not None:
                journal.append(
                    "trade_execution_started",
                    {"execution_input": execution_input},
                    event_key=f"trade:{plan.attempt_id}:execution_started",
                    attempt_id=plan.attempt_id,
                )
            try:
                result = self._get_trade_execution_orchestrator().run(execution_input)
            except BaseException as error:
                if journal is not None:
                    journal.append(
                        "trade_execution_finished",
                        {
                            "status": "failed",
                            "reason": "unhandled_exception",
                            "error_type": type(error).__name__,
                        },
                        event_key=f"trade:{plan.attempt_id}:execution_finished",
                        attempt_id=plan.attempt_id,
                    )
                raise
            if journal is not None:
                journal.append(
                    "trade_execution_finished",
                    {
                        "status": result.action,
                        "reason": result.reason,
                        "new_balance_state": result.new_balance_state,
                        "new_no_wait": result.new_no_wait,
                    },
                    event_key=f"trade:{plan.attempt_id}:execution_finished",
                    attempt_id=plan.attempt_id,
                )
        if result.new_balance_state is not None:
            self.balance_state = result.new_balance_state
        if result.new_no_wait is not None:
            self.no_wait = result.new_no_wait

    def _run_hourly_capital_sync(self) -> None:
        """Sync wallet<->exchange deposit capital around the current policy target."""
        return self._get_capital_sync_orchestrator().run()

    def _get_capital_sync_deadband_usd(self) -> float:
        config = getattr(self, "config", None)
        return float(
            getattr(config, "capital_sync_deadband_usd", CAPITAL_SYNC_DEADBAND_USD)
        )

    def _get_capital_sync_action_service(self) -> CapitalSyncActionService:
        service = getattr(self, "capital_sync_action_service", None)
        if service is None:
            service = CapitalSyncActionService(
                rpc=self.rpcClient,
                exchange=self.exchange,
            )
            self.capital_sync_action_service = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
        return service

    def _get_capital_sync_orchestrator(self) -> CapitalSyncOrchestrator:
        capital_sync_deadband_usd = self._get_capital_sync_deadband_usd()
        service = getattr(self, "capital_sync_orchestrator", None)
        if service is None:
            service = CapitalSyncOrchestrator(
                rpc=self.rpcClient,
                exchange=self.exchange,
                action_service=self._get_capital_sync_action_service(),
                sync_wrapped_native_deposit_fn=lambda: self._sync_wrapped_native_deposit_if_needed(),
                resolve_deposit_token_price_usd_fn=self._get_deposit_token_price_usd,
                get_target_usd_fn=lambda: self.max_deposit_amnt,
                is_stable_token_fn=self._is_stable_token,
                deadband_usd=capital_sync_deadband_usd,
            )
            self.capital_sync_orchestrator = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
            service.action_service = self._get_capital_sync_action_service()
            service.sync_wrapped_native_deposit_fn = lambda: self._sync_wrapped_native_deposit_if_needed()
            service.resolve_deposit_token_price_usd_fn = self._get_deposit_token_price_usd
            service.get_target_usd_fn = lambda: self.max_deposit_amnt
            service.is_stable_token_fn = self._is_stable_token
            service.deadband_usd = capital_sync_deadband_usd
        return service

    def _get_reserve_recovery_action_service(self) -> ReserveRecoveryActionService:
        service = getattr(self, "reserve_recovery_action_service", None)
        if service is None:
            service = ReserveRecoveryActionService(
                rebalance_fn=self.rebalance,
            )
            self.reserve_recovery_action_service = service
        else:
            service.rebalance_fn = self.rebalance
        return service

    def _get_reserve_state_orchestrator(self) -> ReserveStateOrchestrator:
        service = getattr(self, "reserve_state_orchestrator", None)
        if service is None:
            service = ReserveStateOrchestrator(
                rpc=self.rpcClient,
                exchange=self.exchange,
                reserve_recovery_action_service=self._get_reserve_recovery_action_service(),
                sync_wrapped_native_deposit_fn=lambda: self._sync_wrapped_native_deposit_if_needed(),
                min_deposit_wallet_to_rebalance=self.config.min_deposit_wallet_to_rebalance,
                min_paired_pct_binance=self.config.min_paired_pct_binance,
            )
            self.reserve_state_orchestrator = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
            service.reserve_recovery_action_service = self._get_reserve_recovery_action_service()
            service.sync_wrapped_native_deposit_fn = lambda: self._sync_wrapped_native_deposit_if_needed()
            service.min_deposit_wallet_to_rebalance = self.config.min_deposit_wallet_to_rebalance
            service.min_paired_pct_binance = self.config.min_paired_pct_binance
        return service

    def _get_lp_unwind_action_service(self) -> LpUnwindActionService:
        service = getattr(self, "lp_unwind_action_service", None)
        if service is None:
            service = LpUnwindActionService(
                rpc=self.rpcClient,
                exchange=self.exchange,
            )
            self.lp_unwind_action_service = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
        return service

    def _get_lp_unwind_orchestrator(self) -> LpUnwindOrchestrator:
        service = getattr(self, "lp_unwind_orchestrator", None)
        if service is None:
            service = LpUnwindOrchestrator(
                rpc=self.rpcClient,
                exchange=self.exchange,
                action_service=self._get_lp_unwind_action_service(),
                min_lp_balance_with_decimals=MIN_LP_BALANCE_WITH_DECIMALS,
            )
            self.lp_unwind_orchestrator = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
            service.action_service = self._get_lp_unwind_action_service()
            service.min_lp_balance_with_decimals = MIN_LP_BALANCE_WITH_DECIMALS
        return service

    def _get_spot_hedge_action_service(self) -> SpotHedgeActionService:
        service = getattr(self, "spot_hedge_action_service", None)
        if service is None:
            service = SpotHedgeActionService(
                exchange=self.exchange,
                rebalance_with_result_fn=self.rebalance_with_result,
                sleep_fn=lambda seconds: self._sleep(seconds),
                balance_wait_timeout_sec=REBALANCE_RETRY_SLEEP_SEC,
                get_wallet_paired_balance_fn=self._get_total_wallet_paired_balance_for_spot_hedge,
            )
            self.spot_hedge_action_service = service
        else:
            service.exchange = self.exchange
            service.rebalance_with_result_fn = self.rebalance_with_result
            service.sleep_fn = lambda seconds: self._sleep(seconds)
            service.balance_wait_timeout_sec = REBALANCE_RETRY_SLEEP_SEC
            service.get_wallet_paired_balance_fn = self._get_total_wallet_paired_balance_for_spot_hedge
        return service

    def _get_spot_hedge_orchestrator(self) -> SpotHedgeOrchestrator:
        service = getattr(self, "spot_hedge_orchestrator", None)
        if service is None:
            service = SpotHedgeOrchestrator(
                exchange=self.exchange,
                action_service=self._get_spot_hedge_action_service(),
                get_wallet_paired_balance_fn=self._get_total_wallet_paired_balance_for_spot_hedge,
            )
            self.spot_hedge_orchestrator = service
        else:
            service.exchange = self.exchange
            service.action_service = self._get_spot_hedge_action_service()
            service.get_wallet_paired_balance_fn = self._get_total_wallet_paired_balance_for_spot_hedge
        return service

    def _get_orphan_spot_cleanup_orchestrator(self) -> OrphanSpotCleanupOrchestrator:
        service = getattr(self, "orphan_spot_cleanup_orchestrator", None)
        if service is None:
            service = OrphanSpotCleanupOrchestrator(
                exchange=self.exchange,
                get_wallet_paired_balance_fn=self._get_total_wallet_paired_balance_for_spot_hedge,
            )
            self.orphan_spot_cleanup_orchestrator = service
        else:
            service.exchange = self.exchange
            service.get_wallet_paired_balance_fn = self._get_total_wallet_paired_balance_for_spot_hedge
        return service

    def _get_rebalance_action_service(self) -> RebalanceActionService:
        service = getattr(self, "rebalance_action_service", None)
        if service is None:
            service = RebalanceActionService(
                rpc=self.rpcClient,
                exchange=self.exchange,
                resolve_deposit_token_price_usd_fn=self._get_deposit_token_price_usd,
            )
            self.rebalance_action_service = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
            service.resolve_deposit_token_price_usd_fn = self._get_deposit_token_price_usd
        return service

    def _get_trade_plan_orchestrator(self) -> TradePlanOrchestrator:
        service = getattr(self, "trade_plan_orchestrator", None)
        if service is None:
            service = TradePlanOrchestrator(
                rpc=self.rpcClient,
                exchange=self.exchange,
                simulate_trade_fn=self.simulate_trade,
                resolve_deposit_token_price_usd_fn=self._get_deposit_token_price_usd,
                from_base_units_fn=self._from_base_units,
            )
            self.trade_plan_orchestrator = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
            service.simulate_trade_fn = self.simulate_trade
            service.resolve_deposit_token_price_usd_fn = self._get_deposit_token_price_usd
            service.from_base_units_fn = self._from_base_units
        return service

    def _get_trading_step_orchestrator(self) -> TradingStepOrchestrator:
        service = getattr(self, "trading_step_orchestrator", None)
        if service is None:
            service = TradingStepOrchestrator(
                run_capital_control_fn=self._run_capital_control,
                pre_trade_fn=self.pre_trade_things,
                get_wallet_deposit_balance_with_decimals_fn=lambda: self._get_wallet_deposit_balance_with_decimals(),
                build_trade_plan_fn=self.build_trade_plan,
                execute_trade_fn=self.execute_trade,
            )
            self.trading_step_orchestrator = service
        else:
            service.run_capital_control_fn = self._run_capital_control
            service.pre_trade_fn = self.pre_trade_things
            service.get_wallet_deposit_balance_with_decimals_fn = (
                lambda: self._get_wallet_deposit_balance_with_decimals()
            )
            service.build_trade_plan_fn = self.build_trade_plan
            service.execute_trade_fn = self.execute_trade
        return service

    def _get_unhealthy_balance_recovery_action_service(
        self,
    ) -> UnhealthyBalanceRecoveryActionService:
        service = getattr(self, "unhealthy_balance_recovery_action_service", None)
        if service is None:
            service = UnhealthyBalanceRecoveryActionService(
                rebalance_fn=self.rebalance,
            )
            self.unhealthy_balance_recovery_action_service = service
        else:
            service.rebalance_fn = self.rebalance
        return service

    def _get_wallet_minimum_action_service(self) -> WalletMinimumActionService:
        service = getattr(self, "wallet_minimum_action_service", None)
        if service is None:
            service = WalletMinimumActionService()
            self.wallet_minimum_action_service = service
        return service

    def _run_volatility_gate(self) -> bool:
        cfg = self.config
        if not getattr(cfg, "skip_vol_check", False):
            ensure_running = getattr(self.price_stream, "ensure_running", None)
            if callable(ensure_running):
                ensure_running()
        result = self._get_volatility_gate_orchestrator().run(
            VolatilityGateInput(
                skip_vol_check=getattr(cfg, "skip_vol_check", False),
                first_step=self.first_step,
                additional_pair=getattr(self, "additional_pair", None),
                vol_window_seconds=getattr(cfg, "vol_window_seconds", 0),
                twap_period=getattr(cfg, "twap_period", 0),
                vol_threshold=getattr(cfg, "vol_threshold", 0.0),
                twap_drawdown_limit=getattr(cfg, "twap_drawdown_limit", 0.0),
            )
        )
        self.first_step = result.first_step
        self.last_vol = result.last_vol
        self.last_twap = result.last_twap
        self._last_volatility_gate_reason = result.reason
        return result.should_skip

    def _get_volatility_gate_orchestrator(self) -> VolatilityGateOrchestrator:
        service = getattr(self, "volatility_gate_orchestrator", None)
        if service is None:
            service = VolatilityGateOrchestrator(
                vol_service=self.vol_service,
                get_price_fn=lambda: self.exchange.get_price(),
                sleep_fn=lambda seconds: self._sleep(seconds),
            )
            self.volatility_gate_orchestrator = service
        else:
            service.vol_service = self.vol_service
            service.get_price_fn = lambda: self.exchange.get_price()
            service.sleep_fn = lambda seconds: self._sleep(seconds)
        return service

    def _ensure_wallet_deposit_minimum(self) -> bool:
        wallet_deposit = self._get_wallet_deposit_balance_with_decimals() / 10**self.rpcClient.deposit_token_decimals
        lp_balance = (
            0.0
            if wallet_deposit >= self.config.test_deposit_token_amount
            else self.rpcClient.get_balance("lp")
        )
        decision = plan_wallet_minimum_guard(
            wallet_deposit=wallet_deposit,
            minimum_required=self.config.test_deposit_token_amount,
            lp_balance=lp_balance,
        )
        result = self._get_wallet_minimum_action_service().execute(decision)

        if decision.action == "force_reset_retry":
            logger.info(
                f"Wallet deposit too low to trade: {wallet_deposit:.2f} {self.exchange.deposit_token_name}. "
                "LP balance still exists, forcing reset retry."
            )
        elif decision.action == "long_wait_skip":
            logger.info(
                f"Wallet deposit too low to trade: {wallet_deposit:.2f} {self.exchange.deposit_token_name}"
            )

        if result.new_balance_state is not None:
            self.balance_state = result.new_balance_state
        if result.set_no_wait is not None:
            self.no_wait = result.set_no_wait
        if result.set_long_wait is not None:
            self.long_wait = result.set_long_wait
        return result.should_stop

    def _try_recover_unhealthy_balance_state(self) -> bool:
        decision = plan_unhealthy_balance_recovery(balance_state=self.balance_state)
        result = self._get_unhealthy_balance_recovery_action_service().execute(decision)
        if decision.action == "continue":
            return result.should_stop

        logger.info("Rebalance failed previously. Setting long wait and retrying rebalance.")
        self.long_wait = result.set_long_wait
        if result.new_balance_state is not None:
            self.balance_state = result.new_balance_state
        if result.reason.startswith("rebalance_exception:"):
            logger.info(
                f"Reserves are bad. Rebalance failed with unexpected error: "
                f"{result.reason.split(':', 1)[1]}"
            )
        return result.should_stop

    def pre_trade_things(self):
        if self._run_orphan_spot_cleanup():
            result = getattr(self, "_last_orphan_spot_cleanup_result", None)
            self._last_pre_trade_reason = (
                f"orphan_spot_cleanup:{result.action}:{result.reason}"
                if result is not None
                else "orphan_spot_cleanup"
            )
            return True
        result = self._get_pre_trade_orchestrator().run()
        self.balance_state = result.balance_state
        reason = getattr(result, "reason", None)
        if reason == "volatility_gate":
            reason = (
                "volatility_gate:"
                f"{getattr(self, '_last_volatility_gate_reason', 'unknown')}"
            )
        self._last_pre_trade_reason = reason
        return result.should_stop

    def _run_orphan_spot_cleanup(self) -> bool:
        symbol = str(getattr(getattr(self, "config", None), "symbol", "") or "").upper()
        enabled = symbol in ORPHAN_SPOT_CLEANUP_SYMBOLS
        if not enabled:
            return False

        result = self._get_orphan_spot_cleanup_orchestrator().run(enabled=enabled)
        self._last_orphan_spot_cleanup_result = result
        if result.set_short_wait is not None:
            self.short_wait = result.set_short_wait
        if result.set_long_wait is not None:
            self.long_wait = result.set_long_wait
        if result.set_no_wait is not None:
            self.no_wait = result.set_no_wait
        if result.new_balance_state is not None:
            self.balance_state = result.new_balance_state
        return result.should_stop

    def _get_pre_trade_orchestrator(self) -> PreTradeOrchestrator:
        return PreTradeOrchestrator(
            get_balance_state_fn=lambda: self.balance_state,
            set_balance_state_fn=lambda value: setattr(self, "balance_state", value),
            run_volatility_gate_fn=lambda: self._run_volatility_gate(),
            reset_state_fn=lambda: self.reset_state(),
            observe_deposit_ratio_fn=self._measure_deposit_ratio_for_pre_trade,
            ensure_wallet_deposit_minimum_fn=lambda: self._ensure_wallet_deposit_minimum(),
            try_recover_unhealthy_balance_state_fn=lambda: self._try_recover_unhealthy_balance_state(),
        )

    def run_forever(self):
        self._get_run_forever_orchestrator().run()

    def real_trade(
        self,
        deposit_token_amount,
        sell_route=None,
    ) -> tuple[TradeInfo, SellExecutionResult]:
        """Execute full flow: on-chain trade then exchange sell."""
        return self._get_trade_execution_action_service().execute_chain_and_sell(
            deposit_amount_with_decimals=deposit_token_amount,
            sell_route=sell_route,
        )

    def _get_trade_execution_orchestrator(self) -> TradeExecutionOrchestrator:
        service = getattr(self, "trade_execution_orchestrator", None)
        if service is None:
            service = TradeExecutionOrchestrator(
                execute_chain_and_sell_fn=self.real_trade,
                collect_balance_snapshot_fn=lambda: self._get_trade_execution_action_service().collect_balance_snapshot(),
                log_trade_fn=lambda **kwargs: self._get_trade_execution_action_service().log_trade(**kwargs),
            )
            self.trade_execution_orchestrator = service
        else:
            service.execute_chain_and_sell_fn = self.real_trade
            service.collect_balance_snapshot_fn = (
                lambda: self._get_trade_execution_action_service().collect_balance_snapshot()
            )
            service.log_trade_fn = (
                lambda **kwargs: self._get_trade_execution_action_service().log_trade(**kwargs)
            )
        return service

    def _get_run_forever_orchestrator(self) -> RunForeverOrchestrator:
        service = getattr(self, "run_forever_orchestrator", None)
        if service is None:
            service = RunForeverOrchestrator(
                stop_event=self.stop_event,
                step_fn=self.step,
                regular_delay_fn=lambda no_wait, long_wait, short_wait, stop_event: self.scheduler.regular_delay(
                    no_wait=no_wait,
                    long_wait=long_wait,
                    short_wait=short_wait,
                    stop_event=stop_event,
                ),
                get_no_wait_fn=lambda: self.no_wait,
                set_no_wait_fn=lambda value: setattr(self, "no_wait", value),
                get_long_wait_fn=lambda: self.long_wait,
                get_short_wait_fn=lambda: self.short_wait,
                set_short_wait_fn=lambda value: setattr(self, "short_wait", value),
                on_exit_fn=lambda: self.price_stream.stop(),
            )
            self.run_forever_orchestrator = service
        else:
            service.stop_event = self.stop_event
            service.step_fn = self.step
            service.regular_delay_fn = (
                lambda no_wait, long_wait, short_wait, stop_event: self.scheduler.regular_delay(
                    no_wait=no_wait,
                    long_wait=long_wait,
                    short_wait=short_wait,
                    stop_event=stop_event,
                )
            )
            service.get_no_wait_fn = lambda: self.no_wait
            service.set_no_wait_fn = lambda value: setattr(self, "no_wait", value)
            service.get_long_wait_fn = lambda: self.long_wait
            service.get_short_wait_fn = lambda: self.short_wait
            service.set_short_wait_fn = lambda value: setattr(self, "short_wait", value)
            service.on_exit_fn = lambda: self.price_stream.stop()
        return service

    def _get_trade_execution_action_service(self) -> TradeExecutionActionService:
        service = getattr(self, "trade_execution_action_service", None)
        if service is None:
            service = TradeExecutionActionService(
                rpc=self.rpcClient,
                exchange=self.exchange,
                sell_plan_executor=getattr(self, "sell_plan_executor", None),
                trade_logger=self.TradeLogger,
            )
            self.trade_execution_action_service = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
            service.sell_plan_executor = getattr(self, "sell_plan_executor", None)
            service.trade_logger = self.TradeLogger
        return service

    def _get_reset_state_action_service(self) -> ResetStateActionService:
        service = getattr(self, "reset_state_action_service", None)
        if service is None:
            service = ResetStateActionService(
                top_up_gas_fn=self.get_more_gas_if_needed,
                sync_wrapped_native_deposit_fn=lambda: self._sync_wrapped_native_deposit_if_needed(),
                unwind_lp_fn=self._unwind_lp_if_needed,
                hedge_spot_fn=self._maybe_hedge_spot_position,
                ensure_reserves_state_fn=self._ensure_reserves_state,
            )
            self.reset_state_action_service = service
        else:
            service.top_up_gas_fn = self.get_more_gas_if_needed
            service.sync_wrapped_native_deposit_fn = lambda: self._sync_wrapped_native_deposit_if_needed()
            service.unwind_lp_fn = self._unwind_lp_if_needed
            service.hedge_spot_fn = self._maybe_hedge_spot_position
            service.ensure_reserves_state_fn = self._ensure_reserves_state
        return service

    def _discover_vault_slots(self):
        """Discover vault storage layout for eth_call simulation."""
        state = self._get_vault_simulation_orchestrator().discover_slots(
            test_deposit_token_amount=self.config.test_deposit_token_amount,
            deposit_token_decimals=self.rpcClient.deposit_token_decimals,
            to_base_units_fn=self._to_base_units,
        )
        self._supply_slot = state.supply_slot
        self._balance_slot = state.balance_slot
        self._last_slot_discovery_attempt = state.last_slot_discovery_attempt

    def _wallet_has_balance_for_vault_slot_discovery(self) -> bool:
        rpc = getattr(self, "rpcClient", None)
        config = getattr(self, "config", None)
        if rpc is None or config is None:
            return False

        get_balance = getattr(rpc, "get_balance", None)
        if not callable(get_balance):
            return False

        wallet_deposit_with_decimals = int(get_balance("deposit"))
        test_amount_with_decimals = self._to_base_units(
            config.test_deposit_token_amount,
            rpc.deposit_token_decimals,
        )
        return wallet_deposit_with_decimals >= test_amount_with_decimals

    def _get_rpc_simulation_service(self) -> RpcSimulationService:
        service = getattr(self, "rpc_simulation_service", None)
        if service is None:
            service = RpcSimulationService(
                rpc=self.rpcClient,
                slot_scan_max=getattr(self, "_slot_scan_max", VAULT_SLOT_SCAN_MAX),
            )
            self.rpc_simulation_service = service
        return service

    def _get_vault_simulation_orchestrator(self) -> VaultSimulationOrchestrator:
        service = getattr(self, "vault_simulation_orchestrator", None)
        if service is None:
            service = VaultSimulationOrchestrator(
                simulation_service=self._get_rpc_simulation_service(),
            )
            self.vault_simulation_orchestrator = service
        else:
            service.simulation_service = self._get_rpc_simulation_service()
        return service

    def _ensure_vault_slots_ready(self) -> bool:
        plan = plan_vault_slot_readiness(
            supply_slot=self._supply_slot,
            balance_slot=self._balance_slot,
            now=time.time(),
            last_slot_discovery_attempt=self._last_slot_discovery_attempt,
            slot_rediscovery_interval_sec=self._slot_rediscovery_interval_sec,
        )
        if plan.action == "ready":
            return True

        simulation_service = getattr(self, "rpc_simulation_service", None)
        if (
            simulation_service is not None
            and getattr(
                simulation_service, "slot_discovery_blocked_by_low_balance", False
            )
            and self._wallet_has_balance_for_vault_slot_discovery()
        ):
            logger.info(
                "Wallet deposit recovered above simulation test amount. "
                "Retrying vault slot discovery immediately."
            )
            self._discover_vault_slots()
            return self._supply_slot is not None and self._balance_slot is not None

        if plan.action == "rediscover":
            logger.warning(
                "Vault slots unavailable for simulation. Retrying discovery "
                f"(last attempt {plan.elapsed_seconds:.0f}s ago)."
            )
            self._discover_vault_slots()

        return self._supply_slot is not None and self._balance_slot is not None

    def simulate_trade(self, deposit_amount_with_decimals: int) -> tuple[float, float, float]:
        """Simulate deposit->withdraw via eth_call."""
        return self._get_vault_simulation_orchestrator().simulate_trade(
            deposit_amount_with_decimals=deposit_amount_with_decimals,
            ensure_slots_ready_fn=self._ensure_vault_slots_ready,
            get_slots_fn=lambda: (self._supply_slot, self._balance_slot),
        )

    def rebalance_with_result(self, only_deposit: bool = False):
        wallet_balance = self._get_wallet_deposit_balance_with_decimals() / 10**self.rpcClient.deposit_token_decimals
        snapshot = RebalanceSnapshot(
            only_deposit=only_deposit,
            is_stable_deposit_token=self._is_stable_token(self.exchange.deposit_token_name),
            wallet_balance_token=wallet_balance,
            max_deposit_amnt=self.max_deposit_amnt,
        )
        plan = plan_rebalance(snapshot)
        return self._get_rebalance_action_service().execute(plan)

    def rebalance(self, only_deposit: bool = False):
        return self.rebalance_with_result(only_deposit=only_deposit).submitted

    def _unwind_lp_if_needed(self) -> bool:
        return self._get_lp_unwind_orchestrator().run()

    def _maybe_hedge_spot_position(self):
        return self._get_spot_hedge_orchestrator().run(symbol=self.config.symbol)

    def _get_total_wallet_paired_balance_for_spot_hedge(self) -> float:
        wallet_paired_balance = self.rpcClient.get_balance("paired") / 10**self.rpcClient.paired_token_decimals
        if self.rpcClient.is_wrapped_native_paired_token():
            wallet_paired_balance += self.rpcClient.get_transferable_native_paired_balance(
                self.exchange.get_price()
            )
        if "THE" not in self.exchange.symbol:
            return wallet_paired_balance
        return wallet_paired_balance + (
            self.rpcClient.get_secondary_paired_balance() / 10**self.rpcClient.paired_token_decimals
        )

    def _ensure_reserves_state(self):
        return self._get_reserve_state_orchestrator().run()

    def reset_state(self):
        should_skip_gas_topup = getattr(
            self.rpcClient,
            "should_skip_gas_topup",
            lambda: self.rpcClient.is_wrapped_native_paired_token(),
        )()
        should_sync_wrapped_native_deposit = getattr(
            self.rpcClient,
            "is_wrapped_native_deposit_token",
            lambda: False,
        )()
        snapshot = ResetStateSnapshot(
            should_skip_gas_topup=should_skip_gas_topup,
            should_sync_wrapped_native_deposit=should_sync_wrapped_native_deposit,
        )
        plan = plan_reset_state(snapshot)
        result = self._get_reset_state_action_service().execute(plan)
        return result.state

    def _sync_wrapped_native_deposit_if_needed(
        self,
        *,
        wait_for_incoming: bool = False,
        native_balance_before_with_decimals: int | None = None,
    ):
        wrapped_native_deposit = getattr(
            self.rpcClient,
            "is_wrapped_native_deposit_token",
            lambda: False,
        )()
        if not wrapped_native_deposit:
            return None
        return self.rpcClient.execute_sync_wrapped_native_deposit(
            native_balance_before_with_decimals=native_balance_before_with_decimals,
            wait_for_incoming=wait_for_incoming,
        )

    def _get_wallet_deposit_balance_with_decimals(self) -> int:
        return int(self.rpcClient.get_balance("deposit"))

    def _get_gas_topup_action_service(self) -> GasTopUpActionService:
        service = getattr(self, "gas_topup_action_service", None)
        if service is None:
            service = GasTopUpActionService(
                exchange=self.exchange,
                scheduler=self.scheduler,
                stop_event=self.stop_event,
                post_withdraw_sleep_sec=GAS_POST_WITHDRAW_SLEEP_SEC,
            )
            self.gas_topup_action_service = service
        else:
            service.exchange = self.exchange
            service.scheduler = self.scheduler
            service.stop_event = self.stop_event
        return service

    def _get_gas_topup_orchestrator(self) -> GasTopUpOrchestrator:
        service = getattr(self, "gas_topup_orchestrator", None)
        if service is None:
            service = GasTopUpOrchestrator(
                rpc=self.rpcClient,
                exchange=self.exchange,
                action_service=self._get_gas_topup_action_service(),
                threshold_default_usd=GAS_THRESHOLD_USD_DEFAULT,
                threshold_sonic_usd=GAS_THRESHOLD_USD_SONIC,
                purchase_usd=GAS_PURCHASE_USD,
                withdraw_share=GAS_WITHDRAW_SHARE,
            )
            self.gas_topup_orchestrator = service
        else:
            service.rpc = self.rpcClient
            service.exchange = self.exchange
            service.action_service = self._get_gas_topup_action_service()
        return service

    def get_more_gas_if_needed(self):
        self._get_gas_topup_orchestrator().run(network=str(self.config.network))

    def stop(self):
        self.stop_event.set()

    def _get_deposit_ratio_check_logger(self) -> SharedDepositRatioCheckLogger:
        service = getattr(self, "deposit_ratio_check_logger", None)
        if service is None:
            service = SharedDepositRatioCheckLogger(
                symbol=self.config.symbol,
                threshold=None,
                operational_journal=getattr(self, "operational_journal", None),
            )
            self.deposit_ratio_check_logger = service
        return service

    def get_current_deposit_ratio_snapshot(self) -> DepositRatioSnapshot:
        if getattr(self.config, "deposit_token_amount", "full") == "optimal":
            vault_snapshot = self.rpcClient.get_vault_planning_snapshot()
            total_deposit_amount = vault_snapshot.vault_deposit_amount
            total_paired_amount = vault_snapshot.vault_paired_amount
            price = vault_snapshot.pool_spot_price
            valuation_price = vault_snapshot.valuation_price
            block_number = vault_snapshot.block_number
        else:
            total_deposit_amount, total_paired_amount = (
                self.rpcClient.get_total_amounts_in_vault()
            )
            price = self.exchange.get_price()
            valuation_price = None
            block_number = None
        denominator = total_paired_amount * price + total_deposit_amount
        if denominator <= 0:
            deposit_ratio = 1.0
        else:
            deposit_ratio = total_deposit_amount / denominator
        return DepositRatioSnapshot(
            deposit_ratio=float(deposit_ratio),
            vault_deposit_amount=float(total_deposit_amount),
            vault_paired_amount=float(total_paired_amount),
            paired_price_in_deposit=float(price),
            vault_valuation_price=valuation_price,
            block_number=block_number,
        )

    def _measure_deposit_ratio_for_pre_trade(self) -> float:
        snapshot = self.get_current_deposit_ratio_snapshot()
        self._latest_vault_snapshot = snapshot
        if bool(getattr(self.config, "enable_deposit_ratio_check_logging", True)):
            log_values = dict(
                deposit_ratio=snapshot.deposit_ratio,
                vault_deposit_amount=snapshot.vault_deposit_amount,
                vault_paired_amount=snapshot.vault_paired_amount,
                paired_price_in_deposit=snapshot.paired_price_in_deposit,
                capital_target=self.max_deposit_amnt,
            )
            if snapshot.vault_valuation_price is not None:
                log_values["vault_valuation_price"] = snapshot.vault_valuation_price
            if snapshot.block_number is not None:
                log_values["block_number"] = snapshot.block_number
            self._get_deposit_ratio_check_logger().log_check(**log_values)
        return snapshot.deposit_ratio
