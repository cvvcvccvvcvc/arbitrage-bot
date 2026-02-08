"""
Capital Policy Reader for dynamic runtime max_deposit_amnt management.

Reads target capital limits from a shared JSON policy file that can be updated
by a manager script. Allows runtime adjustment of trading limits without bot restart.
"""

import json
import os
import time
from loguru import logger


class CapitalPolicyReader:
    """
    Reads capital allocation targets from a shared policy file.

    The policy file is a JSON dict mapping symbol -> max_deposit_amnt.
    Example: {"THEUSDC": 1500, "THEUSDT": 1000, "SUSDC": 0}

    Update rules:
    - target == 0: immediate update (disable trading)
    - target > 0: update only if abs(new - current) / new > 0.1 (10% threshold)
    """

    DEFAULT_POLICY_PATH = "/shared/capital_targets.json"
    UPDATE_THRESHOLD = 0.1  # 10% change required for update

    def __init__(
        self,
        symbol: str,
        initial_max_deposit: float,
        check_interval: float = 60.0,
        policy_path: str = None
    ):
        self.symbol = symbol
        self._max_deposit_amnt = initial_max_deposit
        self._initial_max_deposit = initial_max_deposit
        self.check_interval = check_interval
        self.policy_path = policy_path or os.getenv("CAPITAL_TARGETS_PATH", self.DEFAULT_POLICY_PATH)

        self._last_check_time = 0.0
        self._last_mtime = 0.0

        logger.info(
            f"CapitalPolicyReader initialized for {symbol}, "
            f"policy_path={self.policy_path}"
        )

        # Load initial value from policy file if available
        self.check_for_updates()

    @property
    def max_deposit_amnt(self) -> float:
        """Current max deposit amount."""
        return self._max_deposit_amnt

    def check_for_updates(self) -> bool:
        """
        Check if policy file has updates and apply them if needed.

        Returns:
            True if max_deposit_amnt was updated, False otherwise.
        """
        now = time.time()

        # Rate limit checks to avoid excessive file access
        if now - self._last_check_time < self.check_interval:
            return False

        self._last_check_time = now
        return self._try_update()

    def _try_update(self) -> bool:
        """
        Read policy file and apply update if needed.

        Returns:
            True if max_deposit_amnt was updated, False otherwise.
        """
        try:
            # Check if file exists
            if not os.path.exists(self.policy_path):
                logger.debug(f"Policy file not found: {self.policy_path}")
                return False

            # Check if file was modified
            current_mtime = os.path.getmtime(self.policy_path)
            if current_mtime <= self._last_mtime:
                return False

            # Read and parse policy file
            with open(self.policy_path, 'r') as f:
                policy = json.load(f)

            # Check if our symbol is in the policy
            if self.symbol not in policy:
                # logger.debug(f"Symbol {self.symbol} not in policy file")
                return False
            
            self._last_mtime = current_mtime

            new_target = float(policy[self.symbol])
            return self._apply_update(new_target)

        except json.JSONDecodeError as e:
            logger.warning(f"Malformed policy JSON: {e}")
            return False
        except Exception as e:
            logger.warning(f"Error reading policy file: {e}")
            return False

    def _apply_update(self, new_target: float) -> bool:
        """
        Apply update with threshold logic.

        Rules:
        - target == 0: immediate update (disable trading)
        - target > 0: update only if change > 10%

        Returns:
            True if max_deposit_amnt was updated, False otherwise.
        """
        current = self._max_deposit_amnt

        # Rule 1: target == 0 always applies immediately
        if new_target == 0:
            if current != 0:
                logger.info(f"[{self.symbol}] Capital target set to 0 (trading disabled)")
                self._max_deposit_amnt = 0
                return True
            return False

        # Rule 2: target > 0, check 10% threshold
        if current == 0:
            # Re-enabling from 0, always apply
            change_pct = 100.0
        else:
            change_pct = abs(new_target - current) / new_target * 100

        if change_pct > self.UPDATE_THRESHOLD * 100:
            logger.info(
                f"[{self.symbol}] Capital target updated: "
                f"{current:.0f} -> {new_target:.0f} (change: {change_pct:.1f}%)"
            )
            self._max_deposit_amnt = new_target
            return True

        return False
