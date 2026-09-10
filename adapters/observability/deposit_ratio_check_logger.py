from __future__ import annotations

import datetime
import fcntl
import json
import os
from pathlib import Path
from uuid import uuid4

from loguru import logger


class SharedDepositRatioCheckLogger:
    DEFAULT_LOG_PATH = "/shared/deposit_ratio_checks.jsonl"

    def __init__(
        self,
        *,
        symbol: str,
        threshold: float | None = None,
        log_path: str | None = None,
        operational_journal=None,
    ):
        self.symbol = str(symbol)
        self.threshold = None if threshold is None else float(threshold)
        self.log_path = Path(
            log_path or os.getenv("DEPOSIT_RATIO_CHECKS_PATH", self.DEFAULT_LOG_PATH)
        )
        self.operational_journal = operational_journal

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
        vault_valuation_price: float | None = None,
        block_number: int | None = None,
    ) -> None:
        record = {
            "ts": self._utc_timestamp(),
            "symbol": self.symbol,
            "deposit_ratio": float(deposit_ratio),
            "threshold": self.threshold,
            "vault_deposit_amount": float(vault_deposit_amount),
            "vault_paired_amount": float(vault_paired_amount),
            "paired_price_in_deposit": float(paired_price_in_deposit),
            "capital_target": float(capital_target),
        }
        if vault_valuation_price is not None:
            record["vault_valuation_price"] = float(vault_valuation_price)
        if block_number is not None:
            record["block_number"] = int(block_number)
        line = json.dumps(record, separators=(",", ":")) + "\n"

        if self.operational_journal is not None:
            try:
                self.operational_journal.append(
                    "vault_observation_recorded",
                    {**record, "source": "pre_trade"},
                    event_key=f"vault-observation:{uuid4().hex}",
                    occurred_at=record["ts"],
                    workflow="pre_trade",
                )
            except Exception as e:
                logger.warning(
                    f"Failed to append deposit ratio check to operational journal: {e}"
                )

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
