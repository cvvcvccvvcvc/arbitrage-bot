# from utils import fetch_all_prices, check_trading_possibility, build_sign_send, trade, trade_binance, reset_state, rebalance_futures, log_trade, test_trade
# import signal
# import csv, os, time
# import datetime
# import json
# from web3 import Web3
# from binance.client import Client
# from dotenv import load_dotenv
# from logger import setup_logger
# import threading
# import collections
# import time as _time
# import numpy as np
# from binance import ThreadedWebsocketManager


# logger = setup_logger()
# load_dotenv()
# GRAPHQL_KEY = os.getenv("GRAPHQL_KEY")
# MY_ADDRESS = Web3.to_checksum_address(os.getenv("MY_ADDRESS"))
# TO_ADDRESS = MY_ADDRESS
# BSC_RPC = os.getenv("BSC_RPC")
# PRIVATE_KEY = os.getenv("PRIVATE_KEY")
# BSCSCAN_API_KEY = os.getenv("BSCSCAN_API_KEY")
# CHAIN_ID = 56  
# API_KEY = os.getenv("BINANCE_API_KEY")
# API_SECRET = os.getenv("BINANCE_API_SECRET")
# TRADE_LOG_PATH = "trade_logs/trades.csv"

# monitor_file_path = "monitor.json"
# with open(monitor_file_path, "r") as f:
#     monitor = json.load(f)

# logger.info("Connecting to BSC RPC...")
# w3 = Web3(Web3.HTTPProvider(BSC_RPC))
# assert w3.is_connected(), "Не удалось подключиться к BSC RPC"
# logger.info("Подключено к BSC")

# logger.info("Loading  ABIs...")
# VAULT_ADDRESS = monitor['THE-USDT']['vault_address']
# with open(monitor['THE-USDT']['abi_path'], "r") as f:
#     contract_abi = json.load(f)
# vault = w3.eth.contract(address=VAULT_ADDRESS, abi=contract_abi)
# with open(monitor['THE-USDT']['abi_path_token'], "r") as f:
#     erc20_abi = json.load(f)
# lp_contract = w3.eth.contract(address=VAULT_ADDRESS, abi=erc20_abi)
# usdt_contract = w3.eth.contract(address='0x55d398326f99059fF775485246999027B3197955', abi=erc20_abi)
# the_contract = w3.eth.contract(address='0xF4C8E32EaDEC4BFe97E0F595AdD0f4450a863a11', abi=erc20_abi)
# logger.info("ABIs загружены")

# client = Client(API_KEY, API_SECRET, requests_params={'timeout': 30})

# logger.info("Starting price websocket...")

# initial_dep_amnt = 130532965053289938844 / 10**18 #usdt_contract.functions.balanceOf(MY_ADDRESS).call() / 10**18 # 10 ** 18
# dep_amnt = initial_dep_amnt
# min_dep_pct = 0.5
# counter = 0
# balance_state = None
# the_r_mistake = 0
# safe_mode = True
# VOL_WINDOW_SECONDS = 600
# VOL_THRESHOLD = 1.8
# MIN_TICKS_FOR_VOL = 5
# TWAP_PERIOD = 1200 
# long_wait = False
# zero_discrep_counter = 0
# zero_discrep_counter_need = 3 # if 3 times 0% disc -> long wait
# interval = 60
# long_interval = 600

# expected_discrepancy = 0.3
# test_amnt = 0.1



# lp_balance = lp_contract.functions.balanceOf(MY_ADDRESS).call()

# logger.info(F'withdraw {lp_balance/10**18} LP from vault')

# func = vault.functions.withdraw(lp_balance, Web3.to_checksum_address(MY_ADDRESS))
# withdraw_receipt = build_sign_send(func, w3, CHAIN_ID, PRIVATE_KEY, MY_ADDRESS)
import time
last_trade_time = time.time()
time.sleep(2)
print(time.time() - last_trade_time)
