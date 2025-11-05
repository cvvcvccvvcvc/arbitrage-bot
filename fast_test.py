from utils import fetch_all_prices, check_trading_possibility, trade, trade_binance, reset_state, rebalance_futures, log_trade, test_trade
import signal
import csv, os, time
import datetime
import json
from web3 import Web3
from binance.client import Client
from dotenv import load_dotenv
from logger import setup_logger
import threading
import collections
import time as _time
import numpy as np
from binance import ThreadedWebsocketManager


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

client = Client(API_KEY, API_SECRET, requests_params={'timeout': 30})

spot_price = float(client.get_symbol_ticker(symbol='THEUSDT')['price'])
spot_balance = client.get_asset_balance(asset='THE')
spot_qty = float(spot_balance['free'])  # доступные для торговли
print(f"Спот-позиция (THE): {spot_qty}")
futures_positions = client.futures_position_information()
futures_qty = 0.0
for pos in futures_positions:
    if pos['symbol'] == 'THEUSDT':
        futures_qty = float(pos['positionAmt'])  # может быть отрицательным (шорт)
        break
print(f"Фьючерсная позиция (THE): {futures_qty}")
position_diff = spot_qty + futures_qty
print(f"Разница позиций (спот − фьючерсы): {position_diff:.4f} THE")
position_diff_usdt = position_diff * spot_price
print(f"Разница позиций (спот − фьючерсы): {position_diff_usdt:.4f} USDT")

if position_diff_usdt > 6.0:
    trade_binance(client=client, symbol='THEUSDT', side='SELL', quantity=round(position_diff, 4), price=None)
