import json
from dataclasses import dataclass
import math
import os
from dotenv import load_dotenv
from loguru import logger

@dataclass
class BotConfig:
    deposit_token_amount: str
    test_deposit_token_amount: float
    min_expected_pnl: float
    short_interval: int
    interval: int
    long_interval: int
    vol_threshold: float
    twap_period: int
    twap_drawdown_limit: float
    discrepancy_global_threshold: float
    min_paired_pct_binance: float
    min_deposit_wallet_to_rebalance: float
    vol_window_seconds: int
    symbol: str
    main_pair: str
    pool_id: str
    deposit_token_name: str
    paired_token_name: str
    additional_pair: str
    additional_token_name: str
    network: str
    vault_address: str
    vault_abi_path: str
    token_abi_path: str
    pool_abi_path: str
    deposit_token_adress: str
    paired_token_adress: str
    gas_token_adress: str
    CHAIN_ID: int
    MY_ADDRESS: str
    SECOND_ADDRESS: str
    DEPOSIT_ADDRESS: str
    log_dir_path: str
    futures_symbol: str
    max_deposit_amnt:int
    deposit_token_decimals: int
    paired_token_decimals: int
    alternative_main_pair: str = ""
    alternative_additional_pair: str = ""
    alternative_token_name: str = ""
    route_min_increment_usd: float = 0.05
    capital_sync_deadband_usd: float = 495.0
    skip_vol_check: bool = False
    enable_action_execution: bool = False
    wrapped_native_deposit: bool = False
    native_gas_reserve: float = 0.0
    exchange_deposit_token_reserve: float = 0.0
    enable_trade_csv_logging: bool = False
    enable_deposit_ratio_check_logging: bool = True
    latency_horizon_seconds: int = 0
    latency_risk_lookback_seconds: int = 0
    latency_risk_sigma_multiplier: float = 0.0
    latency_risk_floor_bps: float = 0.0

    def __post_init__(self) -> None:
        route_fields = (
            str(self.alternative_main_pair or "").upper(),
            str(self.alternative_additional_pair or "").upper(),
            str(self.alternative_token_name or "").upper(),
        )
        if any(route_fields) and not all(route_fields):
            raise ValueError("Alternative market exit route must be configured completely")
        route_increment = float(self.route_min_increment_usd)
        if not math.isfinite(route_increment) or route_increment < 0:
            raise ValueError("route_min_increment_usd must be finite and non-negative")
        if all(route_fields) and route_fields != ("SUSDT", "USDCUSDT", "USDT"):
            raise ValueError(
                "Only the validated SUSDT -> USDCUSDT alternative route is supported"
            )
        if all(route_fields) and (
            self.deposit_token_amount != "optimal"
            or self.symbol.upper() != "SUSDC"
            or self.paired_token_name.upper() != "S"
            or self.deposit_token_name.upper() != "USDC"
        ):
            raise ValueError(
                "The alternative route is only supported for the SUSDC bot in optimal mode"
            )
        if self.deposit_token_amount == "optimal":
            supported_orientation = (
                self.symbol == "SUSDC"
                and not self.additional_pair
                and self.network.upper() == "SONIC"
                and self.deposit_token_name.upper() == "USDC"
                and self.paired_token_name.upper() == "S"
                and self.vault_address.lower()
                == "0xc263e421df94bdf57b27120a9b7b8534a6901d95"
                and self.deposit_token_adress.lower()
                == "0x29219dd400f2bf60e5a23d13be72b486d4038894"
                and self.paired_token_adress.lower()
                == "0x039e2fb66102314ce7b64ce5ce3e5183bc94ad38"
            )
            if not supported_orientation:
                raise ValueError(
                    "deposit_token_amount=optimal is only supported for direct "
                    "trading on the validated Sonic USDC->S ICHI vault"
                )
        multiplier = float(self.latency_risk_sigma_multiplier)
        if not math.isfinite(multiplier) or multiplier < 0:
            raise ValueError("latency_risk_sigma_multiplier must be finite and non-negative")
        floor_bps = float(self.latency_risk_floor_bps)
        if not math.isfinite(floor_bps) or floor_bps < 0:
            raise ValueError("latency_risk_floor_bps must be finite and non-negative")
        if multiplier == 0:
            if floor_bps > 0:
                raise ValueError(
                    "latency_risk_floor_bps requires a positive latency_risk_sigma_multiplier"
                )
            return
        if self.additional_pair:
            raise ValueError("Latency risk is only supported for direct Binance pairs")
        if not isinstance(self.latency_horizon_seconds, int) or isinstance(
            self.latency_horizon_seconds, bool
        ):
            raise ValueError("latency_horizon_seconds must be an integer")
        if not isinstance(self.latency_risk_lookback_seconds, int) or isinstance(
            self.latency_risk_lookback_seconds, bool
        ):
            raise ValueError("latency_risk_lookback_seconds must be an integer")
        if self.latency_horizon_seconds <= 0:
            raise ValueError("latency_horizon_seconds must be positive")
        if not 2 <= self.latency_risk_lookback_seconds <= 1000:
            raise ValueError("latency_risk_lookback_seconds must be in [2, 1000]")
        if self.latency_risk_lookback_seconds - self.latency_horizon_seconds < 120:
            raise ValueError("Latency risk configuration must provide at least 120 observations")


def load_bot_config() -> BotConfig:
    load_dotenv()
    pair = os.getenv("pair")

    config_path = f"configs/params_{pair}.json"
    log_dir_path = f"trade_logs/trades_{pair}.csv"

    logger.info(f'Load {config_path} config')
    with open(config_path) as f:
        data = json.load(f)

    data['log_dir_path'] = log_dir_path

    return BotConfig(**data)
