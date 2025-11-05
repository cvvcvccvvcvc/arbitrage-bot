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



realized = 0.1705655017404629
expected = 0.17007427295969338
realized_discrepancy_pct = (realized - expected) / expected * 100
print(realized_discrepancy_pct)