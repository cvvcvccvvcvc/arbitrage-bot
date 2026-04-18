from __future__ import annotations

import datetime
import fcntl
import json
import os
from pathlib import Path

from loguru import logger


class SharedDepositRatioCheckLogger:
    DEFAULT_LOG_PATH = "/shared/deposit_ratio_checks.jsonl"

    def __init__(
        self,
        *,
        symbol: str,
        threshold: float,
        log_path: str | None = None,
    ):
        self.symbol = str(symbol)
        self.threshold = float(threshold)
        self.log_path = Path(
            log_path or os.getenv("DEPOSIT_RATIO_CHECKS_PATH", self.DEFAULT_LOG_PATH)
        )

    @staticmethod
    def _utc_timestamp() -> str:
        return (
            datetime.datetime.now(datetime.UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )

    def log_check(
        self,
        *,
        deposit_ratio: float,
        vault_deposit_amount: float,
        vault_paired_amount: float,
        paired_price_in_deposit: float,
        capital_target: float,
    ) -> None:
        record = {
            "ts": self._utc_timestamp(),
            "symbol": self.symbol,
            "deposit_ratio": float(deposit_ratio),
            "threshold": float(self.threshold),
            "vault_deposit_amount": float(vault_deposit_amount),
            "vault_paired_amount": float(vault_paired_amount),
            "paired_price_in_deposit": float(paired_price_in_deposit),
            "capital_target": float(capital_target),
        }
        line = json.dumps(record, separators=(",", ":")) + "\n"

        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as file_obj:
                fcntl.flock(file_obj.fileno(), fcntl.LOCK_EX)
                try:
                    file_obj.write(line)
                    file_obj.flush()
                finally:
                    fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)
        except Exception as e:
            logger.warning(
                f"Failed to append deposit ratio check to {self.log_path}: {e}"
            )
