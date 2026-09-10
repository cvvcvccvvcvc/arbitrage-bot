import time
import datetime
import os
import csv
import json
import math
from loguru import logger

from app.models.trade_runtime import BalanceSnapshot, TradeInfo
from domain.models.exchange import ExchangeFee, SellExecutionResult


TRADE_CSV_FIELDS = (
    "timestamp_str", "deposit_amount", "get_deposit_wallet", "get_paired_wallet",
    "realized_buy_price", "sell_paired_binance", "get_deposit_binance",
    "realized_sell_price", "expected_discrepancy_pct", "realized_discrepancy_pct",
    "deposit_left", "paired_left", "total_value_left", "gas_total_cost", "pnl",
    "pnl_pct", "pnl_with_gas", "PnL_with_gas_pct", "volatility", "twap",
    "exchange_fee_usd", "pnl_after_costs", "pnl_after_costs_pct", "exchange_fees",
)

class TradeLogger:
    
    def __init__(self, binanceClient, rpcClient, config):
        self.binanceClient = binanceClient
        self.rpcClient = rpcClient

        self.network = config.network

        self.log_dir_path = config.log_dir_path
        self.enable_trade_csv_logging = bool(
            getattr(config, "enable_trade_csv_logging", False)
        )
        self.last_gas_total_cost = 0
        self.last_exchange_fee_usd = 0
        self.last_pnl_after_costs = 0
        self.last_trade_record = None

    @staticmethod
    def _extract_sell_order_values(
        sell_order,
    ) -> tuple[float, float, dict | None, tuple[ExchangeFee, ...]]:
        if isinstance(sell_order, SellExecutionResult):
            return (
                float(sell_order.sold),
                float(sell_order.received),
                sell_order.raw,
                sell_order.fees,
            )

        if isinstance(sell_order, dict):
            return (
                float(sell_order.get('sold', 0.0)),
                float(sell_order.get('received', 0.0)),
                sell_order.get('raw'),
                (),
            )

        sold = float(getattr(sell_order, "sold"))
        received = float(getattr(sell_order, "received"))
        raw = getattr(sell_order, "raw", None)
        fees = tuple(getattr(sell_order, "fees", ()))
        return sold, received, raw, fees

    @staticmethod
    def _aggregate_exchange_fees(
        fees: tuple[ExchangeFee, ...],
    ) -> dict[str, float]:
        totals: dict[str, float] = {}
        for fee in fees:
            amount = float(fee.amount)
            if not fee.asset or not math.isfinite(amount) or amount < 0:
                raise ValueError("Exchange fee must have a valid asset and non-negative amount")
            totals[fee.asset] = totals.get(fee.asset, 0.0) + amount
        return totals

    def _exchange_fee_usd(self, fee_totals: dict[str, float]) -> float:
        return sum(
            amount * self.binanceClient.get_token_price_usd(asset)
            for asset, amount in fee_totals.items()
        )

    @staticmethod
    def _extract_receipt_gas(receipt) -> tuple[float, float]:
        """
        Return (gas_used, gas_price_wei) from receipt-like dict.

        Missing fields are treated as zero to keep logging robust across RPC variants.
        """
        if not isinstance(receipt, dict):
            return 0.0, 0.0

        gas_used = float(receipt.get("gasUsed", 0) or 0)
        gas_price = receipt.get("effectiveGasPrice")
        if gas_price is None:
            gas_price = receipt.get("gasPrice")
        gas_price = float(gas_price or 0)
        return gas_used, gas_price

    def _resolve_sell_valuation_price(
        self,
        *,
        sold_amount: float,
        received_amount: float,
    ) -> float:
        """
        Resolve realized execution price from sell order.
        """
        if sold_amount <= 0:
            raise ValueError(
                "Sell quantity is zero; trade is not closed on exchange."
            )
        return received_amount / sold_amount
    
    def prepare_data(
        self,
        deposit_amount,
        sell_order,
        trade_info: TradeInfo,
        expected_discrepancy_pct,
        volatility=0.0,
        twap=0.0,
        balance_snapshot: BalanceSnapshot = None
    ): # NOT GENERAL (GAS DECIMALS)
        """
        Prepare trade data for logging. Now accepts TradeInfo dataclass.

        Args:
            deposit_amount: Amount deposited (no decimals)
            sell_order: Binance sell order response
            trade_info: TradeInfo from rpcClient.trade()
            expected_discrepancy_pct: Expected discrepancy before trade
        """
        # deposit_amount - no decimals
        (
            sell_paired_binance,
            get_deposit_binance,
            raw_order,
            exchange_fees,
        ) = self._extract_sell_order_values(sell_order)
        get_deposit_wallet = float(trade_info.deposit_returned) / 10**self.rpcClient.deposit_token_decimals
        get_paired_wallet = float(trade_info.paired_returned) / 10**self.rpcClient.paired_token_decimals
        realized_buy_price = float(trade_info.realized_price)
        realized_sell_price = self._resolve_sell_valuation_price(
            sold_amount=sell_paired_binance,
            received_amount=get_deposit_binance,
        )

        deposit_left = get_deposit_wallet + get_deposit_binance
        paired_left = get_paired_wallet - sell_paired_binance
        total_value_left = deposit_left + paired_left * realized_sell_price

        gas_deposit_used, gas_deposit_price = self._extract_receipt_gas(trade_info.deposit_receipt)
        gas_withdraw_used, gas_withdraw_price = self._extract_receipt_gas(trade_info.withdraw_receipt)
        if (gas_deposit_used > 0 and gas_deposit_price == 0) or (
            gas_withdraw_used > 0 and gas_withdraw_price == 0
        ):
            logger.warning(
                "Missing gas price fields in tx receipt. "
                "Gas cost may be underestimated in trade log."
            )

        if self.network == 'BSC':
            gas_token_price = self.binanceClient.get_price(specific_symbol='BNBUSDT')
        elif self.network == 'SONIC':
            gas_token_price = self.binanceClient.get_price(specific_symbol='SUSDT')
        else:
            gas_token_price = self.binanceClient.get_price(specific_symbol='ETHUSDT')
        gas_fee_deposit = gas_deposit_used * gas_deposit_price / 10 ** 18 # gas token - 18 decimals
        gas_fee_withdraw = gas_withdraw_used * gas_withdraw_price / 10 ** 18
        gas_fee_total = gas_fee_deposit + gas_fee_withdraw
        gas_total_cost = gas_fee_total * gas_token_price
        self.last_gas_total_cost = gas_total_cost
        
        realized_discrepancy_pct = (realized_sell_price / realized_buy_price - 1) * 100 if realized_buy_price > 0 else 0.0
        
        if balance_snapshot is None:
            raise ValueError("balance_snapshot is required")

        paired_futures_last = balance_snapshot.paired_futures
        paired_spot_last = balance_snapshot.paired_spot
        deposit_spot_last = balance_snapshot.deposit_spot
        wallet_paired_last = balance_snapshot.wallet_paired

        total_paired_binance = paired_spot_last + paired_futures_last
        total_paired_in_deposit_binance = total_paired_binance * realized_buy_price
        total_paired_in_deposit_wallet = wallet_paired_last * realized_buy_price
        total_value_in_bot = (total_paired_in_deposit_binance + deposit_amount + deposit_spot_last + total_paired_in_deposit_wallet)

        # Convert PnL to USD for consistent comparison with gas costs
        deposit_token_price_usd = self.binanceClient.get_token_price_usd(self.binanceClient.deposit_token_name)

        pnl = total_value_left - deposit_amount  # in deposit token units
        pnl_usd = pnl * deposit_token_price_usd
        total_value_in_bot_usd = total_value_in_bot * deposit_token_price_usd
        pnl_pct = (pnl_usd / total_value_in_bot_usd) * 100 if total_value_in_bot_usd > 0 else 0.0
        pnl_with_gas = pnl_usd - gas_total_cost  # both in USD now
        PnL_with_gas_pct = (pnl_with_gas / total_value_in_bot_usd) * 100 if total_value_in_bot_usd > 0 else 0.0
        exchange_fee_totals = self._aggregate_exchange_fees(exchange_fees)
        exchange_fee_usd = self._exchange_fee_usd(exchange_fee_totals)
        included_fee_usd = self._exchange_fee_usd(self._aggregate_exchange_fees(
            getattr(sell_order, "fees_in_proceeds", ())
        ))
        residuals = getattr(sell_order, "intermediate_residuals", ())
        residual_value_usd = sum(row.deposit_value for row in residuals) * deposit_token_price_usd
        pnl_after_costs = pnl_with_gas - exchange_fee_usd + included_fee_usd + residual_value_usd
        if residuals:
            logger.info(
                f"Intermediate inventory retained: {residuals}; "
                f"accrued value in PnL=${residual_value_usd:.6f}"
            )
        pnl_after_costs_pct = (
            pnl_after_costs / total_value_in_bot_usd * 100
            if total_value_in_bot_usd > 0
            else 0.0
        )
        self.last_exchange_fee_usd = exchange_fee_usd
        self.last_pnl_after_costs = pnl_after_costs
        exchange_fees_json = json.dumps(
            [
                {"asset": asset, "amount": amount}
                for asset, amount in sorted(exchange_fee_totals.items())
            ],
            separators=(",", ":"),
        )

        ts = raw_order.get("transactTime", int(time.time())) if isinstance(raw_order, dict) else int(time.time())
        if ts > 1e12:
            ts /= 1000
        timestamp_str = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

        trade_details = [
            timestamp_str, deposit_amount, get_deposit_wallet, get_paired_wallet, realized_buy_price,
            sell_paired_binance, get_deposit_binance, realized_sell_price, expected_discrepancy_pct,
            realized_discrepancy_pct, deposit_left, paired_left, total_value_left, gas_total_cost,
            pnl_usd, pnl_pct, pnl_with_gas, PnL_with_gas_pct,
            volatility, twap, exchange_fee_usd, pnl_after_costs,
            pnl_after_costs_pct, exchange_fees_json
        ]
        self.last_trade_record = dict(zip(TRADE_CSV_FIELDS, trade_details, strict=True))
        self.last_trade_record.update(
            {
                "sold_amount": sell_paired_binance,
                "received_amount": get_deposit_binance,
                "sold_asset": getattr(sell_order, "sold_asset", ""),
                "received_asset": getattr(sell_order, "received_asset", ""),
            }
        )

        no_wait = False
        if pnl_after_costs < 0:
            logger.warning(
                f"Сделка с убытком! P&L {pnl_usd:.3f}$, после газа {pnl_with_gas:.3f}$, "
                f"комиссия Binance {exchange_fee_usd:.3f}$, итог {pnl_after_costs:.3f}$, "
                f"реализованное расхождение {realized_discrepancy_pct:.2f}"
            )
        else:
            logger.success(
                f"Прибыльная сделка! P&L {pnl_usd:.3f}$, после газа {pnl_with_gas:.3f}$, "
                f"комиссия Binance {exchange_fee_usd:.3f}$, итог {pnl_after_costs:.3f}$, "
                f"реализованное расхождение {realized_discrepancy_pct:.2f}"
            )
            no_wait = True
        return trade_details, no_wait
    
    def write_row(self, trade_details): # not tested
        if not self.enable_trade_csv_logging or not self.log_dir_path:
            return

        log_dir = os.path.dirname(self.log_dir_path)
        if log_dir and not os.path.exists(log_dir):
            try:
                os.makedirs(log_dir, exist_ok=True)
                logger.info(f"Создана директория для логов: {log_dir}")
            except OSError as e:
                logger.error(f"Не удалось создать директорию {log_dir}: {e}")
        file_exists = os.path.exists(self.log_dir_path)

        try:
            with open(self.log_dir_path, "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                if not file_exists:
                    writer.writerow(TRADE_CSV_FIELDS)
                writer.writerow(trade_details)
        except IOError as e:
            logger.error(f"Ошибка при записи в файл {self.log_dir_path}: {e}")
    
    def log_trade(
        self,
        deposit_amount,
        sell_order,
        trade_info,
        expected_discrepancy_pct,
        volatility=0.0,
        twap=0.0,
        balance_snapshot: BalanceSnapshot = None
    ):
        trade_details, no_wait = self.prepare_data(
            deposit_amount,
            sell_order,
            trade_info,
            expected_discrepancy_pct,
            volatility=volatility,
            twap=twap,
            balance_snapshot=balance_snapshot
        )

        self.write_row(trade_details)

        return no_wait
