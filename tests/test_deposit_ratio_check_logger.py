import json
import sqlite3

from adapters.observability.deposit_ratio_check_logger import (
    SharedDepositRatioCheckLogger,
)
from adapters.persistence.operational_journal import SqliteOperationalJournal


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


def test_deposit_ratio_dual_write_uses_one_observation_timestamp(tmp_path):
    database_path = tmp_path / "operational.sqlite3"
    journal = SqliteOperationalJournal(
        database_path,
        run_id="run-1",
        symbol="SUSDC",
    )
    jsonl_path = tmp_path / "deposit_ratio_checks.jsonl"
    ratio_logger = SharedDepositRatioCheckLogger(
        symbol="SUSDC",
        log_path=str(jsonl_path),
        operational_journal=journal,
    )

    ratio_logger.log_check(
        deposit_ratio=0.75,
        vault_deposit_amount=300,
        vault_paired_amount=100,
        paired_price_in_deposit=1.0,
        capital_target=250,
        block_number=456,
    )

    jsonl_record = json.loads(jsonl_path.read_text())
    connection = sqlite3.connect(database_path)
    try:
        database_record = connection.execute(
            "SELECT observed_at, deposit_ratio, block_number, source FROM deposit_ratio_observations"
        ).fetchone()
    finally:
        connection.close()
    assert database_record == (jsonl_record["ts"], 0.75, 456, "pre_trade")


def test_journal_failure_does_not_prevent_compatible_ratio_jsonl(tmp_path):
    class FailingJournal:
        def append(self, *args, **kwargs):
            raise RuntimeError("database unavailable")

    jsonl_path = tmp_path / "deposit_ratio_checks.jsonl"
    ratio_logger = SharedDepositRatioCheckLogger(
        symbol="SUSDC",
        log_path=str(jsonl_path),
        operational_journal=FailingJournal(),
    )

    ratio_logger.log_check(
        deposit_ratio=0.75,
        vault_deposit_amount=300,
        vault_paired_amount=100,
        paired_price_in_deposit=1.0,
        capital_target=250,
    )

    assert json.loads(jsonl_path.read_text())["deposit_ratio"] == 0.75
