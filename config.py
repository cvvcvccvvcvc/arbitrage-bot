import json
from dataclasses import dataclass

@dataclass
class BotConfig:
    vol_window_seconds: int = 600 # 600 / 100 - test
    vol_threshold: float = 2.2 # 2.2 / 10 - test
    twap_period: int = 1200 # 1200 / 100 - test
    twap_drawdown_limit: float = -0.005 # -0.005 / -100 - test
    discrepancy_global_threshold: float = 0.15
    zero_discrep_counter_need: int = 3
    vol_wait_seconds: int = 10 # 100 / 10 - test
    deposit_token_amount = 'full' # / full / float - test
    short_interval: int = 60
    interval: int = 60
    long_interval: int = 600
    safe_timeout: int = 600
    monitor_path: str = 'monitor.json'
    log_dir_path:str = 'trade_logs/trades.csv'
    MY_ADDRESS: str = '0x6236438eba62bb4c297d5db6281b092af6eeae3e'
    min_paired_pct_binance = 0.26
    test_trade_big_discrepancy_thr: float = 1.5
    test_trade_big_discrepancy_sleep: int = 600
    test_trade_good_discrepancy_thr: float = 0.15
    test_trade_small_discrepancy_sleep: int = 120
    test_trade_negative_discrepancy_sleep: int = 600
    test_deposit_token_amount: float = 0.1
    gas_amount_buy = 10 # in deposit tokens
 
