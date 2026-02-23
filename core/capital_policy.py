"""
Capital policy reader for runtime `max_deposit_amnt` updates.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from loguru import logger


class CapitalPolicyReader:
    """
    Reads pair-specific capital targets from JSON.

    Update rules:
    - target == 0: apply immediately
    - target > 0: apply only if change exceeds configured threshold
    """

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
        current = self._max_deposit_amnt

        if new_target == 0:
            if current != 0:
                logger.info(f"[{self.symbol}] Capital target set to 0 (trading disabled)")
                self._max_deposit_amnt = 0.0
                return True
            return False

        if current == 0:
            change_pct = 100.0
        else:
            change_pct = abs(new_target - current) / new_target * 100

        if change_pct > self.UPDATE_THRESHOLD * 100:
            logger.info(
                f"[{self.symbol}] Capital target updated: "
                f"{current:.0f} -> {new_target:.0f} (change: {change_pct:.1f}%)"
            )
            self._max_deposit_amnt = float(new_target)
            return True

        return False
