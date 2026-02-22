from binance.client import Client
from decimal import Decimal, ROUND_DOWN
from dotenv import load_dotenv
import os
import json
from loguru import logger
import math

class BinanceClient:
    def __init__(self, config, timeout=30):
        self.MY_ADDRESS = config.MY_ADDRESS
        self.config = config

        load_dotenv()
        API_KEY = os.getenv("BINANCE_API_KEY")
        API_SECRET = os.getenv("BINANCE_API_SECRET")
        
        self.deposit_token_name = config.deposit_token_name
        self.paired_token_name = config.paired_token_name
        self.network = config.network
        self.symbol = config.symbol
        self.client = Client(API_KEY, API_SECRET, requests_params={'timeout': timeout})
        self.futures_symbol = config.futures_symbol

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
            quantity = quantity * (1 - self.taker_fee_main)
            deal_result = self.deal_on_binance(symbol=main_pair_symbol, quantity=quantity, asset_to_sell=self.paired_token_name)
            sell_paired_binance = deal_result['sold']
            get_additional_binance = deal_result['received']
            logger.info(f"Продал на бинансе {sell_paired_binance:.4f} {deal_result['sold_asset']} за {get_additional_binance:.4f} {deal_result['received_asset']}")
            
            additional_pair_symbol = self.additional_pair
            # logger.info
            get_additional_binance = get_additional_binance * (1 - self.taker_fee_additional)
            deal_result1 = self.deal_on_binance(symbol=additional_pair_symbol, quantity=get_additional_binance, asset_to_sell=self.additional_token_name)
            sell_additional_binance = deal_result1['sold']
            get_deposit_binance = deal_result1['received']
            logger.info(f"Продал на бинансе {sell_additional_binance:.4f} {deal_result1['sold_asset']} за {get_deposit_binance:.4f} {deal_result1['received_asset']}")

            # normalized = {
            #     "sold": sold,
            #     "received": received,
            #     "sold_asset": sold_asset,
            #     "received_asset": received_asset,
            #     "raw": order
            # }

            deal_result_ = {}
            deal_result_['sold'] = sell_paired_binance
            deal_result_['received'] = get_deposit_binance
            deal_result_['sold_asset'] = self.paired_token_name
            deal_result_['received_asset'] = deal_result1['received_asset']
            deal_result_['raw'] = deal_result['raw']
            deal_result_['raw1'] = deal_result1['raw']
            return deal_result_
        else:
            symbol = self.symbol.upper()
            deal_result = self.deal_on_binance(symbol=symbol, quantity=quantity, asset_to_sell=self.paired_token_name)
            sell_paired_binance = deal_result['sold']
            get_deposit_binance = deal_result['received']
            logger.info(f"Продал на бинансе {sell_paired_binance:.4f} {deal_result['sold_asset']} за {get_deposit_binance:.4f} {deal_result['received_asset']}")
            return deal_result
        
    def _round_quote(self, symbol, qty: Decimal) -> Decimal:
        info = self.client.get_symbol_info(symbol)
        precision = info["quoteAssetPrecision"]  # обычно 8

        q = Decimal("1e-" + str(precision))
        return qty.quantize(q, rounding=ROUND_DOWN)

    
    def deal_on_binance(self, symbol, quantity, asset_to_sell):
        info = self.client.get_symbol_info(symbol)
        base = info['baseAsset']
        quote = info['quoteAsset']

        price = Decimal(self.get_price(specific_symbol=symbol))
        qty = Decimal(str(quantity))
        qty = self._round_quote(symbol, qty)

        if asset_to_sell == base:
            # SELL base
            adj_qty = self._floor_to_step(qty, self._get_lot_filters(symbol)["stepSize"])
            order = self.client.create_order(
                symbol=symbol,
                side="SELL",
                type='MARKET',
                quantity=format(adj_qty, 'f'),
            )

            sold = float(order['origQty'])                 # base
            received = float(order['cummulativeQuoteQty']) # quote
            sold_asset = base
            received_asset = quote

        else:
            # BUY base за quote
            order = self.client.create_order(
                symbol=symbol,
                side="BUY",
                type='MARKET',
                quoteOrderQty=format(qty, 'f'),
            )

            sold = float(order['cummulativeQuoteQty']) # quote
            received = float(order['origQty'])        # base
            sold_asset = quote
            received_asset = base

        logger.info(f"Swap {sold:.6f} {sold_asset} → {received:.6f} {received_asset}")

        normalized = {
            "sold": sold,
            "received": received,
            "sold_asset": sold_asset,
            "received_asset": received_asset,
            "raw": order
        }

        return normalized

    
    def withdraw_token_from_binance(self, deposit_or_paired, wallet_balance, max_deposit_amnt=None): # tested
        if deposit_or_paired not in ['deposit', 'paired']:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired'")
        precision = 6
        balance_binance = (int(self.get_balance(deposit_or_paired) * 10**precision - 1)) / 10**precision
        
        effective_max_deposit = max_deposit_amnt if max_deposit_amnt is not None else self.config.max_deposit_amnt

        deposit_is_not_stable = deposit_or_paired == 'deposit' and self.deposit_token_name not in ['USDT', 'USDC'] 
        if deposit_is_not_stable:
            price = self.get_price(specific_symbol=f'{self.deposit_token_name}USDT')
            effective_max_deposit = effective_max_deposit / price

        need_withdraw = effective_max_deposit - wallet_balance
        token_amount = min(need_withdraw, balance_binance)
        token_amount = (int(token_amount * 10**precision - 1)) / 10**precision

        logger.debug(f'На бинансе {balance_binance:.3f}. На волете {wallet_balance:.3f}. Надо вывести {need_withdraw:.3f}. Выводим только {token_amount:.3f}')
        token_name = self.deposit_token_name if deposit_or_paired == 'deposit' else self.paired_token_name

        if deposit_is_not_stable:
            token_amnt_in_stable = token_amount * price
        else:
            token_amnt_in_stable = token_amount

        if token_amnt_in_stable > 11: # NOT GENERAL
            logger.info(f'Withdraw {token_amount:.2f} {token_name} from Binance')
            result = self.client.withdraw(
                coin=token_name,
                address=self.MY_ADDRESS,
                amount=token_amount,
                network=self.network
            )
        else:
            logger.info(f'Нет токенов. Нечего выводить c Binance')

    def withdraw_token_for_policy_sync(
        self,
        deposit_or_paired,
        wallet_balance,
        target_usd,
        deadband_usd=100,
        min_withdraw_usd=100
    ):
        """
        Hourly capital-policy withdraw helper (isolated from legacy withdraw logic).

        Returns:
            dict: {
                "action": "withdraw" | "skip",
                "reason": str,
                "token_amount": float,
                "usd_amount": float
            }
        """
        if deposit_or_paired != 'deposit':
            return {
                "action": "skip",
                "reason": "unsupported_asset",
                "token_amount": 0.0,
                "usd_amount": 0.0
            }

        precision = 6
        balance_binance = self.get_balance(deposit_or_paired)
        balance_binance = math.floor(max(balance_binance, 0.0) * 10**precision) / 10**precision

        deposit_is_not_stable = self.deposit_token_name not in ['USDT', 'USDC']
        if deposit_is_not_stable:
            price = self.get_price(specific_symbol=f'{self.deposit_token_name}USDT')
            if price <= 0:
                return {
                    "action": "skip",
                    "reason": "invalid_price",
                    "token_amount": 0.0,
                    "usd_amount": 0.0
                }
            effective_target_token = target_usd / price
        else:
            price = 1.0
            effective_target_token = target_usd

        need_withdraw_token = effective_target_token - wallet_balance
        if need_withdraw_token <= 0:
            return {
                "action": "skip",
                "reason": "target_reached",
                "token_amount": 0.0,
                "usd_amount": 0.0
            }

        need_withdraw_usd = need_withdraw_token * price
        if need_withdraw_usd < deadband_usd:
            return {
                "action": "skip",
                "reason": "below_deadband",
                "token_amount": 0.0,
                "usd_amount": need_withdraw_usd
            }

        token_amount = min(need_withdraw_token, balance_binance)
        token_amount = math.floor(max(token_amount, 0.0) * 10**precision) / 10**precision
        if token_amount <= 0:
            return {
                "action": "skip",
                "reason": "insufficient_binance_balance",
                "token_amount": 0.0,
                "usd_amount": 0.0
            }

        usd_amount = token_amount * price
        if usd_amount < min_withdraw_usd:
            return {
                "action": "skip",
                "reason": "below_min_withdraw",
                "token_amount": token_amount,
                "usd_amount": usd_amount
            }

        try:
            logger.info(
                f"[Capital Sync] Withdraw {token_amount:.6f} {self.deposit_token_name} "
                f"(~${usd_amount:.2f}) from Binance"
            )
            self.client.withdraw(
                coin=self.deposit_token_name,
                address=self.MY_ADDRESS,
                amount=token_amount,
                network=self.network
            )
            return {
                "action": "withdraw",
                "reason": "ok",
                "token_amount": token_amount,
                "usd_amount": usd_amount
            }
        except Exception as e:
            logger.warning(f"[Capital Sync] Withdraw failed: {e}")
            return {
                "action": "skip",
                "reason": f"withdraw_failed:{e}",
                "token_amount": token_amount,
                "usd_amount": usd_amount
            }
    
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
