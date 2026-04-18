import json
from dataclasses import dataclass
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
    deposit_ratio_thershold: float
    vol_threshold: float
    twap_period: int
    twap_drawdown_limit: float
    discrepancy_global_threshold: float
    zero_discrep_counter_need: int
    min_paired_pct_binance: float
    min_deposit_wallet_to_rebalance: float
    gas_amount_buy: float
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
    min_diff_for_rebalance_spot_futures:int
    futures_share:float
    deposit_token_decimals: int
    paired_token_decimals: int
    capital_sync_deadband_usd: float = 495.0
    skip_vol_check: bool = False
    enable_action_execution: bool = False
    wrapped_native_deposit: bool = False
    native_gas_reserve: float = 0.0
    exchange_deposit_token_reserve: float = 0.0
    enable_trade_csv_logging: bool = False
    enable_deposit_ratio_check_logging: bool = True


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
