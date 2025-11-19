from utils import fetch_price_binance, fetch_all_prices, check_trading_possibility, trade, trade_binance, reset_state, log_trade, test_trade, rebalance
import signal
import csv, os, time
import datetime
import json
from web3 import Web3
from binance.client import Client
from dotenv import load_dotenv
# from logger import setup_logger
import threading
import collections
import time as _time
import numpy as np
from binance import ThreadedWebsocketManager
from logger import logger

STOP = False
def handle_sigint(signum, frame):
    global STOP
    STOP = True
signal.signal(signal.SIGINT, handle_sigint)
signal.signal(signal.SIGTERM, handle_sigint)

# --- callback для тиков (aggTrade) ---
def _aggtrade_callback(msg):
    """
    msg формат aggTrade от python-binance: содержит ключ 'p' (price) и 'T' (tradeTime)
    """
    try:
        # price может быть строкой
        price = None
        if 'p' in msg:
            price = float(msg['p'])
            ts = float(msg.get('T', _time.time() * 1000)) / 1000.0
        else:
            # иногда структура другая (вложено в 'data')
            data = msg.get('data', {})
            if 'p' in data:
                price = float(data['p'])
                ts = float(data.get('T', _time.time() * 1000)) / 1000.0
            else:
                return
        with price_lock:
            # храним (timestamp_seconds, price)
            price_window.append((ts, price))
    except Exception as e:
        # не ломаем поток из-за ошибок парсинга
        # можно логировать при необходимости
        pass

def compute_annual_volatility(window_seconds, TWAP_PERIOD, interval=1):
    with price_lock: 
        data = list(price_window)
    if len(data) < 2:
        logger.info(f"Недостаточно данных для расчета волатильности {len(data)} < 2")
        return 0, 0
    
    times = np.array([t for t, p in data], dtype=int)
    prices = np.array([p for t, p in data], dtype=float)

    if (times[-1] - times[0]) < window_seconds or (times[-1] - times[0]) < TWAP_PERIOD:
        logger.info(f"Недостаточно данных для расчета {times[-1] - times[0]} < {window_seconds} or < {TWAP_PERIOD}")
        return 0, 0
    
    end_t = times[-1]
    start_t = end_t - window_seconds
    mask = times >= start_t
    times = times[mask]
    prices = prices[mask]

    # 2. интерполируем на равные секунды
    interpolated = []
    ts_start, ts_end = times[0], times[-1]
    grid = np.arange(ts_start, ts_end + 1, interval)
    last_price = prices[-1]
    i = 0
    for ts in grid:
        while i < len(prices) and times[i] <= ts:
            last_price = prices[i]
            i += 1
        interpolated.append(last_price)

    interpolated = np.array(interpolated, dtype=float)
    
    # 3. лог-доходности
    logrets = np.diff(np.log(interpolated))
    if len(logrets) == 0:
        return 0.0, 0.0
    
    # 4. стандартное отклонение * sqrt(annualizer)
    sigma = np.std(logrets, ddof=1) * np.sqrt(365 * 24 * 60 * 60)
    
    try:
        total_seconds = int(ts_end - ts_start + 1)
        take_seconds = min(int(TWAP_PERIOD), total_seconds)
        twap_vals = interpolated[-take_seconds:]
        twap = float(np.mean(twap_vals))
    except Exception as e:
        logger.info(f"Ошибка при расчете TWAP: {e}")
    
    # защита от NaN
    if not np.isfinite(sigma):
        return 0.0, 0.0
    
    vol = float(sigma)
    if start_t > 0:
        return vol, twap
        
def ensure_ws_running(twm, api_key, api_secret, symbol):
    # если твоя версия ThreadedWebsocketManager не даёт is_alive, можно хранить флаг руками
    if twm is None:
        twm = start_price_ws(api_key, api_secret, symbol)
        logger.info("Started new WebSocket manager")
        return twm

    # бинансовский TWM не всегда честно говорит, что умер,
    # но если мы поймали много ошибок от него подряд,
    # можно его принудительно рестартануть:
    return twm


# --- запуск WebsocketManager до основного цикла ---
def start_price_ws(api_key, api_secret, symbol='THEUSDT'):
    """
    Запускает ThreadedWebsocketManager в отдельном потоке; возвращает объект twm.
    symbol — как в Binance (например 'THEUSDT').
    """
    twm = ThreadedWebsocketManager(api_key=api_key, api_secret=api_secret)
    twm.start()
    # используем aggTrade stream — даёт частые тики с ключом 'p'
    twm.start_aggtrade_socket(callback=_aggtrade_callback, symbol=symbol)
    return twm

price_window = collections.deque(maxlen=5000)  # храним до 6000 тиков (регулируйте)
price_lock = threading.Lock()

if __name__ == "__main__":
    # logger = setup_logger()
    load_dotenv()
    GRAPHQL_KEY = os.getenv("GRAPHQL_KEY")
    MY_ADDRESS = Web3.to_checksum_address(os.getenv("MY_ADDRESS"))
    TO_ADDRESS = MY_ADDRESS
    BSC_RPC = os.getenv("BSC_RPC")
    PRIVATE_KEY = os.getenv("PRIVATE_KEY")
    BSCSCAN_API_KEY = os.getenv("BSCSCAN_API_KEY")
    CHAIN_ID = 56  
    API_KEY = os.getenv("BINANCE_API_KEY")
    API_SECRET = os.getenv("BINANCE_API_SECRET")
    TRADE_LOG_PATH = "trade_logs/trades.csv"

    monitor_file_path = "monitor.json"
    with open(monitor_file_path, "r") as f:
        monitor = json.load(f)

    logger.info("Connecting to BSC RPC...")
    w3 = Web3(Web3.HTTPProvider(BSC_RPC))
    assert w3.is_connected(), "Не удалось подключиться к BSC RPC"
    logger.info("Подключено к BSC")

    logger.info("Loading  ABIs...")
    VAULT_ADDRESS = monitor['THE-USDT']['vault_address']
    with open(monitor['THE-USDT']['abi_path'], "r") as f:
        contract_abi = json.load(f)
    vault = w3.eth.contract(address=VAULT_ADDRESS, abi=contract_abi)
    with open(monitor['THE-USDT']['abi_path_token'], "r") as f:
        erc20_abi = json.load(f)
    lp_contract = w3.eth.contract(address=VAULT_ADDRESS, abi=erc20_abi)
    usdt_contract = w3.eth.contract(address='0x55d398326f99059fF775485246999027B3197955', abi=erc20_abi)
    the_contract = w3.eth.contract(address='0xF4C8E32EaDEC4BFe97E0F595AdD0f4450a863a11', abi=erc20_abi)
    logger.info("ABIs загружены")

    client = Client(API_KEY, API_SECRET, requests_params={'timeout': 30})

    twm = None

    initial_dep_amnt = 252.65
    dep_amnt = initial_dep_amnt
    min_dep_pct = 0.5
    counter = 0
    balance_state = None
    safe_mode = True
    VOL_WINDOW_SECONDS = 600
    VOL_THRESHOLD = 2.2
    MIN_TICKS_FOR_VOL = 5
    TWAP_PERIOD = 1200 
    long_wait = False
    zero_discrep_counter = 0
    zero_discrep_counter_need = 3 # if 3 times 0% disc -> long wait
    interval = 60
    long_interval = 600
    last_trade_time = time.time() 
    SAFE_TIMEOUT = 600  # секунд (10 минут)
    no_wait = False

    # if balance_state is None or balance_state == 'changed': 
    #     balance_state = reset_state(w3, client, MY_ADDRESS, vault, lp_contract, usdt_contract, the_contract, initial_dep_amnt, min_dep_pct, CHAIN_ID, PRIVATE_KEY)
                
    while not STOP:
        try:
            twm = ensure_ws_running(twm, API_KEY, API_SECRET, 'THEUSDT')
            if zero_discrep_counter >= zero_discrep_counter_need:
                long_wait = True
                
            current_vol, twap = compute_annual_volatility(VOL_WINDOW_SECONDS, TWAP_PERIOD)
            vol_decision = current_vol >= VOL_THRESHOLD or current_vol == 0 # True - не даем торговать (высокая вол)
            current_price = fetch_price_binance(client, 'THEUSDT')
            twap_decision = (current_price - twap) / current_price < -0.005  # True - не даем торговать (цена падает)
            if vol_decision or twap_decision:
                logger.info(f"High volatility ({current_vol:.2f} >= {VOL_THRESHOLD}) OR twap {twap:.4f} >> price {current_price:.4f}")
                time.sleep(100)
            else:
                dep_amnt = int(usdt_contract.functions.balanceOf(MY_ADDRESS).call() / 10**18) # 10 ** 18
                if balance_state is None or balance_state == 'changed': 
                    balance_state = reset_state(w3, client, MY_ADDRESS, vault, lp_contract, usdt_contract, the_contract, initial_dep_amnt, min_dep_pct, CHAIN_ID, PRIVATE_KEY)
                
                time_since_trade = time.time() - last_trade_time
                if time_since_trade > SAFE_TIMEOUT and not safe_mode:
                    safe_mode = True
                if balance_state is not False:
                    pair_info = fetch_all_prices(monitor, client)
                    pair = 'THE-USDT'
                    details = pair_info[pair]

                    res = check_trading_possibility(pair, details) 
                    discrepancy = res['THE-USDT'] 
                    logger.info(f'{pair} has {discrepancy:.4f} % discrepancy. twap {twap:.4f}, vol {current_vol:.4f}. safe {safe_mode}. long_wait {long_wait}')      
                    if discrepancy == 0:
                        zero_discrep_counter += 1
                    else:
                        zero_discrep_counter = 0
                        long_wait = False
                    if discrepancy > 0.4:
                        try:
                            if safe_mode:
                                safe_mode, no_wait = test_trade(1, client, MY_ADDRESS, vault, lp_contract, w3, CHAIN_ID, PRIVATE_KEY, discrepancy)
                            else:
                                logger.info(f"---НАСТОЯЩАЯ СДЕЛКА---")
                                trade_info = trade(dep_amnt, MY_ADDRESS, vault, lp_contract, w3, CHAIN_ID, PRIVATE_KEY)
                                the_r = round(trade_info[1]/10**18, 4)
                                the_r_remains_to_trade = the_r

                                the_spot_balance = float(client.get_asset_balance(asset='THE')['free'])
                                if the_r_remains_to_trade <= the_spot_balance:
                                    qty_str, sell_order = trade_binance(client=client, symbol='THEUSDT', side='SELL', quantity=the_r_remains_to_trade, price=None)
                                    the_r_remains_to_trade = 0
                                else:
                                    trade_qnty = the_spot_balance
                                    the_r_remains_to_trade = the_r - the_spot_balance
                                    qty_str, sell_order = trade_binance(client=client, symbol='THEUSDT', side='SELL', quantity=trade_qnty, price=None)
                                    account_info = client.get_account()
                                    usdt_balance_binance = float(next((asset['free'] for asset in account_info['balances'] if asset['asset'] == 'USDT'), None))
                                    res = rebalance(w3, client, MY_ADDRESS, usdt_balance_binance, the_contract, PRIVATE_KEY, CHAIN_ID)
                                    the_spot_balance = client.get_asset_balance(asset='THE')
                                    qty_str, sell_order = trade_binance(client=client, symbol='THEUSDT', side='SELL', quantity=the_r_remains_to_trade, price=None)
                                    # combine 2 trades into 1 info -> log trade

                                counter += 1
                                balance_state = 'changed'
                                safe_mode = log_trade(TRADE_LOG_PATH, dep_amnt, trade_info, sell_order, discrepancy, safe_mode)
                                    

                            last_trade_time = time.time()
                        except Exception as e:
                            logger.info(f'Error in trade block {e}')
                            balance_state = 'changed'
                            no_wait = True
        except Exception as e:
            logger.info(f"Unexpected error: {e} (will retry in {interval}s)")

        slept = 0.0
        step = 0.1
        if no_wait:
            no_wait = False
        elif long_wait:
            while slept < long_interval and not STOP:
                time.sleep(min(step, long_interval - slept))
                slept += step
        else:
            while slept < interval and not STOP:
                time.sleep(min(step, interval - slept))
                slept += step
    try:
        twm.stop()
    except Exception:
        pass
