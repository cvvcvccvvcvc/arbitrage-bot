from binance.client import Client
from decimal import Decimal, ROUND_DOWN
from dotenv import load_dotenv
import os
import json
from loguru import logger
import math

class BinanceClient:
    def __init__(self, config_theusdt, config_theusdc, timeout=30):
        load_dotenv()
        API_KEY = os.getenv("BINANCE_API_KEY")
        API_SECRET = os.getenv("BINANCE_API_SECRET")

        config = config_theusdt
        self.config = config
        self.MY_ADDRESS = config.MY_ADDRESS
        
        self.deposit_token_name = config.deposit_token_name
        self.paired_token_name = config.paired_token_name
        self.network = config.network
        self.symbol = config.symbol
        self.futures_symbol = config.futures_symbol
        self.client = Client(API_KEY, API_SECRET, requests_params={'timeout': timeout})

        self.deposit_token_name1 = config_theusdc.deposit_token_name
        self.paired_token_name1 = config_theusdc.paired_token_name
        self.symbol1 = config_theusdc.symbol

        if config.additional_pair: 
            # если нет прямой пары на бинанса напр THEUSDC, можно указать доп пару напр USDCUSDT.
            # тогда продажа на бинансе идет по пути main_pair -> additional_pair.
            self.additional_pair = config.additional_pair
            self.main_pair = config.main_pair
            self.taker_fee_additional = float(self.client.get_trade_fee(symbol=self.additional_pair)[0]["takerCommission"])
            self.taker_fee_main = float(self.client.get_trade_fee(symbol=self.main_pair)[0]["takerCommission"])
            self.taker_fee = self.taker_fee_main + self.taker_fee_additional # приблизительно
            self.additional_token_name = config.additional_token_name
        else:
            self.additional_pair = False
            self.main_pair = False
            self.taker_fee = float(self.client.get_trade_fee(symbol=self.symbol)[0]["takerCommission"])
        
        self.paired_spot_last = self.get_balance('paired', spot_or_futures='spot')
        self.paired_futures_last = self.get_balance('paired', spot_or_futures='futures')
        self.deposit_spot_last = self.get_balance('deposit', spot_or_futures='spot')
        
    def get_price(self, theusdt_theusdc, specific_symbol=None): # tested
        if specific_symbol:
            ticker = self.client.get_symbol_ticker(symbol=specific_symbol)
            return float(ticker['price'])
        else:
            if self.additional_pair: # make general logic
                THEUSDT_price = float(self.client.get_symbol_ticker(symbol=self.main_pair)['price'])
                USDCUSDT_price = float(self.client.get_symbol_ticker(symbol=self.additional_pair)['price'])
                THEUSDC_price = THEUSDT_price / USDCUSDT_price # NOT SURE!
                return THEUSDC_price
            else:
                symbol = self.symbol if theusdt_theusdc == 'THEUSDT' else self.symbol1
                ticker = self.client.get_symbol_ticker(symbol=symbol)
                return float(ticker['price'])
    
    def get_balance(self, deposit_or_paired, spot_or_futures='spot', specific_symbol=None): # tested
        if specific_symbol:
            asset_balance = float(self.client.get_asset_balance(asset=specific_symbol)['free'])
            return asset_balance
        if deposit_or_paired not in ['deposit', 'paired']:
            logger.warning('wrong call binance_client.get_balance. should be deposit or paired')
        
        asset_name = self.deposit_token_name if deposit_or_paired == 'deposit' else self.paired_token_name
        
        if spot_or_futures == 'spot':
            asset_balance = float(self.client.get_asset_balance(asset=asset_name)['free'])
            
            if deposit_or_paired == 'deposit':
                self.deposit_spot_last = asset_balance
            else:
                self.paired_spot_last = asset_balance
        
        elif spot_or_futures == 'futures':
            futures_positions = self.client.futures_position_information()
            asset_balance = 0.0
            for pos in futures_positions:
                if pos['symbol'] == self.futures_symbol:
                    asset_balance = float(pos['positionAmt'])
                    break
            
            self.paired_futures_last = asset_balance
        
        else:
            raise ValueError("spot_or_futures должен быть 'spot' или 'futures'")
        return asset_balance
    
    def _get_lot_filters(self, symbol):
        info = self.client.get_symbol_info(symbol)
        if not info:
            raise ValueError(f"Symbol info not found: {symbol}")

        res = {}
        for f in info["filters"]:
            if f["filterType"] == "LOT_SIZE":
                res['minQty'] = Decimal(f["minQty"])
                res['maxQty'] = Decimal(f["maxQty"])
                res['stepSize'] = Decimal(f["stepSize"])

            if f["filterType"] == "NOTIONAL":
                res['minNotional'] = Decimal(f['minNotional'])
                res['maxNotional'] = Decimal(f['maxNotional'])

        return res

    def _floor_to_step(self, qty, step): 
        if step == 0:
            return qty
        n = (qty / step).to_integral_value(rounding=ROUND_DOWN)
        return (n * step).normalize()

    def determine_side(self, symbol, asset_to_sell):
        info = self.client.get_symbol_info(symbol)
        base = info['baseAsset']
        quote = info['quoteAsset']

        if asset_to_sell == base:
            return "SELL"   # продаём базовый → получаем котируемый
        elif asset_to_sell == quote:
            return "BUY"    # тратим котируемый → покупаем базовый
        else:
            raise ValueError(f"Asset {asset_to_sell} not in trading pair {symbol}")

# SELL = продаём baseAsset, получаем quoteAsset.
# BUY = покупаем baseAsset, отдаем quoteAsset
# Price = ??? сколько бейс получаем за 1 квот
# NOTIONAL = ???

    def market_sell(self, quantity): # tested

        if self.additional_pair:
            main_pair_symbol = self.main_pair
            qty_str, order = self.deal_on_binance(symbol=main_pair_symbol, quantity=quantity, asset_to_sell=self.paired_token_name)
            sell_paired_binance = float(order.get('origQty'))
            get_additional_binance = float(order.get('cummulativeQuoteQty')) * (1 - self.taker_fee_main)
            logger.info(f"Продал на бинансе {sell_paired_binance:.4f} {self.paired_token_name} за {get_additional_binance:.4f} {self.additional_token_name}")
            
            additional_pair_symbol = self.additional_pair
            qty_str, order = self.deal_on_binance(symbol=additional_pair_symbol, quantity=get_additional_binance, asset_to_sell=self.additional_token_name)
            sell_additional_binance = float(order.get('origQty'))
            get_deposit_binance = float(order.get('cummulativeQuoteQty'))  * (1 - self.taker_fee_additional)
            logger.info(f"Продал на бинансе {sell_additional_binance:.4f} {self.additional_token_name} за {get_deposit_binance:.4f} {self.deposit_token_name}")
            
            sell_order = {}
            sell_order['origQty'] = sell_paired_binance
            sell_order['cummulativeQuoteQty'] = get_deposit_binance
            # из-за LOT_SIZE часть токенов остается в paired и в additional.
            # в кейсе THEUSDC можно просто сложить остаток additional и сказать что он равноценен deposit
            remains_additional = get_additional_binance - float(order.get('origQty'))
            sell_order['cummulativeQuoteQty'] += remains_additional

            return qty_str, sell_order
        else:
            symbol = self.symbol.upper()
            qty_str, order = self.deal_on_binance(symbol=symbol, quantity=quantity, asset_to_sell=self.paired_token_name)
            sell_paired_binance = float(order.get('origQty'))
            get_deposit_binance = float(order.get('cummulativeQuoteQty'))
            logger.info(f"Продал на бинансе {sell_paired_binance:.4f} {self.paired_token_name} за {get_deposit_binance:.4f} {self.deposit_token_name}")
            return qty_str, order
    
    def deal_on_binance(self, symbol, quantity, asset_to_sell):
        # Определяем сторону сделки
        side = self.determine_side(symbol, asset_to_sell)

        # Получаем фильтры
        filters = self._get_lot_filters(symbol)
        min_notional = filters["minNotional"]
        max_notional = filters["maxNotional"]
        step = filters["stepSize"]

        # Корректируем количество
        qty = Decimal(str(quantity))
        adj_qty = self._floor_to_step(qty, step)

        # Цена
        price = Decimal(self.get_price(specific_symbol=symbol))

        notional = adj_qty * price

        # Проверки
        if notional < min_notional:
            logger.info(f"Notional too small: {notional} < {min_notional}")
            return None

        if notional > max_notional:
            logger.info(f"Notional too big: {notional} > {max_notional}")
            return None

        qty_str = format(adj_qty, 'f')

        order = self.client.create_order(
            symbol=symbol,
            side=side,
            type='MARKET',
            quantity=qty_str,
        )
        return qty_str, order

    
    def withdraw_token_from_binance(self, deposit_or_paired, wallet_balance): # tested
        if deposit_or_paired not in ['deposit', 'paired']:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired'")
        
        balance_binance = (int(self.get_balance(deposit_or_paired) * 1000 - 1)) / 1000
        need_withdraw = self.config.max_deposit_amnt - wallet_balance
        token_amount = min(need_withdraw, balance_binance)
        token_amount = math.floor(token_amount * 1e4) / 1e4
        logger.debug(f'На бинансе {balance_binance:.3f}. На волете {wallet_balance:.3f}. Надо вывести {need_withdraw:.3f}. Выводим только {token_amount:.3f}')
        token_name = self.deposit_token_name if deposit_or_paired == 'deposit' else self.paired_token_name
        if token_amount > 11: # NOT GENERAL
            logger.info(f'Withdraw {token_amount:.2f} {token_name} from Binance')
            result = self.client.withdraw(
                coin=token_name,
                address=self.MY_ADDRESS,
                amount=token_amount,
                network=self.network
            )
        else:
            logger.info(f'Нет токенов. Нечего выводить c Binance')
    
    def sell_spot_if_needed(self, wallet_paired_balance): 
        # [wallet + binance > futures]
        spot_price = self.get_price()
        spot_paired_balance = self.get_balance('paired')
        
        futures_paired_balance = self.get_balance('paired', spot_or_futures='futures')
        position_diff = spot_paired_balance + wallet_paired_balance + futures_paired_balance
        position_diff_usdt = position_diff * spot_price
        logger.debug(f'spot + wallet {spot_paired_balance + wallet_paired_balance:.2f} ({spot_paired_balance:.0f} + {wallet_paired_balance:.0f}), futures {futures_paired_balance:.2f}. diff {position_diff:.2f}. usdt_diff {position_diff_usdt:2f}')
        position_diff = math.floor(position_diff * 1e4) / 1e4
        if position_diff_usdt > 6: # better to check min lot size            
            logger.debug(f"{position_diff_usdt:.2f} {self.deposit_token_name} > 6")
            self.market_sell(quantity=position_diff)

