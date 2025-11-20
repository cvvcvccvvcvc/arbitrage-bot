from binance.client import Client
from decimal import Decimal, ROUND_DOWN
from dotenv import load_dotenv
import os
import json
from loguru import logger

class BinanceClient:
    def __init__(self, monitor_path, timeout=30):
        load_dotenv()
        with open(monitor_path, "r") as f:
            monitoringDict = json.load(f)

        API_KEY = os.getenv("BINANCE_API_KEY")
        API_SECRET = os.getenv("BINANCE_API_SECRET")
        self.client = Client(API_KEY, API_SECRET, requests_params={'timeout': timeout})
        self.deposit_token_name = monitoringDict['deposit_token_name']
        self.paired_token_name = monitoringDict['paired_token_name']
        self.network = monitoringDict['network']
        self.symbol = monitoringDict['symbol']
        self.paired_spot_last = self.get_balance(asset_name=self.paired_token_name, spot_or_futures='spot')
        self.paired_futures_last = self.get_balance(asset_name=self.paired_token_name, spot_or_futures='futures')
        self.deposit_spot_last = self.get_balance(asset_name=self.deposit_token_name, spot_or_futures='spot')
        self.taker_fee = float(self.client.get_trade_fee(symbol="THEUSDT")[0]["takerCommission"])
        # binance fee подтянуть

    def get_price(self): # not tested
        ticker = self.client.get_symbol_ticker(symbol=self.symbol)
        return float(ticker['price'])
    
    def get_balance(self, asset_name, spot_or_futures='spot'): # not tested
        if spot_or_futures == 'spot':
            asset_balance = float(self.client.get_asset_balance(asset=asset_name)['free'])
        elif spot_or_futures == 'futures':
            futures_positions = self.client.futures_position_information()
            asset_balance = 0.0
            for pos in futures_positions:
                if pos['symbol'] == self.symbol:
                    asset_balance = float(pos['positionAmt'])
                    break
        else:
            raise ValueError("spot_or_futures должен быть 'spot' или 'futures'")
        return asset_balance
    
    def _get_lot_filters(self): 
        info = self.client.get_symbol_info(self.symbol)
        if not info:
            raise ValueError(f"Symbol info not found: {self.symbol}")
        for f in info.get("filters", []):
            if f["filterType"] == "LOT_SIZE":
                return {
                    "minQty": Decimal(f["minQty"]),
                    "maxQty": Decimal(f["maxQty"]),
                    "stepSize": Decimal(f["stepSize"])
                }
        raise ValueError("LOT_SIZE filter not found for symbol " + self.symbol)

    def _floor_to_step(self, qty, step): 
        if step == 0:
            return qty
        n = (qty / step).to_integral_value(rounding=ROUND_DOWN)
        return (n * step).normalize()

    def market_sell(self, quantity): # not tested
        symbol = self.symbol.upper()
        qty = Decimal(str(quantity))
        filters = self._get_lot_filters(symbol)
        min_q = filters["minQty"]
        max_q = filters["maxQty"]
        step = filters["stepSize"]
        adj_qty = self._floor_to_step(qty, step)

        if adj_qty < min_q:
            logger.info(f"После округления количество {adj_qty} < minQty {min_q}. Попробуйте увеличить quantity.")
            return None
        if adj_qty > max_q:
            logger.info(f"После округления количество {adj_qty} > maxQty {max_q}. Уменьшите quantity.")
            return None

        qty_str = format(adj_qty, 'f')

        order = self.client.create_order(
            symbol=symbol,
            side='SELL',
            type='MARKET',
            quantity=qty_str
        )
        sell_the_binance = float(order.get('origQty'))
        get_usdt_binance = float(order.get('cummulativeQuoteQty'))
        logger.info(f"Продал на бинансе {sell_the_binance:.4f} THE за {get_usdt_binance:.4f} USDT")
        return qty_str, order
    
    def withdraw_token_from_binance(self, deposit_or_paired): # not tested
        if deposit_or_paired not in ['deposit', 'paired']:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired'")
        
        token_amount = self.get_balance(self.deposit_token_name if deposit_or_paired == 'depoist' else self.paired_token_amount)
        token_name = self.deposit_token_name if deposit_or_paired == 'deposit' else self.paired_token_name
        deposit_token_amount = self.get_balance(self.deposit_token_name)
        
        result = self.client.withdraw(
            coin=token_name,
            address=self.MY_ADDRESS,
            amount=token_amount,
            network=self.network
        )
        logger.info(f'Withdraw {deposit_token_amount:.2f} {self.deposit_token_name} from Binance')
        