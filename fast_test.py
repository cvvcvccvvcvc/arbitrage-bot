from utils import fetch_all_prices, check_trading_possibility, trade, trade_binance, build_sign_send, reset_state
import signal
import time
import requests
import os
import datetime
import json
from web3 import Web3
from binance.client import Client
from dotenv import load_dotenv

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

monitor_file_path = "monitor.json"
with open(monitor_file_path, "r") as f:
    monitor = json.load(f)

print("Connecting to BSC RPC...")
w3 = Web3(Web3.HTTPProvider(BSC_RPC))
assert w3.is_connected(), "Не удалось подключиться к BSC RPC"
print("Подключено к BSC")


print("Loading  ABIs...")
VAULT_ADDRESS = monitor['THE-USDT']['vault_address']
with open(monitor['THE-USDT']['abi_path'], "r") as f:
    contract_abi = json.load(f)
vault = w3.eth.contract(address=VAULT_ADDRESS, abi=contract_abi)
with open(monitor['THE-USDT']['abi_path_token'], "r") as f:
    erc20_abi = json.load(f)
lp_contract = w3.eth.contract(address=VAULT_ADDRESS, abi=erc20_abi)
usdt_contract = w3.eth.contract(address='0x55d398326f99059fF775485246999027B3197955', abi=erc20_abi)
the_contract = w3.eth.contract(address='0xF4C8E32EaDEC4BFe97E0F595AdD0f4450a863a11', abi=erc20_abi)
print("ABIs загружены")

client = Client(API_KEY, API_SECRET, requests_params={'timeout': 30})

initial_dep_amnt = usdt_contract.functions.balanceOf(MY_ADDRESS).call() / 10**18
dep_amnt = initial_dep_amnt
min_dep_pct = 0.7 # in %
interval = 60
counter = 0
balance_state = None
the_r_mistake = 0

print(time.time())