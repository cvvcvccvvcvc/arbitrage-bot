from utils import fetch_all_prices, check_trading_possibility, trade, trade_binance, reset_state, rebalance_futures, log_trade, test_trade
import signal
import time
import requests
import os
import datetime
import json
from web3 import Web3
from binance.client import Client
from dotenv import load_dotenv
from logger import setup_logger

STOP = False
def handle_sigint(signum, frame):
    global STOP
    STOP = True
signal.signal(signal.SIGINT, handle_sigint)
signal.signal(signal.SIGTERM, handle_sigint)


if __name__ == "__main__":
    logger = setup_logger()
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

    initial_dep_amnt = 130532965053289938844 / 10**18 #usdt_contract.functions.balanceOf(MY_ADDRESS).call() / 10**18 # 10 ** 18
    dep_amnt = initial_dep_amnt
    min_dep_pct = 0.7 # in %
    interval = 60
    counter = 0
    balance_state = None
    the_r_mistake = 0
    safe_mode = False
    while not STOP:
        try:
            dep_amnt = int(usdt_contract.functions.balanceOf(MY_ADDRESS).call() / 10**18) # 10 ** 18
            if balance_state is None or balance_state == 'changed': 
                balance_state = reset_state(w3, client, MY_ADDRESS, vault, lp_contract, usdt_contract, the_contract, initial_dep_amnt, min_dep_pct, CHAIN_ID, PRIVATE_KEY)
            if balance_state == 'ok':
                rebalance_futures(the_r_mistake)
            
            if balance_state is not False:
                pair_info = fetch_all_prices(monitor, client)
                pair = 'THE-USDT'
                details = pair_info[pair]

                logger.info(f"Проверка возможности арбитража для {pair}. safe_mode={safe_mode}")
                res = check_trading_possibility(pair, details)
                if res['THE-USDT'] > 0.4:
                    if safe_mode:
                        safe_mode = test_trade(1, MY_ADDRESS, vault, lp_contract, w3, CHAIN_ID, PRIVATE_KEY)
                    else:
                        logger.info(f"discrepancy = {res['THE-USDT']}. TRADE!")
                        trade_info = trade(dep_amnt, MY_ADDRESS, vault, lp_contract, w3, CHAIN_ID, PRIVATE_KEY)
                        if trade_info[1]:
                            qty_str, sell_order = trade_binance(client=client, symbol='THEUSDT', side='SELL', quantity=round(trade_info[1]/10**18, 4), price=None)
                        the_r_mistake += trade_info[1]/10**18 - float(qty_str)
                        counter += 1
                        balance_state = 'changed'
                        safe_mode = log_trade(TRADE_LOG_PATH, dep_amnt, trade_info, sell_order, res['THE-USDT'])

        except requests.HTTPError as e:
            logger.info(f"HTTP error: {e} (will retry in {interval}s)")
        except requests.RequestException as e:
            logger.info(f"Network error: {e} (will retry in {interval}s)")
        except Exception as e:
            logger.info(f"Unexpected error: {e} (will retry in {interval}s)")

        slept = 0.0
        step = 0.1
        while slept < interval and not STOP:
            time.sleep(min(step, interval - slept))
            slept += step