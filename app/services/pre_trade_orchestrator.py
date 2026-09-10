"""
Pre-trade orchestration service.

Coordinates pre-trade guards while keeping decisions in pure planners/callbacks.
"""

from dataclasses import dataclass
from typing import Callable

from loguru import logger


@dataclass(frozen=True)
class PreTradeOrchestrationResult:
    should_stop: bool
    balance_state: str | bool | None
    reason: str | None


class PreTradeOrchestrator:
    def __init__(
        self,
        *,
        get_balance_state_fn: Callable[[], str | bool | None],
        set_balance_state_fn: Callable[[str | bool | None], None],
        run_volatility_gate_fn: Callable[[], bool],
        reset_state_fn: Callable[[], str | bool],
        observe_deposit_ratio_fn: Callable[[], float],
        ensure_wallet_deposit_minimum_fn: Callable[[], bool],
        try_recover_unhealthy_balance_state_fn: Callable[[], bool],
    ):
        self.get_balance_state_fn = get_balance_state_fn
        self.set_balance_state_fn = set_balance_state_fn
        self.run_volatility_gate_fn = run_volatility_gate_fn
        self.reset_state_fn = reset_state_fn
        self.observe_deposit_ratio_fn = observe_deposit_ratio_fn
        self.ensure_wallet_deposit_minimum_fn = ensure_wallet_deposit_minimum_fn
        self.try_recover_unhealthy_balance_state_fn = (
            try_recover_unhealthy_balance_state_fn
        )

    def run(self) -> PreTradeOrchestrationResult:
        balance_state = self.get_balance_state_fn()

        if balance_state is None or balance_state == "changed":
            balance_state = self.reset_state_fn()
            self.set_balance_state_fn(balance_state)
            if balance_state != "ok":
                logger.warning(
                    f"Pre-trade recovery is incomplete (state={balance_state}); "
                    "skipping new trade"
                )
                return PreTradeOrchestrationResult(
                    should_stop=True,
                    balance_state=balance_state,
                    reason=f"reset_incomplete:{balance_state}",
                )

        if self.run_volatility_gate_fn():
            return PreTradeOrchestrationResult(
                should_stop=True,
                balance_state=balance_state,
                reason="volatility_gate",
            )

        # Ratio remains observable and supplies the vault inventory used by the
        # size planner, but it is not an entry gate.
        self.observe_deposit_ratio_fn()

        if self.ensure_wallet_deposit_minimum_fn():
            return PreTradeOrchestrationResult(
                should_stop=True,
                balance_state=self.get_balance_state_fn(),
                reason="wallet_deposit_minimum",
            )

        if self.try_recover_unhealthy_balance_state_fn():
            return PreTradeOrchestrationResult(
                should_stop=True,
                balance_state=self.get_balance_state_fn(),
                reason="unhealthy_balance_recovery",
            )

        return PreTradeOrchestrationResult(
            should_stop=False,
            balance_state=self.get_balance_state_fn(),
            reason=None,
        )
