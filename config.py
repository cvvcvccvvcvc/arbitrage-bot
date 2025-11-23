import json
from dataclasses import dataclass

@dataclass
class BotConfig:
    deposit_token_amount = 'full' # сколько депозитим токена с кошелькаы
    test_deposit_token_amount: float = 0.1 # тест трейд амаунт
    min_expected_pnl = 0.14
    short_interval: int = 30 # перерыв если тестовая позитивная или ошибка
    interval: int = 60 # если все как обычно. ждем расхождение
    long_interval: int = 600 # тестовая негативная или много раз ноль
    vol_window_seconds: int = 600 # по какому промежутку считаем волатильность?
    time_since_trade_safe_mode: int = 120 # сколько дает право торговать хорошая тестовая?
    vol_threshold: float = 2.2 # какая волатильность запрещает сделку
    twap_period: int = 1200 # по какому периоду считаем TWAP (надо брать с волта ичи)
    twap_drawdown_limit: float = -0.005 # какое расхождение с твапом норма?
    discrepancy_global_threshold: float = 0.2 # начиная с какого расхождения начинаем трейдить
    zero_discrep_counter_need: int = 3 # сколько раз нужно 0% расхождение, чтобы проверять реже (нужно для экономии запросов)
    min_paired_pct_binance = 0.26 # когда ребалансим
    monitor_path: str = 'monitor.json' # настройка
    log_dir_path:str = 'trade_logs/trades.csv'  # настройка
    MY_ADDRESS: str = '0x6236438eba62bb4c297d5db6281b092af6eeae3e'  # настройка
    test_trade_big_discrepancy_thr: float = 1.5 # расхождение больше которого не доверяем
    test_trade_big_discrepancy_sleep: int = 600 # сколько спим если расхождение большое (?)
    test_trade_good_discrepancy_thr: float = 0.15 # какое расхождение хорошее (?)
    test_trade_small_discrepancy_sleep: int = 120 # сколько ждем если расхождение малое
    test_trade_negative_discrepancy_sleep: int = 600 # сколько ждем если расхождение негативное
    gas_amount_buy = 10 # in deposit tokens. сколько закупаем газа если нужно
    vol_wait_seconds: int = 10 # сколько ждем если волатильность высокая?
 
