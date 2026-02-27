"""Tests for file-backed capital policy reader adapter."""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.config.file_capital_policy import FileCapitalPolicyReader


def _force_policy_check(reader: FileCapitalPolicyReader) -> bool:
    reader._last_check_time = 0.0
    reader._last_mtime = -1.0
    return reader.check_for_updates()


def test_reader_applies_initial_policy_target(tmp_path):
    policy_path = tmp_path / "capital_targets.json"
    policy_path.write_text(json.dumps({"THEUSDC": 1500.0}), encoding="utf-8")

    reader = FileCapitalPolicyReader(
        symbol="THEUSDC",
        initial_max_deposit=1000.0,
        check_interval=0.0,
        policy_path=str(policy_path),
    )
    assert reader.max_deposit_amnt == 1500.0


def test_reader_skips_change_below_threshold(tmp_path):
    policy_path = tmp_path / "capital_targets.json"
    policy_path.write_text(json.dumps({"THEUSDC": 1000.0}), encoding="utf-8")

    reader = FileCapitalPolicyReader(
        symbol="THEUSDC",
        initial_max_deposit=1000.0,
        check_interval=0.0,
        policy_path=str(policy_path),
    )
    assert reader.max_deposit_amnt == 1000.0

    policy_path.write_text(json.dumps({"THEUSDC": 1050.0}), encoding="utf-8")
    assert _force_policy_check(reader) is False
    assert reader.max_deposit_amnt == 1000.0


def test_reader_applies_disable_to_zero(tmp_path):
    policy_path = tmp_path / "capital_targets.json"
    policy_path.write_text(json.dumps({"THEUSDC": 1000.0}), encoding="utf-8")

    reader = FileCapitalPolicyReader(
        symbol="THEUSDC",
        initial_max_deposit=1000.0,
        check_interval=0.0,
        policy_path=str(policy_path),
    )
    assert reader.max_deposit_amnt == 1000.0

    policy_path.write_text(json.dumps({"THEUSDC": 0.0}), encoding="utf-8")
    assert _force_policy_check(reader) is True
    assert reader.max_deposit_amnt == 0.0


def test_reader_handles_missing_file(tmp_path):
    reader = FileCapitalPolicyReader(
        symbol="THEUSDC",
        initial_max_deposit=1000.0,
        check_interval=0.0,
        policy_path=str(tmp_path / "missing.json"),
    )
    assert reader.max_deposit_amnt == 1000.0
    assert _force_policy_check(reader) is False
