"""File-based capital policy adapter."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from loguru import logger

from domain.planners.capital_policy import plan_capital_policy_update


class FileCapitalPolicyReader:
    """Reads pair-specific capital targets from JSON policy file."""

    DEFAULT_POLICY_PATH = "/shared/capital_targets.json"
    UPDATE_THRESHOLD = 0.1

    def __init__(
        self,
        symbol: str,
        initial_max_deposit: float,
        check_interval: float = 60.0,
        policy_path: str | None = None,
    ):
        self.symbol = symbol
        self._max_deposit_amnt = float(initial_max_deposit)
        self.check_interval = float(check_interval)
        self.policy_path = Path(
            policy_path or os.getenv("CAPITAL_TARGETS_PATH", self.DEFAULT_POLICY_PATH)
        )

        self._last_check_time = 0.0
        self._last_mtime = 0.0

        logger.info(
            f"CapitalPolicyReader initialized for {symbol}, "
            f"policy_path={self.policy_path}"
        )

        self.check_for_updates()

    @property
    def max_deposit_amnt(self) -> float:
        return self._max_deposit_amnt

    def check_for_updates(self) -> bool:
        now = time.time()
        if now - self._last_check_time < self.check_interval:
            return False

        self._last_check_time = now
        return self._try_update()

    def _try_update(self) -> bool:
        try:
            if not self.policy_path.exists():
                logger.debug(f"Policy file not found: {self.policy_path}")
                return False

            current_mtime = self.policy_path.stat().st_mtime
            if current_mtime <= self._last_mtime:
                return False

            with self.policy_path.open("r", encoding="utf-8") as f:
                policy = json.load(f)

            if self.symbol not in policy:
                return False

            self._last_mtime = current_mtime
            return self._apply_update(float(policy[self.symbol]))
        except json.JSONDecodeError as e:
            logger.warning(f"Malformed policy JSON: {e}")
            return False
        except Exception as e:
            logger.warning(f"Error reading policy file: {e}")
            return False

    def _apply_update(self, new_target: float) -> bool:
        decision = plan_capital_policy_update(
            current_target=self._max_deposit_amnt,
            new_target=float(new_target),
            update_threshold=self.UPDATE_THRESHOLD,
        )

        if decision.action != "apply":
            return False

        if decision.new_target == 0:
            logger.info(f"[{self.symbol}] Capital target set to 0 (trading disabled)")
        else:
            logger.info(
                f"[{self.symbol}] Capital target updated: "
                f"{decision.current_target:.0f} -> {decision.new_target:.0f} "
                f"(change: {decision.change_pct:.1f}%)"
            )

        self._max_deposit_amnt = float(decision.new_target)
        return True

