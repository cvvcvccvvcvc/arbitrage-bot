"""
Volatility gate orchestration service.
"""

from dataclasses import dataclass
from typing import Callable

from loguru import logger

from domain.models.volatility_gate import VolatilityGateResult
from domain.planners.volatility_conditions import evaluate_volatility_conditions
from domain.planners.volatility_gate import plan_volatility_warmup


@dataclass(frozen=True)
class VolatilityGateInput:
    skip_vol_check: bool
    first_step: bool
    additional_pair: str | None
    vol_window_seconds: int
    twap_period: int
    vol_threshold: float
    twap_drawdown_limit: float


class VolatilityGateOrchestrator:
    def __init__(
        self,
        *,
        vol_service,
        get_price_fn: Callable[[], float],
        sleep_fn: Callable[[float], None],
    ):
        self.vol_service = vol_service
        self.get_price_fn = get_price_fn
        self.sleep_fn = sleep_fn

    def run(self, gate_input: VolatilityGateInput) -> VolatilityGateResult:
        warmup_plan = plan_volatility_warmup(
            skip_vol_check=gate_input.skip_vol_check,
            first_step=gate_input.first_step,
            vol_window_seconds=gate_input.vol_window_seconds,
            twap_period=gate_input.twap_period,
        )

        if warmup_plan.action == "skip_gate":
            if gate_input.first_step:
                logger.info("skip_vol_check=true: skipping initial volatility warmup")
            return VolatilityGateResult(
                should_skip=False,
                reason="skip_vol_check_enabled",
                first_step=False,
                last_vol=0.0,
                last_twap=0.0,
            )

        if warmup_plan.action == "sleep_then_proceed":
            logger.info(f"BREAK: {warmup_plan.sleep_seconds} sec")
            self.sleep_fn(warmup_plan.sleep_seconds)

        current_vol, twap = self.vol_service.compute(
            gate_input.vol_window_seconds,
            gate_input.twap_period,
        )
        current_price = self.get_price_fn()
        twap_for_check = False if gate_input.additional_pair else twap

        vol_check = evaluate_volatility_conditions(
            volatility=current_vol,
            vol_threshold=gate_input.vol_threshold,
            current_price=current_price,
            twap=twap_for_check,
            twap_drawdown_limit=gate_input.twap_drawdown_limit,
        )
        last_twap = twap_for_check if twap_for_check is not False else 0.0

        if vol_check.should_skip:
            logger.info(
                f"Market conditions unfavorable: {vol_check.reason} | "
                f"vol={current_vol:.2f} (thr={gate_input.vol_threshold}) | "
                f"twap={twap_for_check:.4f} price={current_price:.4f} | SKIP trade"
            )

        return VolatilityGateResult(
            should_skip=bool(vol_check.should_skip),
            reason=vol_check.reason,
            first_step=False,
            last_vol=float(current_vol),
            last_twap=float(last_twap),
        )
