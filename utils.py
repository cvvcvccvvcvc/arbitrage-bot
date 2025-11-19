import os
import signal
import time
import datetime
import json
import requests
from dotenv import load_dotenv
from web3 import Web3
# import logging
from logger import logger
import csv

# logger = logging.getLogger("arb")
load_dotenv()
GRAPHQL_KEY = os.getenv("GRAPHQL_KEY")

def fetch_price_binance(client, symbol):
    """Возвращает текущую цену токена на Binance (spot)."""
    ticker = client.get_symbol_ticker(symbol=symbol)
    return float(ticker["price"])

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
    resp = requests.post(graphql_url, json={"query": query}, headers={'Accept': 'application/json','Authorization': f'Bearer {GRAPHQL_KEY}',},  timeout=timeout)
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

def fetch_all_prices(monitor, client):
    pair_info = {}
    for pair, details in monitor.items():
        pair_info[pair] = {}
        symbol = details['symbol']
        pool_id = details['pool_id']
        graphql_url = details['graphql_url']
        price_bin = fetch_price_binance(client, symbol)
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
    tradeble = dn_ntr > price_pool
    if tradeble:
      discrepancy = abs(dn_ntr / price_pool - 1) * 100
    else:
      discrepancy = 0
    res[pair] = discrepancy
    return res


def get_sqrt_price(w3, POOL_ADDRESS):
    # СВЕРЯТЬ ТИК В global state ПУЛА и tick VAULT
    abi_path = f"abis/{POOL_ADDRESS}.json"
    abi = json.load(open(abi_path))
    contract = w3.eth.contract(address=POOL_ADDRESS, abi=abi)
    g_s = contract.functions.globalState().call()
    return g_s[0]

def get_nonce(address, w3):
  return w3.eth.get_transaction_count(address)

def build_sign_send(func_tx, w3, CHAIN_ID, PRIVATE_KEY, MY_ADDRESS, value=0):
  tx_dict = {
    "from": MY_ADDRESS,
    "nonce": get_nonce(MY_ADDRESS, w3),
    "value": value,
    "chainId": CHAIN_ID,
    "gasPrice": w3.eth.generate_gas_price() or w3.eth.gas_price,
  }
  tx = func_tx.build_transaction(tx_dict)
  try:
    gas_est = w3.eth.estimate_gas(tx)
  except Exception as e:
    logger.warning(f"estimate_gas failed: {e}")
    if "execution reverted" in str(e):
        print("REVERT:", str(e))
    gas_est = 300_000
  tx["gas"] = int(gas_est * 1.1)
  signed = w3.eth.account.sign_transaction(tx, PRIVATE_KEY)
  try:
      tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
  except Exception as e:
      logger.warning(f'Ошибка в отправке транзакции. Возможно дело в газе')
      # check bnb amount in wallet
      # if less than threshold:
      #     заводим USDT на биржу
      #     чекаем баланс раз в период
      #     если появился, покупаем BNB
      #     выводим BNB
      #     мониторим кошелек. когда придет, идем дальше
  logger.debug(f"tx sent: {tx_hash.hex()}")
  receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=600)
  return receipt

def fetch_output(receipt, MY_ADDRESS):
  transfer_topic = Web3.keccak(text="Transfer(address,address,uint256)").hex()
  result = {}
  for log in receipt.logs:
    if log.topics[0].hex() == transfer_topic:
      from_addr = "0x" + log.topics[1].hex()[-40:]
      to_addr = "0x" + log.topics[2].hex()[-40:]
      token_address = log.address
      value = int.from_bytes(log.data, byteorder='big')
      if to_addr.lower() == MY_ADDRESS.lower():
        if token_address not in result:
          result[token_address] = 0
        result[token_address] += value
        # print(f"From: {from_addr}, To: {to_addr}, Value (raw): {value}")
  return result

def trade(amnt, MY_ADDRESS, vault, lp_contract, w3, CHAIN_ID, PRIVATE_KEY):
    dep_token_amnt = int(amnt * 10**18)
    logger.info(f'deposit {dep_token_amnt} USDT to vault')
    func = vault.functions.deposit(dep_token_amnt, 0, Web3.to_checksum_address(MY_ADDRESS))
    receipt = build_sign_send(func, w3, CHAIN_ID, PRIVATE_KEY, MY_ADDRESS)

    time.sleep(1) # чтобы успел точно подтянуться
    lp_balance = lp_contract.functions.balanceOf(MY_ADDRESS).call()

    logger.info(F'withdraw {lp_balance/10**18} LP from vault')

    func = vault.functions.withdraw(lp_balance, Web3.to_checksum_address(MY_ADDRESS))
    withdraw_receipt = build_sign_send(func, w3, CHAIN_ID, PRIVATE_KEY, MY_ADDRESS)

    output = fetch_output(withdraw_receipt, MY_ADDRESS)

    sqrt_price = get_sqrt_price(w3, POOL_ADDRESS="0x98A0004b8E9fE161369528A2e07De56c15A27D76")
    usdt_d = dep_token_amnt
    usdt_r = output.get('0x55d398326f99059fF775485246999027B3197955', 0)
    the_r  = output.get('0xF4C8E32EaDEC4BFe97E0F595AdD0f4450a863a11', 0)
    if the_r:
        realized_price = (usdt_d - usdt_r) / the_r
    else:
        logger.info(f'the_r {the_r:5f} output {output}')
    price = 1 / (sqrt_price/2**96)**2
    the_r_in_usdt = the_r/10**18 * price
    the_r_pct = the_r_in_usdt / (usdt_r/10**18 + the_r_in_usdt) * 100
    logger.info(f'realized_price {realized_price} (true:{price}) в THE вернулось {the_r_pct:.2f} %')
    return (usdt_r, the_r, realized_price, price)


from decimal import Decimal, ROUND_DOWN
from binance.client import Client

def _get_lot_filters(client: Client, symbol: str):
    info = client.get_symbol_info(symbol)
    if not info:
        raise ValueError(f"Symbol info not found: {symbol}")
    for f in info.get("filters", []):
        if f["filterType"] == "LOT_SIZE":
            return {
                "minQty": Decimal(f["minQty"]),
                "maxQty": Decimal(f["maxQty"]),
                "stepSize": Decimal(f["stepSize"])
            }
    raise ValueError("LOT_SIZE filter not found for symbol " + symbol)

def _floor_to_step(qty: Decimal, step: Decimal):
    # rounds down to nearest multiple of step
    if step == 0:
        return qty
    # compute number of steps (integer)
    n = (qty / step).to_integral_value(rounding=ROUND_DOWN)
    return (n * step).normalize()

def trade_binance(client: Client, symbol: str, side: str, quantity: float, price: float = None):
    try:
        symbol = symbol.upper()
        qty = Decimal(str(quantity))

        filters = _get_lot_filters(client, symbol)
        min_q = filters["minQty"]
        max_q = filters["maxQty"]
        step = filters["stepSize"]

        adj_qty = _floor_to_step(qty, step)

        if adj_qty < min_q:
            logger.info(f"После округления количество {adj_qty} < minQty {min_q}. Попробуйте увеличить quantity.")
            return None
        if adj_qty > max_q:
            logger.info(f"После округления количество {adj_qty} > maxQty {max_q}. Уменьшите quantity.")
            return None

        qty_str = format(adj_qty, 'f')

        if price is None:
            order = client.create_order(
                symbol=symbol,
                side=side,
                type='MARKET',
                quantity=qty_str
            )
        else:
            order = client.create_order(
                symbol=symbol,
                side=side,
                type='LIMIT',
                timeInForce='GTC',
                quantity=qty_str,
                price=str(price)
            )
        sell_the_binance = float(order.get('origQty'))
        get_usdt_binance = float(order.get('cummulativeQuoteQty'))
        logger.info(f"Продал на бинансе {sell_the_binance:.4f} THE за {get_usdt_binance:.4f} USDT")
        return qty_str, order

    except Exception as e:
        logger.info(f"Ошибка при создании ордера:{e}")
        return None
    
def rebalance(w3, client, MY_ADDRESS, usdt_balance, the_contract, PRIVATE_KEY, CHAIN_ID):
    # весь usdt выводим с биржи
    network = 'BSC'
    if usdt_balance > 10:
        result = client.withdraw(
            coin='USDT',
            address=MY_ADDRESS,
            amount=usdt_balance,
            network=network
        )
        logger.info(f'Withdraw {usdt_balance:.2f} USDT from Binance')
    else:
        logger.info(f"USDT на бирже {usdt_balance:.2f} меньше 10. No withdraw")

    # всю тену на биржу заводим
    the_wallet = the_contract.functions.balanceOf(MY_ADDRESS).call()
    if the_wallet/10**18 > 10:
        dep_address = Web3.to_checksum_address('0x8e0f7837d405a880c47f7c1fbd1551e3f167e63e')
        transfer_func = the_contract.functions.transfer(dep_address, the_wallet)
        receipt = build_sign_send(transfer_func, w3, CHAIN_ID=CHAIN_ID, PRIVATE_KEY=PRIVATE_KEY, MY_ADDRESS=MY_ADDRESS)
        delay = 600
        logger.info(f'Transfer {the_wallet / 10**18:.2f} THE to Binance done. {delay} sec break')
        time.sleep(delay)  # wait for deposit to appear on binance
    else:
        logger.info(f'THE in wallet {the_wallet / 10**18:.2f} < 10. No deposit')
    return True

def reset_state(w3, client, MY_ADDRESS, vault, lp_contract, usdt_contract, the_contract, initial_dep_amnt, min_dep_pct, CHAIN_ID, PRIVATE_KEY):
    # check lp balance. if exists - withdraw
    lp_balance = lp_contract.functions.balanceOf(MY_ADDRESS).call()
    if lp_balance > 0.01:
        logger.info(f'LP balance {lp_balance/10**18} exists. Withdrawing first.')
        try:
            func = vault.functions.withdraw(lp_balance, Web3.to_checksum_address(MY_ADDRESS))
            receipt = build_sign_send(func, w3, CHAIN_ID, PRIVATE_KEY, MY_ADDRESS)
            output = fetch_output(receipt, MY_ADDRESS)
            the_r  = output.get('0xF4C8E32EaDEC4BFe97E0F595AdD0f4450a863a11', 0)
            try:
                trade_binance(client=client, symbol='THEUSDT', side='SELL', quantity=round(the_r/10**18, 4), price=None)
            except Exception as e:
                logger.warning(f'unable to sell THE {the_r:.4f} на бинансе (вероятно < 5$)')
        except:
            return False

    # CHECK WALLET
    usdt_balance_wallet = usdt_contract.functions.balanceOf(MY_ADDRESS).call() / 10**18
    wallet = initial_dep_amnt * min_dep_pct <= usdt_balance_wallet # больше минимального депозита
    the_balance_wallet = the_contract.functions.balanceOf(MY_ADDRESS).call() / 10**18    

    # CHECK BINANCE
    account_info = client.get_account()
    usdt_balance_binance = float(next((asset['free'] for asset in account_info['balances'] if asset['asset'] == 'USDT'), None))
    the_balance_binance =float(next((asset['free'] for asset in account_info['balances'] if asset['asset'] == 'THE'), None))
    the_price = float(client.get_symbol_ticker(symbol='THEUSDT')['price'])
    the_balance_in_usdt = the_balance_binance * the_price # it must be at least 50 % of wallet balance
    binance = the_balance_in_usdt > usdt_balance_wallet * 0.3
    # print(f'the_balance_in_usdt {the_balance_in_usdt}, usdt_balance_wallet {usdt_balance_wallet}.')

    # the_balance_wallet_in_usdt = the_balance_wallet * the_price
    # if the_balance_wallet_in_usdt > 5:
    #     logger.info(f'THE in wallet {the_balance_wallet_in_usdt} > 5 USDT. Selling it first. Test trade accomulated')

    if wallet and binance:
        logger.info(f'Reserves are Good. Wallet:{usdt_balance_wallet:.2f} USDT. MinDep amnt:{initial_dep_amnt * min_dep_pct:.2f}. Binance:{the_balance_in_usdt:.2f} THE (in USD). It is {the_balance_in_usdt/usdt_balance_wallet*100:.2f} %')
        return 'ok'
    else:
        logger.info(f'Reserves are Bad. Rebalance triggered!\nWallet:{usdt_balance_wallet:.2f} USDT. MinDep amnt:{initial_dep_amnt * min_dep_pct:.2f}. Binance:{the_balance_in_usdt:.2f} THE (in USD). It is {the_balance_in_usdt/usdt_balance_wallet*100:.2f} %')
        try:
            res = rebalance(w3, client, MY_ADDRESS, usdt_balance_binance, the_contract, PRIVATE_KEY, CHAIN_ID)
            if res:
                # check spot - futures discrepancy (with good reserves). TEST TRADES MISTAKE CLOSES HERE
                spot_price = float(client.get_symbol_ticker(symbol='THEUSDT')['price'])
                spot_balance = client.get_asset_balance(asset='THE')
                spot_qty = float(spot_balance['free'])  # доступные для торговли
                futures_positions = client.futures_position_information()
                futures_qty = 0.0
                for pos in futures_positions:
                    if pos['symbol'] == 'THEUSDT':
                        futures_qty = float(pos['positionAmt'])  # может быть отрицательным (шорт)
                        break
                position_diff = spot_qty + futures_qty
                position_diff_usdt = position_diff * spot_price
                logger.info(f'spot {spot_qty:.4f}, futures {futures_qty:.4f}. diff {position_diff}. usdt_diff {position_diff_usdt} ')
                if position_diff_usdt > 6.0:
                    logger.info(f"Разница спот − фьючерсы: {position_diff_usdt:.4f} USDT > 6. Продаю на бинансе")
                    trade_binance(client=client, symbol='THEUSDT', side='SELL', quantity=round(position_diff, 4), price=None)
                
                return 'ok'
            else:
                return False
        except:
            logger.info('Reserves are Bad. Rebalance unknown error!')
            return False

def rebalance_futures(the_r_mistake):
    return None

def log_trade(TRADE_LOG_PATH, dep_amnt, trade_info, sell_order, expected_discrepancy_pct, safe_mode):
    # get from order get_usdt_binance sell_the_binance
    sell_the_binance = float(sell_order['origQty'])
    get_usdt_binance = float(sell_order['cummulativeQuoteQty'])
    realized_sell_price = get_usdt_binance/sell_the_binance
    get_usdt_wallet = float(trade_info[0]) / 10**18
    get_the_wallet = float(trade_info[1]) / 10**18
    realized_buy_price = float(trade_info[2])
    realized_discrepancy_pct = (realized_sell_price / realized_buy_price - 1) * 100
    USDT_left = get_usdt_wallet + get_usdt_binance
    THE_left = get_the_wallet - sell_the_binance
    VALUE_left = USDT_left + THE_left * realized_sell_price
    gas_fees = 0#0.03 * 2 #### МОЖНО ВЫТАЩИТЬ ИЗ РЕСИПТА
    PnL_with_gas = VALUE_left - dep_amnt - gas_fees
    PnL_with_gas_pct = ((VALUE_left - gas_fees) / dep_amnt) * 100 - 100

    ts = sell_order.get("transactTime", int(time.time()))
    if ts > 1e12:
        ts /= 1000
    timestamp_str = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

    # --- Новый блок: создание директории, если её нет ---
    log_dir = os.path.dirname(TRADE_LOG_PATH)
    if log_dir and not os.path.exists(log_dir):
        try:
            os.makedirs(log_dir, exist_ok=True)
            logger.info(f"Создана директория для логов: {log_dir}")
        except OSError as e:
            logger.error(f"Не удалось создать директорию {log_dir}: {e}")

    file_exists = os.path.exists(TRADE_LOG_PATH)
    # Открытие файла и запись данных
    try:
        with open(TRADE_LOG_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            # Запись заголовка, если файл только что создан
            if not file_exists:
                writer.writerow([
                    "timestamp", "deposit_usdt", "get_usdt", "get_the", "realized_buy_price",
                    "sell_the_binance", "get_usdt_binance", "realized_sell_price",
                    "expected_discrepancy_pct", "realized_discrepancy_pct",
                    "USDT_left", "THE_left", "VALUE_left", "gas_fees",
                    "PnL_with_gas", "PnL_with_gas_pct"
                ])
            # Запись строки с данными сделки
            writer.writerow([
                timestamp_str, dep_amnt, get_usdt_wallet, get_the_wallet, realized_buy_price,
                sell_the_binance, get_usdt_binance, realized_sell_price, expected_discrepancy_pct,
                realized_discrepancy_pct, USDT_left, THE_left, VALUE_left, gas_fees,
                PnL_with_gas, PnL_with_gas_pct
            ])
    except IOError as e:
        logger.error(f"Ошибка при записи в файл {TRADE_LOG_PATH}: {e}")
    if PnL_with_gas < 0:
        safe_mode = True
        logger.warning(f"Сделка с убытком! Убыток {PnL_with_gas:.3f}, реализованное расхождение {realized_discrepancy_pct:.2f}. Переходим в safe_mode")
        if realized_sell_price < realized_buy_price:
            logger.info(f"Потому что купили за {realized_buy_price:.5f}, а продали за {realized_sell_price:.5f}")
        else:
            logger.info(f'По неизвестной причине (газ / проскальзывание)')
    else:
        logger.success(f"Прибыльная сделка! Прибыль {PnL_with_gas:.3f}, реализованное расхождение {realized_discrepancy_pct:.2f}")
    return safe_mode

def test_trade(test_amnt, client, MY_ADDRESS, vault, lp_contract, w3, CHAIN_ID, PRIVATE_KEY, expected_discrepancy):
    logger.info("---ТЕСТОВАЯ СДЕЛКА---")
    safe_mode = False
    no_wait = False
    delay = 360
    trade_info = trade(test_amnt, MY_ADDRESS, vault, lp_contract, w3, CHAIN_ID, PRIVATE_KEY)
    the_r = trade_info[1]
    realized_buy_price = trade_info[2]
    real_price = 1 / (get_sqrt_price(w3, POOL_ADDRESS="0x98A0004b8E9fE161369528A2e07De56c15A27D76")/2**96)**2
    realized_discrepancy_pct = (realized_buy_price - real_price) / realized_buy_price * 100

    # logger.info(f'расхождение реальной и ожидаемой цены {realized_discrepancy_pct:.2f} (купили дороже / дешевле)')
    # if realized_discrepancy_pct > 0:
    binance_price = fetch_price_binance(client, 'THEUSDT')
    real_dicrepancy = (binance_price * (1 - 0.001) / realized_buy_price - 1) * 100
    logger.info(f'Ожидаемое расхождение {expected_discrepancy:.4f}%. реальное расхождение {real_dicrepancy:.4f}%')
     
    if 1.5 <= real_dicrepancy:
        safe_mode = False 
        logger.info(f'Есть расхождение {real_dicrepancy:.2f} - выглядит подозрительно. break 10 min')
        no_wait = True
        time.sleep(600)
        return safe_mode, no_wait
    elif 0.35 <= real_dicrepancy:
        safe_mode = False 
        logger.info(f'Есть расхождение {real_dicrepancy:.2f} оно больше 0.35. Выходим из сейф мода')
        no_wait = True
        return safe_mode, no_wait 
    else:
        logger.info(f'Не выгодно выходить из сейф мода')
        if real_dicrepancy < 0:
            logger.info(f'Реальное расхождение < 0. break 10 min')
            if realized_buy_price > binance_price:
                logger.info(f'Купили дороже чем на бинансе {realized_buy_price:.4f} > {binance_price:.4f}')
            time.sleep(600)
        else:
            logger.info(f'0.35 > Реальное расхождение > 0. break 2 min') 
            time.sleep(120)
        safe_mode = True
        return safe_mode, no_wait
    # else:
    #     return safe_mode, no_wait





# print("Reading vault token0/token1...")
# token0 = vault.functions.token0().call()
# token1 = vault.functions.token1().call()
# print("token0:", token0)
# print("token1:", token1)
# if token0 == '0x55d398326f99059fF775485246999027B3197955':  # USDT
#     print("t0 is usd")
# elif token1 == '0x55d398326f99059fF775485246999027B3197955':
#     print("t1 is usd")

# print("Approving vault to spend tokens...")
# token0_contract = w3.eth.contract(address='0x55d398326f99059fF775485246999027B3197955', abi=erc20_abi)
# amount_to_approve = 1000 * 10**18  # example
# approve_tx = token0_contract.functions.approve(VAULT_ADDRESS, amount_to_approve)
# build_sign_send(approve_tx)
# print("Approved vault to spend tokens")
