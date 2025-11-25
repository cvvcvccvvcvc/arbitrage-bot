from binance.client import Client
from decimal import Decimal, ROUND_DOWN
from dotenv import load_dotenv
import os
import json
from loguru import logger

class BinanceClient:
    def __init__(self, config, timeout=30):
        self.MY_ADDRESS = config.MY_ADDRESS

        load_dotenv()
        API_KEY = os.getenv("BINANCE_API_KEY")
        API_SECRET = os.getenv("BINANCE_API_SECRET")
        
        self.deposit_token_name = config.deposit_token_name
        self.paired_token_name = config.paired_token_name
        self.network = config.network
        self.symbol = config.symbol
        self.client = Client(API_KEY, API_SECRET, requests_params={'timeout': timeout})

        if config.additional_pair: 
            # если нет прямой пары на бинанса напр THEUSDC, можно указать доп пару напр USDCUSDT.
            # тогда продажа на бинансе идет по пути main_pair -> additional_pair.
            self.additional_pair = config.additional_pair
            self.main_pair = config.main_pair
            additional_pair_fee = float(self.client.get_trade_fee(symbol=self.additional_pair)[0]["takerCommission"])
            main_pair_fee = float(self.client.get_trade_fee(symbol=self.main_pair)[0]["takerCommission"])
            self.taker_fee = additional_pair_fee + main_pair_fee # приблизительно
            self.additional_token_name = config.additional_token_name
        else:
            self.additional_pair = False
            self.main_pair = False
            self.taker_fee = float(self.client.get_trade_fee(symbol=self.symbol)[0]["takerCommission"])
        
        self.paired_spot_last = self.get_balance('paired', spot_or_futures='spot')
        self.paired_futures_last = self.get_balance('paired', spot_or_futures='futures')
        self.deposit_spot_last = self.get_balance('deposit', spot_or_futures='spot')
        

    def get_price(self, specific_symbol=None): # tested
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
                ticker = self.client.get_symbol_ticker(symbol=self.symbol)
                return float(ticker['price'])
    
    def get_balance(self, deposit_or_paired, spot_or_futures='spot'): # tested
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
            if self.additional_pair:
                symbol = self.main_pair # NOT GENERAL
            else:
                symbol = self.symbol
            futures_positions = self.client.futures_position_information()
            asset_balance = 0.0
            for pos in futures_positions:
                if pos['symbol'] == symbol:
                    asset_balance = float(pos['positionAmt'])
                    break
            self.paired_futures_last = asset_balance
        else:
            raise ValueError("spot_or_futures должен быть 'spot' или 'futures'")
        return asset_balance
    
    def _get_lot_filters(self):  # tested
        res = {}
        info = self.client.get_symbol_info(self.symbol)
        if not info:
            raise ValueError(f"Symbol info not found: {self.symbol}")
        for f in info.get("filters", []):
            if f["filterType"] == "LOT_SIZE":
                res['stepSize'] = Decimal(f["stepSize"])
            if f["filterType"] == "NOTIONAL":
                res['minQty'] = Decimal(f['minNotional'])
                res['maxQty'] = Decimal(f['maxNotional'])
        if res:
            return res
        else: 
            raise ValueError("LOT_SIZE and NOTIONAL filter not found for symbol " + self.symbol)

    def _floor_to_step(self, qty, step): 
        if step == 0:
            return qty
        n = (qty / step).to_integral_value(rounding=ROUND_DOWN)
        return (n * step).normalize()

    def market_sell(self, quantity): # tested

        if self.additional_pair:
            main_pair_symbol = self.main_pair
            qty_str, order = self.deal_on_binance(symbol=main_pair_symbol, quantity=quantity)
            sell_paired_binance = float(order.get('origQty'))
            get_additional_binance = float(order.get('cummulativeQuoteQty'))
            logger.info(f"Продал на бинансе {sell_paired_binance:.4f} {self.paired_token_name} за {get_additional_binance:.4f} {self.additional_token_name}")
            
            additional_pair_symbol = self.additional_pair
            qty_str, order = self.deal_on_binance(symbol=additional_pair_symbol, quantity=get_additional_binance, side='BUY')
            sell_additional_binance = float(order.get('origQty'))
            get_deposit_binance = float(order.get('cummulativeQuoteQty'))
            logger.info(f"Продал на бинансе {sell_additional_binance:.4f} {self.additional_token_name} за {get_deposit_binance:.4f} {self.deposit_token_name}")
            
            sell_order = {}
            sell_order['origQty'] = sell_paired_binance
            sell_order['cummulativeQuoteQty'] = float(order['cummulativeQuoteQty'])
            return qty_str, sell_order
        else:
            symbol = self.symbol.upper()
            qty_str, order = self.deal_on_binance(symbol=symbol, quantity=quantity)
            sell_paired_binance = float(order.get('origQty'))
            get_deposit_binance = float(order.get('cummulativeQuoteQty'))
            logger.info(f"Продал на бинансе {sell_paired_binance:.4f} {self.paired_token_name} за {get_deposit_binance:.4f} {self.deposit_token_name}")
            return qty_str, order
    
    def deal_on_binance(self, symbol, quantity, side='SELL'):
        qty = Decimal(str(quantity))
        filters = self._get_lot_filters()
        min_q = filters["minQty"]
        max_q = filters["maxQty"]
        step = filters["stepSize"]
        adj_qty = self._floor_to_step(qty, step)
        adj_qty_in_quote = adj_qty * Decimal(self.get_price())
        if adj_qty_in_quote < min_q:
            logger.info(f"малый объем. {adj_qty_in_quote:.2f} < minQty {min_q:.2f}")
            return None
        if adj_qty_in_quote > max_q:
            logger.info(f"большой объем. {adj_qty_in_quote:.2f} > maxQty {max_q:.2f}")
            return None
        qty_str = format(adj_qty, 'f')
        order = self.client.create_order(
            symbol=symbol,
            side=side,
            type='MARKET',
            quantity=qty_str
        )
        return qty_str, order
    
    def withdraw_token_from_binance(self, deposit_or_paired): # tested
        if deposit_or_paired not in ['deposit', 'paired']:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired'")
        
        token_amount = self.get_balance(deposit_or_paired)
        token_name = self.deposit_token_name if deposit_or_paired == 'deposit' else self.paired_token_name
        
        result = self.client.withdraw(
            coin=token_name,
            address=self.MY_ADDRESS,
            amount=token_amount,
            network=self.network
        )
        logger.info(f'Withdraw {token_amount:.2f} {token_name} from Binance')
    
    def sell_spot_if_needed(self, wallet_paired_balance): 
        # [wallet + binance > futures]
        spot_price = self.get_price()
        spot_paired_balance = self.get_balance('paired')
        
        futures_paired_balance = self.get_balance('paired', spot_or_futures='futures')
        position_diff = spot_paired_balance + wallet_paired_balance + futures_paired_balance
        position_diff_usdt = position_diff * spot_price
        logger.debug(f'spot + wallet {spot_paired_balance + wallet_paired_balance:.2f} ({spot_paired_balance:.0f} + {wallet_paired_balance:.0f}), futures {futures_paired_balance:.2f}. diff {position_diff:.2f}. usdt_diff {position_diff_usdt:2f}')
        if position_diff_usdt > 6: # better to check min lot size
            logger.debug(f"{position_diff_usdt:.2f} {self.deposit_token_name} > 6")
            # self.market_sell(quantity=round(position_diff, 4))

