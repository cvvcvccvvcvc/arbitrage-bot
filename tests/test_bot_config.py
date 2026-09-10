import json
from dataclasses import asdict
from pathlib import Path

import pytest

from settings.bot_config import BotConfig, load_bot_config


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PAIR_CONFIGS = sorted((PROJECT_ROOT / "configs").glob("params_*.json"))


@pytest.mark.parametrize("config_path", PAIR_CONFIGS, ids=lambda path: path.stem)
def test_load_tracked_pair_config_preserves_all_settings(config_path, monkeypatch):
    pair = config_path.stem.removeprefix("params_")
    monkeypatch.chdir(PROJECT_ROOT)
    monkeypatch.setenv("pair", pair)
    monkeypatch.setattr("settings.bot_config.load_dotenv", lambda: None)
    expected = json.loads(config_path.read_text())

    config = load_bot_config()

    actual = asdict(config)
    assert {key: actual[key] for key in expected} == expected
    assert config.log_dir_path == f"trade_logs/trades_{pair}.csv"


@pytest.mark.parametrize("removed_key", [
    "zero_discrep_counter_need",
    "gas_amount_buy",
    "min_diff_for_rebalance_spot_futures",
    "futures_share",
])
def test_obsolete_config_keys_are_rejected(removed_key):
    data = json.loads(PAIR_CONFIGS[0].read_text())
    data["log_dir_path"] = "unused.csv"
    data[removed_key] = 1

    with pytest.raises(TypeError, match=removed_key):
        BotConfig(**data)


def test_latency_risk_configuration_requires_enough_direct_pair_history():
    data = json.loads((PROJECT_ROOT / "configs/params_SUSDC.json").read_text())
    data["log_dir_path"] = "unused.csv"
    data["latency_risk_lookback_seconds"] = 100

    with pytest.raises(ValueError, match="at least 120 observations"):
        BotConfig(**data)


def test_latency_risk_configuration_rejects_routed_pair():
    data = json.loads((PROJECT_ROOT / "configs/params_SUSDC.json").read_text())
    data["log_dir_path"] = "unused.csv"
    data["additional_pair"] = "BNBUSDC"

    with pytest.raises(ValueError, match="only supported for direct"):
        BotConfig(**data)


@pytest.mark.parametrize("value", [-1, "nan", "inf"])
def test_latency_risk_configuration_rejects_invalid_floor(value):
    data = json.loads((PROJECT_ROOT / "configs/params_SUSDC.json").read_text())
    data["log_dir_path"] = "unused.csv"
    data["latency_risk_floor_bps"] = value

    with pytest.raises(ValueError, match="latency_risk_floor_bps"):
        BotConfig(**data)


def test_latency_risk_floor_requires_enabled_sigma_model():
    data = json.loads((PROJECT_ROOT / "configs/params_SUSDC.json").read_text())
    data["log_dir_path"] = "unused.csv"
    data["latency_risk_sigma_multiplier"] = 0

    with pytest.raises(ValueError, match="requires a positive"):
        BotConfig(**data)


def test_optimal_sizing_rejects_unvalidated_vault_orientation():
    data = json.loads((PROJECT_ROOT / "configs/params_SUSDC.json").read_text())
    data["log_dir_path"] = "unused.csv"
    data["vault_address"] = "0x0000000000000000000000000000000000000000"

    with pytest.raises(ValueError, match="validated Sonic"):
        BotConfig(**data)


@pytest.mark.parametrize("value", [-0.01, "nan", "inf"])
def test_route_increment_rejects_invalid_values(value):
    data = json.loads((PROJECT_ROOT / "configs/params_SUSDC.json").read_text())
    data["log_dir_path"] = "unused.csv"
    data["route_min_increment_usd"] = value

    with pytest.raises(ValueError, match="route_min_increment_usd"):
        BotConfig(**data)


def test_alternative_route_must_be_configured_as_one_validated_unit():
    data = json.loads((PROJECT_ROOT / "configs/params_SUSDC.json").read_text())
    data["log_dir_path"] = "unused.csv"
    data["alternative_additional_pair"] = ""

    with pytest.raises(ValueError, match="configured completely"):
        BotConfig(**data)
