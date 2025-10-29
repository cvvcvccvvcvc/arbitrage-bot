import os
import signal
import time
import datetime
import json
import requests
from dotenv import load_dotenv

load_dotenv()
GRAPHQL_KEY = os.getenv("GRAPHQL_KEY")

def fetch_price_binance(symbol, api_key, timeout):
    url = "https://api.binance.com/api/v3/ticker/price"
    params = {"symbol": symbol}
    headers = {}
    if api_key:
        headers["X-MBX-APIKEY"] = api_key
    resp = requests.get(url, params=params, headers=headers, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    return float(data["price"])



def fetch_price_graph(pool_id, graphql_url, timeout):
    global GRAPHQL_KEY
    pool_id = pool_id.lower()
    query = f"""
    {{
      pool(id: "{pool_id}") {{
        id
        token0 {{ symbol }}
        token1 {{ symbol }}
        token0Price
        token1Price
        totalValueLockedUSD
      }}
    }}
    """
    resp = requests.post(graphql_url, json={"query": query}, headers={'Accept': 'application/json','Authorization': 'Bearer {GRAPHQL_KEY}',},  timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    pool = data.get("data", {}).get("pool")
    if not pool:
        raise ValueError(f"pool {pool_id} not found in subgraph response")
    t0 = (pool.get("token0") or {}).get("symbol", "").upper()
    t1 = (pool.get("token1") or {}).get("symbol", "").upper()
    t0p = pool.get("token0Price")
    t1p = pool.get("token1Price")
    return float(t0p)



def fetch_all_prices():
    monitor_file_path = "monitor.json"
    with open(monitor_file_path, "r") as f:
        monitor = json.load(f)

    pair_info = {}
    for pair, details in monitor.items():
        pair_info[pair] = {}
        symbol = details['symbol']
        pool_id = details['pool_id']
        graphql_url = details['graphql_url']
        price_bin = fetch_price_binance(symbol, api_key=None, timeout=5)
        price_pool = fetch_price_graph(pool_id, graphql_url, timeout=5)
        now = datetime.datetime.now(datetime.UTC)

        pair_info[pair]['pool_id'] = pool_id
        pair_info[pair]['binance_fee'] = monitor[pair]['binance_fee']
        pair_info[pair]['graphql_url'] = graphql_url
        pair_info[pair]['price_bin'] = price_bin
        pair_info[pair]['now'] = now
        pair_info[pair]['price_pool'] = price_pool
        pair_info[pair]['allowed_deposit'] = monitor[pair]['allowed_deposit']

    return pair_info

def fetch_particular_prices(pair):
    monitor_file_path = "monitor.json"
    with open(monitor_file_path, "r") as f:
        monitor = json.load(f)
    details = monitor[pair]
    pair_info = {}
    pair_info[pair] = {}
    
    symbol = details['symbol']
    pool_id = details['pool_id']
    graphql_url = details['graphql_url']
    price_bin = fetch_price_binance(symbol, api_key=None, timeout=5)
    price_pool = fetch_price_graph(pool_id, graphql_url, timeout=5)
    now = datetime.datetime.now(datetime.UTC)

    pair_info[pair]['pool_id'] = pool_id
    pair_info[pair]['binance_fee'] = monitor[pair]['binance_fee']
    pair_info[pair]['graphql_url'] = graphql_url
    pair_info[pair]['price_bin'] = price_bin
    pair_info[pair]['now'] = now
    pair_info[pair]['price_pool'] = price_pool
    pair_info[pair]['allowed_deposit'] = monitor[pair]['allowed_deposit']

    return pair_info

def check_trading_possibility(pair, details, calc_additional_info=False):
    res = {}
    price_bin = details['price_bin']
    binance_fee = details['binance_fee']
    price_pool = details['price_pool']
    now = details['now']
    beautified_now = now.strftime("%Y-%m-%d %H:%M:%S")

    up_ntr = price_bin * (1 + binance_fee)
    dn_ntr = price_bin * (1 - binance_fee)
    in_ntr_1 = dn_ntr < price_pool < up_ntr
    if in_ntr_1:
        return False
    discrepancy = abs(dn_ntr / price_pool - 1) * 100
    print(f'{beautified_now}. {pair} has {discrepancy:.4f} % discrepancy')
    res[pair] = discrepancy
    return res
    # if price_pool < dn_ntr: # need USDT vault (upper one)
    #     pass
    # elif price_pool > up_ntr: # need THE vault (lower one)
    #     pass
    # return res


def trade(pair):
    pair_info = fetch_particular_prices(pair)
    pair, details = pair_info.items()
    res = check_trading_possibility(pair, details)
    if res:
        # deposit USDT
        
        # withdraw USDT + THE
        # sell THE on binance
        pass