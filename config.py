import json
from dataclasses import dataclass
import os
from dotenv import load_dotenv

@dataclass
class BotConfig:
    deposit_token_amount: str
    test_deposit_token_amount: float
    min_expected_pnl: float
    short_interval: int
    interval: int
    long_interval: int
    deposit_ratio_thershold: float
    time_since_trade_safe_mode: int
    vol_threshold: float
    twap_period: int
    twap_drawdown_limit: float
    discrepancy_global_threshold: float
    zero_discrep_counter_need: int
    min_paired_pct_binance: float
    log_dir_path: str
    MY_ADDRESS: str
    test_trade_big_discrepancy_thr: float
    test_trade_big_discrepancy_sleep: int
    test_trade_good_discrepancy_thr: float
    test_trade_small_discrepancy_sleep: int
    test_trade_negative_discrepancy_sleep: int
    gas_amount_buy: float
    vol_window_seconds: int
    monitor_path: str


def load_bot_config() -> BotConfig:
    load_dotenv()
    pool = os.getenv("POOL")
    MY_ADDRESS = os.getenv("MY_ADDRESS")

    config_path = f"configs/params_{pool}.json"
    monitor_path = f"configs/monitor_{pool}.json"
    log_dir_path = f"trade_logs/trades_{pool}.json"

    with open(config_path) as f:
        data = json.load(f)

    # Добавляем путь к мониторингу
    data["monitor_path"] = monitor_path
    data['MY_ADDRESS'] = MY_ADDRESS
    data['log_dir_path'] = log_dir_path

    return BotConfig(**data)
