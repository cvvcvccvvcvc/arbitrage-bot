import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.observability.deposit_ratio_check_logger import (
    SharedDepositRatioCheckLogger,
)


def test_shared_deposit_ratio_check_logger_appends_jsonl_records(tmp_path):
    log_path = tmp_path / "shared" / "deposit_ratio_checks.jsonl"
    logger_one = SharedDepositRatioCheckLogger(
        symbol="THEUSDT",
        threshold=0.98,
        log_path=str(log_path),
    )
    logger_two = SharedDepositRatioCheckLogger(
        symbol="THEUSDC",
        threshold=0.95,
        log_path=str(log_path),
    )

    logger_one.log_check(
        deposit_ratio=0.74,
        vault_deposit_amount=1000.0,
        vault_paired_amount=2500.0,
        paired_price_in_deposit=0.1038,
        capital_target=1500.0,
    )
    logger_two.log_check(
        deposit_ratio=0.96,
        vault_deposit_amount=2000.0,
        vault_paired_amount=100.0,
        paired_price_in_deposit=0.1041,
        capital_target=2500.0,
    )

    lines = log_path.read_text(encoding="utf-8").splitlines()

    assert len(lines) == 2

    first = json.loads(lines[0])
    second = json.loads(lines[1])

    assert first["symbol"] == "THEUSDT"
    assert first["deposit_ratio"] == 0.74
    assert first["threshold"] == 0.98
    assert first["capital_target"] == 1500.0
    assert "network" not in first
    assert "action" not in first
    assert second["symbol"] == "THEUSDC"
    assert second["threshold"] == 0.95
